"""The agy hand-off: bin/harness-guard-handoff, and the launcher's end of it.

The hand-off runs as systemd starts it, one process per connection with the socket as its
stdin, and gets real descriptors. One thing is faked: the AppArmor label the kernel reports
for the caller. The launcher that it starts is a stand-in which runs its first argument as
a shell script, so a request that was let through is one whose script ran.
"""
import contextlib
import json
import os
import select
import signal
import socket
import subprocess

import pytest
from conftest import labelled

CLAUDE = 'claude-code-guard (enforce)'
REFUSED = 126
WAIT = 10  # seconds; nothing here should take one


def read_all(fd):
    """Everything written to a pipe until nobody holds its other end any more."""
    data = b''
    while select.select([fd], [], [], WAIT)[0]:
        if not (chunk := os.read(fd, 1 << 16)):
            return data
        data += chunk
    return pytest.fail(f'somebody still holds the pipe after {WAIT} s; it gave {data!r}')


def framed(body):
    body = body if isinstance(body, bytes) else json.dumps(body).encode()
    return len(body).to_bytes(4, 'big') + body


class Caller:
    """The caller's end of one connection, with pipes for the agent's output."""

    def __init__(self, conn, service, home):
        self.conn, self.service, self.home = conn, service, home
        self.out, self.err = os.pipe(), os.pipe()
        self.held = {*self.out, *self.err}

    def send(self, payload, fds, more=b''):
        """PAYLOAD arrives with the descriptors, and separately from MORE."""
        try:
            socket.send_fds(self.conn, [payload], fds)
            self.conn.sendall(more)
        finally:
            self.release(self.out[1], self.err[1])  # only the other side holds them now

    def ask(self, request, *, cwd=None, stdin=None, stdout=None, stderr=None):
        """REQUEST with the four descriptors that belong to it. CWD is a path or a descriptor."""
        with contextlib.ExitStack() as stack:
            def opened(path, flags=os.O_RDONLY):
                fd = os.open(path, flags)
                stack.callback(os.close, fd)
                return fd
            self.send(framed(request), [
                opened('/dev/null') if stdin is None else stdin,
                self.out[1] if stdout is None else stdout,
                self.err[1] if stderr is None else stderr,
                cwd if isinstance(cwd, int) else opened(cwd or self.home)])

    def run(self, script, **kw):
        self.ask({'agent': 'agy', 'args': [script]}, **kw)

    def status(self):
        """The four bytes that answer every request, as a number; None if none came."""
        answer = self.conn.recv(4, socket.MSG_WAITALL)
        return int.from_bytes(answer, 'big', signed=True) if len(answer) == 4 else None

    def output(self):
        return read_all(self.out[0]).decode()

    def errors(self):
        return read_all(self.err[0]).decode()

    def release(self, *fds):
        for fd in self.held.intersection(fds):
            self.held.remove(fd)
            os.close(fd)

    def close(self):
        self.conn.close()
        self.release(*self.held)
        self.service.kill()
        self.service.communicate(timeout=WAIT)


@pytest.fixture
def handoff(machine):
    """The installed hand-off, with a stand-in for the launcher."""
    launcher = machine.root / 'launcher'
    launcher.write_text('#!/bin/sh\nshift  # the agent\nexec /bin/sh -c "$@"\n')
    launcher.chmod(0o755)
    return machine.install('harness-guard-handoff', LAUNCHER=str(launcher))


@pytest.fixture
def call(handoff, machine):
    """call(LABEL) connects to a new hand-off process as a caller with that label."""
    callers = []

    def connect(label=CLAUDE):
        ours, theirs = socket.socketpair()
        ours.settimeout(WAIT)
        with theirs:
            service = subprocess.Popen(labelled(label, handoff), stdin=theirs, stdout=subprocess.DEVNULL,
                                       stderr=subprocess.PIPE)
        callers.append(Caller(ours, service, machine.home))
        return callers[-1]
    yield connect
    for caller in callers:
        caller.close()


@pytest.fixture
def terminal():
    ours, theirs = os.openpty()
    yield theirs
    os.close(ours)
    os.close(theirs)


# --- requests that are let through ---

@pytest.mark.parametrize('script, status', [
    ('exit 0', 0), ('exit 7', 7), ('exit 255', 255), ('kill -TERM $$', 128 + 15), ('kill -KILL $$', 128 + 9),
])
def test_returns_the_exit_status(call, script, status):
    caller = call()
    caller.run(script)
    assert caller.status() == status


def test_agent_gets_the_callers_directory_and_streams_only(call, tmp_path):
    """No fourth descriptor: the connection and the directory handle stay in the hand-off."""
    caller, (stdin, typed) = call(), os.pipe()
    os.write(typed, b'typed\n')
    os.close(typed)
    work = tmp_path / 'work'
    work.mkdir()
    caller.run('cat; pwd; ls /proc/$$/fd; echo problem >&2', cwd=work, stdin=stdin)
    os.close(stdin)
    assert caller.output() == f'typed\n{work}\n0\n1\n2\n'
    assert caller.errors() == 'problem\n'
    assert caller.status() == 0


def test_a_connection_without_a_request_is_no_error(call):
    """tools/check.sh connects and leaves, to see that somebody is there."""
    caller = call()
    caller.conn.shutdown(socket.SHUT_WR)
    assert caller.status() is None
    assert caller.service.wait(WAIT) == 0 and caller.service.stderr.read() == b''


def test_an_agent_that_cannot_be_started(call, machine):
    caller = call()
    (machine.root / 'launcher').unlink()
    caller.run('exit 0')
    assert caller.status() == 127
    assert 'cannot start agy' in caller.errors()


@pytest.mark.parametrize('leave', [
    lambda caller: caller.conn.close(),
    lambda caller: caller.conn.shutdown(socket.SHUT_WR),
], ids=['closed', 'half closed'])
def test_agent_is_stopped_when_the_caller_leaves(call, leave):
    """And so is what it started: the pipe closes once the last process that holds it is gone."""
    caller = call()
    caller.run('trap "echo stopped; exit" TERM; sh -c "echo started; exec sleep 60" & wait')
    assert os.read(caller.out[0], 100) == b'started\n'
    leave(caller)
    assert caller.output() == 'stopped\n'
    assert caller.service.wait(WAIT) == 0


# --- requests that are refused ---

TOUCH = {'agent': 'agy', 'args': ['touch ran']}
BODY = json.dumps(TOUCH).encode()
MALFORMED = {  # what is sent: a number of descriptors with some bytes, then more bytes
    'short header': (4, bytes([len(BODY)]), BODY),
    'no descriptors': (0, framed(TOUCH)),
    'three descriptors': (3, framed(TOUCH)),
    'larger than 1 MiB': (4, ((1 << 20) + 1).to_bytes(4, 'big'), BODY),
    'truncated body': (4, (len(BODY) + 1).to_bytes(4, 'big'), BODY),  # complete JSON, but more was announced
    'empty body': (4, framed(b'')),
    'not JSON': (4, framed(b'agy touch ran')),
    'not UTF-8': (4, framed(b'{"agent": "\xff"}')),
    'not an object': (4, framed(['agy', ['touch ran']])),
}
# The parser gives up on this one with an error of another kind.
NESTED = {'nested too deeply': (4, framed(b'[' * 100_000))}


def descriptors():
    return {fd for fd in os.listdir('/proc/self/fd') if os.path.lexists(f'/proc/self/fd/{fd}')}  # not listdir's own


@pytest.mark.parametrize('sent', MALFORMED.values(), ids=MALFORMED)
def test_malformed_request_leaves_no_descriptor_open(machine, sent):
    count, payload, *more = sent
    service = machine.load('harness-guard-handoff')
    ours, theirs = socket.socketpair()
    with ours, theirs, open('/dev/null') as null:
        socket.send_fds(ours, [payload], [null.fileno()] * count)
        ours.sendall(b''.join(more))
        ours.shutdown(socket.SHUT_WR)
        before = descriptors()
        with pytest.raises(RuntimeError, match='malformed request'):
            service.receive(theirs)
        assert descriptors() == before


@pytest.mark.parametrize('count', [4, 5])
def test_well_formed_request_leaves_four_descriptors_open(machine, count):
    """So the test above would notice one. The kernel closes a fifth: there is no room for it."""
    service = machine.load('harness-guard-handoff')
    ours, theirs = socket.socketpair()
    with ours, theirs, open('/dev/null') as null:
        socket.send_fds(ours, [framed(TOUCH)], [null.fileno()] * count)
        before = descriptors()
        request, fds = service.receive(theirs)
        assert request == TOUCH
        assert len(fds) == 4 and descriptors() - before == {str(fd) for fd in fds}
        for fd in fds:
            os.close(fd)


@pytest.mark.parametrize('sent', {**MALFORMED, **NESTED}.values(), ids={**MALFORMED, **NESTED})
def test_malformed_request_is_answered_with_126(call, sent):
    count, payload, *more = sent
    caller = call()
    with open('/dev/null') as null:
        caller.send(payload, [null.fileno()] * count, b''.join(more))
    caller.conn.shutdown(socket.SHUT_WR)
    assert caller.status() == REFUSED
    assert caller.service.stderr.read().startswith(b'refused: ')


def refused(caller, message, heard=True):
    """The caller hears why (if its stderr is there to be HEARD on), gets 126, and the script did not run."""
    assert caller.errors() == (f'harness-guard-handoff: {message}\n' if heard else '')
    assert caller.status() == REFUSED
    assert caller.service.wait(WAIT) == 0
    assert caller.service.stderr.read().decode() == f'refused: {message}\n'
    return not (caller.home / 'ran').exists()


def test_an_unrefused_request_does_run(call, machine):
    """What `refused` looks for is there when nothing is wrong."""
    caller = call()
    caller.ask(TOUCH)
    assert caller.status() == 0
    assert (machine.home / 'ran').exists()


def test_a_whole_request_larger_than_1_mib_does_not_run(call, machine):
    caller = call()
    with contextlib.suppress(BrokenPipeError, ConnectionResetError):  # nobody reads it to the end
        caller.ask({**TOUCH, 'padding': 'x' * (1 << 20)})
    assert caller.status() == REFUSED
    assert not (machine.home / 'ran').exists()


@pytest.mark.parametrize('request_', [
    {}, {'agent': 'agy'}, {'args': ['touch ran']},
    {**TOUCH, 'args': 'touch ran'}, {**TOUCH, 'args': ['touch ran', 1]}, {**TOUCH, 'args': {'touch ran': 1}},
    {**TOUCH, 'agent': ['agy']}, {**TOUCH, 'agent': ''}, {**TOUCH, 'agent': 'agy\n'},
    {**TOUCH, 'agent': '../agents/agy'},
], ids=str)
def test_refuses_wrong_types(call, request_):
    caller = call()
    caller.ask(request_)
    assert refused(caller, 'malformed request')


@pytest.mark.parametrize('label', ['antigravity-guard (enforce)', 'agy-guard (enforce)', 'unconfined',
                                   'claude-code-guard (complain)', 'claude-code-guard',
                                   'claude-code-guard//&unconfined (enforce)', ''])
def test_refuses_callers_that_are_not_in_handoff_from(call, label):
    caller = call(label)
    caller.ask(TOUCH)
    assert refused(caller, f'{label} may not start agy')


@pytest.mark.parametrize('agent', ['claude-code', 'antigravity', 'nobody'])
def test_refuses_agents_that_take_no_hand_off(call, agent):
    caller = call()
    caller.ask({**TOUCH, 'agent': agent})
    assert refused(caller, f'{CLAUDE} may not start {agent}')


def test_refuses_another_user(call, machine):
    """The UID is the kernel's, of the process that connected; here the owner is someone else."""
    machine.owner(uid=machine.uid + 1)
    caller = call()
    caller.ask(TOUCH)
    assert refused(caller, f'uid {machine.uid} may not use the hand-off')


@pytest.mark.parametrize('decoy', [False, True], ids=['gone', 'another folder at its path'])
def test_refuses_a_directory_it_cannot_find_again(call, tmp_path, decoy):
    """A caller has its own mount namespace, so its path may lead somewhere else here. A removed
    folder shows the same without one: its path becomes "work (deleted)", which can exist."""
    work = tmp_path / 'work'
    work.mkdir()
    cwd = os.open(work, os.O_RDONLY | os.O_DIRECTORY)
    work.rmdir()
    if decoy:
        (tmp_path / 'work (deleted)').mkdir()
    caller = call()
    caller.ask(TOUCH, cwd=cwd)
    os.close(cwd)
    assert refused(caller, f'working directory {work} (deleted) is not available here')
    assert not (tmp_path / 'work (deleted)/ran').exists()


def test_refuses_a_directory_the_caller_cannot_read(call, tmp_path):
    """An O_PATH descriptor needs no read access to get, and AppArmor does not mediate it."""
    work = tmp_path / 'work'
    work.mkdir(mode=0o300)
    with pytest.raises(PermissionError):
        os.open(work, os.O_RDONLY | os.O_DIRECTORY)
    cwd = os.open(work, os.O_PATH | os.O_DIRECTORY)
    work.chmod(0o700)  # it has its descriptor; pytest cleans up here later
    caller = call()
    caller.ask(TOUCH, cwd=cwd)
    os.close(cwd)
    assert refused(caller, 'a descriptor opened with O_PATH proves no access')
    assert not (work / 'ran').exists()


@pytest.mark.parametrize('stream', ['stdin', 'stdout', 'stderr'])
def test_refuses_a_terminal(call, terminal, stream):
    """The launcher never passes one, but a caller can talk to the socket without it."""
    caller = call()
    caller.ask(TOUCH, **{stream: terminal})
    assert refused(caller, 'a terminal is never passed to an agent', heard=stream != 'stderr')


def test_refuses_a_terminal_behind_o_path(call, terminal):
    """isatty() says no to it, but the agent could open /proc/self/fd/0 again."""
    stdin = os.open(os.ttyname(terminal), os.O_PATH)
    assert not os.isatty(stdin)
    caller = call()
    caller.ask(TOUCH, stdin=stdin)
    os.close(stdin)
    assert refused(caller, 'a descriptor opened with O_PATH proves no access')


@pytest.mark.parametrize('argument', ['touch ran\0', 'touch ran\ud800'], ids=['NUL', 'surrogate'])
def test_refuses_arguments_that_no_program_can_get(call, argument):
    caller = call()
    caller.ask({**TOUCH, 'args': [argument]})
    assert refused(caller, 'malformed request')


@pytest.mark.parametrize('label, status', [('unconfined', REFUSED), (CLAUDE, 127)], ids=['refused', 'not started'])
def test_answers_a_caller_that_closed_its_stderr(call, machine, label, status):
    (machine.root / 'launcher').unlink()
    reader, stderr = os.pipe()
    os.close(reader)
    caller = call(label)
    caller.ask(TOUCH, stderr=stderr)
    os.close(stderr)
    assert caller.status() == status


def test_answers_for_a_directory_whose_name_is_not_text(call, tmp_path):
    work = os.fsencode(tmp_path) + b'/\xff'
    os.mkdir(work)
    cwd = os.open(work, os.O_RDONLY | os.O_DIRECTORY)
    os.rmdir(work)
    caller = call()
    caller.ask(TOUCH, cwd=cwd)
    os.close(cwd)
    assert refused(caller, f'working directory {tmp_path}/\\udcff (deleted) is not available here')


# --- the launcher's end ---

class Delegation:
    """`agy ARGS` typed inside Claude's guard: the launcher there, and the socket it connects to."""

    def __init__(self, machine, handoff):
        path = machine.root / 'handoff.sock'
        self.handoff = handoff
        self.launcher = machine.install('harness-guard', HANDOFF=str(path))
        self.listener = socket.socket(socket.AF_UNIX)
        self.listener.bind(str(path))
        self.listener.listen()
        self.listener.settimeout(WAIT)
        self.processes = []

    def start(self, *args, **streams):
        streams = {'stdin': subprocess.DEVNULL, 'stdout': subprocess.PIPE, 'stderr': subprocess.PIPE, **streams}
        self.processes.append(subprocess.Popen(labelled(CLAUDE, self.launcher, 'agy', *args), **streams))
        return self.processes[-1]

    def accept(self):
        """What systemd does with a connection (Accept=yes)."""
        conn, _ = self.listener.accept()
        with conn:
            self.processes.append(subprocess.Popen(labelled(CLAUDE, self.handoff), stdin=conn,
                                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
        return self.processes[-1]

    def connected(self):
        self.listener.settimeout(0)
        with contextlib.suppress(BlockingIOError):
            self.listener.accept()[0].close()
            return True
        return False

    def close(self):
        self.listener.close()
        for process in self.processes:
            process.kill()
            process.communicate(timeout=WAIT)


@pytest.fixture
def delegation(machine, handoff):
    delegation = Delegation(machine, handoff)
    yield delegation
    delegation.close()


@pytest.mark.parametrize('script, status', [('exit 7', 7), ('kill -KILL $$', 128 + 9)])
def test_launcher_ends_with_the_agents_status(delegation, script, status):
    launcher = delegation.start(script)
    delegation.accept()
    assert launcher.wait(WAIT) == status


def test_launcher_passes_arguments_streams_and_directory(delegation, tmp_path):
    """Any argument that a program can get, byte for byte."""
    args = [b'', b'two words', b'line\nbreak', '反重力'.encode(), b'\xff\xfe', b'--print']
    launcher = delegation.start('pwd; cat; printf "%s|" "$@" >&2', 'sh', *args, stdin=subprocess.PIPE, cwd=tmp_path)
    delegation.accept()
    out, err = launcher.communicate(b'from stdin', timeout=WAIT)
    assert out == f'{tmp_path}\nfrom stdin'.encode()
    assert err == b''.join(arg + b'|' for arg in args)


def test_agent_is_stopped_when_the_launcher_is_killed(delegation):
    launcher = delegation.start('echo started; sleep 60')
    service = delegation.accept()
    assert os.read(launcher.stdout.fileno(), 100) == b'started\n'
    launcher.send_signal(signal.SIGKILL)
    assert read_all(launcher.stdout.fileno()) == b''
    assert service.wait(WAIT) == 0


def test_launcher_reports_a_hand_off_that_stops_early(delegation):
    launcher = delegation.start('exit 0')
    conn, _ = delegation.listener.accept()
    with conn:
        conn.recv(1 << 16)
    _, err = launcher.communicate(timeout=WAIT)
    assert launcher.returncode == 1 and b'stopped before agy finished' in err


def test_launcher_reports_that_nobody_listens(delegation):
    delegation.listener.close()
    launcher = delegation.start('exit 0')
    _, err = launcher.communicate(timeout=WAIT)
    assert launcher.returncode == 1 and b'is harness-guard-handoff.socket running?' in err


@pytest.mark.parametrize('stream', ['stdout', 'stderr'])
def test_launcher_refuses_to_pass_a_terminal(delegation, terminal, stream):
    launcher = delegation.start('exit 0', **{stream: terminal})
    assert launcher.wait(WAIT) == 1
    if stream == 'stdout':
        assert b'needs its output redirected' in launcher.stderr.read()
    assert not delegation.connected()


def test_launcher_replaces_a_terminal_stdin_with_nothing(delegation, terminal):
    launcher = delegation.start('[ ! -t 0 ] && cat && echo end', stdin=terminal)
    delegation.accept()
    out, _ = launcher.communicate(timeout=WAIT)
    assert (launcher.returncode, out) == (0, b'end\n')
