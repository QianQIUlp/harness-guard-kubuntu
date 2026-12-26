"""Guarding is all or nothing: whatever fails or is killed halfway, `status` never says an
agent is guarded that is not, and the machine can always be put back exactly."""
import fcntl
import json
import os
import shutil
import signal
import types
from dataclasses import asdict

import pytest
from setup_machine import AGENTS, SetupMachine, State


@pytest.fixture
def machine(machine):
    machine = SetupMachine(machine)
    shutil.rmtree(machine.home / '.local/state')  # so that every folder has to be created
    return machine


def fail_once(at):
    def interrupt(change):
        if change == at:
            raise OSError(5, f'change {at}\nfailed')  # some tools print more than one line
    return interrupt


def fail_from(at):
    def interrupt(change):
        if change >= at:
            raise OSError(5, f'change {at} and all later ones failed')
    return interrupt


def each_change(machine, interrupt, *command):
    """Run COMMAND over and over, interrupted at its first change, its second, and so on,
    until it needs no more changes. The caller puts the machine back after each."""
    at = 0
    while True:
        at += 1
        machine.changes, machine.interrupt = 0, interrupt(at)
        result = machine.cli(*command)
        machine.interrupt = None
        if machine.changes < at:
            assert result[0] == 0, result[1]
            return
        yield result


def assert_put_back(machine, before, output):
    if 'module vhost_vsock is in use; it unloads at the next boot' in output:
        machine.state.modules.clear()  # the next boot
    assert machine.snapshot() == before, output


def report(machine, agent):
    status, output = machine.cli('status', '--json')
    assert status == 0, output
    return {a['agent']: a for a in json.loads(output)['agents']}[agent]


def assert_open(machine, agent):
    """Status says that AGENT is not guarded, and exits with a failure."""
    status, output = machine.cli('status')
    line, = (line for line in output.splitlines() if f' {agent}: ' in line)
    assert status == 1 and line.startswith('  FAIL  '), output
    assert not report(machine, agent)['guarded']


def warnings(output):
    return [line for line in output.splitlines() if line.startswith('  warn  ')]


@pytest.fixture
def failures(machine):
    """The steps of a plan that failed since this was last cleared."""
    apply, failures = machine.setup.apply, {}

    def note(item, content):
        try:
            apply(item, content)
        except Exception:
            failures[machine.setup.key(item)] = item
            raise
    machine.setup.apply = note
    return failures


def assert_guarded_without(machine, agent, failures, output):
    """AGENT is guarded; guard, status and the receipt each name every extra in FAILURES."""
    now = machine.cli('status')[1]
    assert f'  ok    {agent}: guarded since' in now, now
    lost = {item['extra'] for item in failures.values()}
    for text in (output, now):
        lines = [line for line in warnings(text) if line.startswith(f'  warn  {agent}: ')]
        assert len(lines) == len(lost), text
        for what in lost:
            line, = (line for line in lines if line.startswith(f'  warn  {agent}: {what}: '))
            assert 'failed' in line and f'sudo harness-guard-setup guard {agent}' in line
    about = report(machine, agent)
    assert about['guarded'] and not about['incomplete'] and len(about['missing']) == len(lost)
    assert sum('did not work' in item['text'] for item in about['items']) == len(failures)


@pytest.mark.parametrize('agent', AGENTS)
def test_a_failing_step_is_undone_and_a_failing_extra_is_reported(machine, agent, failures):
    before, failed = machine.snapshot(), set()
    steps = {machine.setup.key(item): 'extra' in item for item in machine.setup.plan(agent)}

    for status, output in each_change(machine, fail_once, 'guard', agent):
        if status == 0:
            assert all(steps[step] for step in failures), output
            assert_guarded_without(machine, agent, failures, output)
            assert machine.cli('release', '--all')[0] == 0
        else:
            assert not any(steps[step] for step in failures), output
            assert 'failed' in output  # the original error
            assert 'changed since' not in output  # nobody else did anything here
            assert_open(machine, agent)
            assert not list(machine.receipts.iterdir())
        assert_put_back(machine, before, output)
        failed |= set(failures)
        failures.clear()
    assert failed == set(steps)  # every step of the plan has failed at least once


def test_which_steps_are_extras(machine):
    """Spelled out, because the tests above believe the plan: an entry point marked as an extra
    would leave an agent unguarded and called guarded."""
    setup = machine.setup
    extras = {agent: [setup.key(item) for item in setup.plan(agent) if 'extra' in item] for agent in AGENTS}
    assert extras == {
        'claude-code': [], 'antigravity': [],
        'agy': [('unit', None, None)],
        'claude-desktop': [('file', setup.VSOCK_MODULE, None), ('file', setup.VSOCK_RULE, None),
                           ('module', None, 'vhost_vsock'), ('acl', setup.VSOCK, None)]}


@pytest.mark.parametrize('then', ['release', 'guard'])
@pytest.mark.parametrize('agent', ['claude-desktop', 'agy'])
def test_extras_that_stop_halfway(machine, agent, failures, then):
    """One change of an extra fails and so does every later one, up to the end of the plan: the
    agent is guarded, guarding again completes it, and releasing it finds what was half done."""
    before = machine.snapshot()
    assert machine.cli('guard', agent)[0] == 0
    guarded = machine.snapshot(times=False)
    assert machine.cli('release', '--all')[0] == 0
    tool, halfway = machine.tool, 0

    def works_again(name, args):
        if name == 'harness-guard-apply':
            machine.interrupt = None
        return tool(name, args)
    machine.tool = works_again

    for status, output in each_change(machine, fail_from, 'guard', agent):
        if status == 0:
            assert_guarded_without(machine, agent, failures, output)
            halfway += bool(failures) and machine.snapshot(times=False) != guarded
            if then == 'guard':
                failures.clear()
                status, output = machine.cli('guard', agent)
                assert status == 0
                assert_guarded_without(machine, agent, {}, output)
                assert machine.snapshot(times=False) == guarded
        assert machine.cli('release', '--all')[0] == 0
        assert_put_back(machine, before, output)
        failures.clear()
    assert halfway >= sum('extra' in item for item in machine.setup.plan(agent))


def test_a_machine_without_the_module_can_guard_claude_desktop(machine):
    machine.has_vsock = False
    device = machine.root / 'dev/vhost-vsock'
    device.unlink()
    before = machine.snapshot()
    expected = ("  warn  claude-desktop: Cowork's VM will not start: /usr/sbin/modprobe vhost_vsock: modprobe: FATAL: "
                'Module vhost_vsock not found in directory /lib/modules/7.0.0; '
                f'/usr/bin/setfacl -m u:{os.getuid()}:rw {device}: setfacl: {device}: No such file or directory '
                '(to try again: sudo harness-guard-setup guard claude-desktop)')
    for command in ('guard', '--detected'), ('guard', 'claude-desktop'), ('status',):
        status, output = machine.cli(*command)  # exit status 0: every guard holds
        assert status == 0 and warnings(output) == [expected]
        assert machine.desktop.read_bytes() == machine.forwarder('claude-desktop')
    status, output = machine.cli('guard', 'claude-code')
    assert status == 0 and not warnings(output)  # that was about another agent
    assert machine.cli('release', '--all')[0] == 0
    assert machine.snapshot() == before


def test_a_module_that_is_loaded_already_is_enough(machine):
    """After a kernel upgrade, the running kernel's modules may be gone from the disk."""
    assert machine.cli('guard', 'claude-desktop')[0] == 0
    machine.has_vsock = False
    status, output = machine.cli('guard', 'claude-desktop')
    assert status == 0 and not warnings(output)


def rules_in_a_linked_folder(machine):
    rules = machine.root / 'etc/udev/rules.d'
    rules.rename(rules.with_name('elsewhere'))
    rules.symlink_to('elsewhere')

    def mend():
        rules.unlink()
        rules.with_name('elsewhere').rename(rules)
    return 'symlink', mend


def rule_too_large_for_a_receipt(machine):
    rule = machine.root / 'etc/udev/rules.d/70-claude-vhost-vsock.rules'
    machine.file(rule, b'# mine\n' * (1 << 18))
    return 'too large', rule.unlink


@pytest.mark.parametrize('start', [rules_in_a_linked_folder, rule_too_large_for_a_receipt])
def test_an_extra_whose_original_cannot_be_recorded_is_left_alone(machine, start):
    """It could not be put back, so it is not touched, and that is no reason not to guard."""
    why, mend = start(machine)
    before, rules = machine.snapshot(), machine.root / 'etc/udev/rules.d'
    content = [p.read_bytes() for p in rules.iterdir()]
    for _ in range(2):
        status, output = machine.cli('guard', 'claude-desktop')
        line, = warnings(output)
        assert status == 0 and "Cowork's VM will not start after a reboot: " in line and why in line
        assert [p.read_bytes() for p in rules.iterdir()] == content
    assert machine.cli('release', '--all')[0] == 0
    assert machine.snapshot() == before

    assert machine.cli('guard', 'claude-desktop')[0] == 0
    mend()
    status, output = machine.cli('guard', 'claude-desktop')
    rule, = rules.iterdir()
    assert status == 0 and not warnings(output) and b'setfacl' in rule.read_bytes()
    assert machine.cli('release', '--all')[0] == 0
    assert not rule.exists()


def test_a_receipt_from_0_7_does_not_make_an_extra_fatal(machine):
    """Which steps are extras is for this version's plan to say, not for an old receipt."""
    assert machine.cli('guard', 'claude-desktop')[0] == 0
    path = machine.receipts / 'claude-desktop.json'
    receipt = json.loads(path.read_text())
    for item in receipt['items']:
        item.pop('extra', None)
    path.write_text(json.dumps(receipt))
    machine.state.modules.clear()
    machine.has_vsock = False
    status, output = machine.cli('guard', 'claude-desktop')
    assert status == 0 and "Cowork's VM will not start: " in output
    assert report(machine, 'claude-desktop')['guarded']


@pytest.mark.parametrize('agent', AGENTS)
def test_when_undoing_fails_too_the_receipt_stays_incomplete(machine, agent):
    before, incomplete = machine.snapshot(), 0
    for status, output in each_change(machine, fail_from, 'guard', agent):
        if status == 0:
            assert report(machine, agent)['guarded']
        else:
            assert_open(machine, agent)
            if machine.snapshot() != before:
                assert report(machine, agent)['incomplete'], output
                incomplete += 1
        assert machine.cli('release', '--all')[0] == 0
        assert_put_back(machine, before, output)
    assert incomplete


def killed_at_each_change(machine, folder, *command):
    """Like each_change(), but with a real SIGKILL, in a child that writes the emulated
    state down first."""
    notes, at = folder / 'state.json', 0

    def write_down():
        notes.write_text(json.dumps(asdict(machine.state)))

    def interrupt(change):
        if change == at:
            write_down()
            os.kill(os.getpid(), signal.SIGKILL)

    while True:
        at += 1
        if not (child := os.fork()):
            machine.changes, machine.interrupt = 0, interrupt
            status, _ = machine.cli(*command)
            write_down()
            os._exit(status)
        result = os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])
        machine.state = State(**json.loads(notes.read_text()))
        if result != -signal.SIGKILL:
            assert result == 0
            return
        yield at


@pytest.mark.parametrize('then', ['release', 'guard'])
@pytest.mark.parametrize('agent', AGENTS)
def test_killed_while_guarding(machine, agent, then, tmp_path_factory):
    before = machine.snapshot()
    assert machine.cli('guard', agent)[0] == 0
    guarded = machine.snapshot(times=False)
    assert machine.cli('release', '--all')[0] == 0

    for at in killed_at_each_change(machine, tmp_path_factory.mktemp('killed'), 'guard', agent):
        assert_open(machine, agent)
        assert report(machine, agent)['incomplete']
        if then == 'guard':
            assert machine.cli('guard', agent)[0] == 0
            assert machine.snapshot(times=False) == guarded, f'killed at change {at}'
            assert report(machine, agent)['guarded']
        assert machine.cli('release', '--all')[0] == 0
        assert machine.snapshot() == before, f'killed at change {at}'
    assert at >= len(machine.setup.plan(agent))


@pytest.mark.parametrize('agent', AGENTS)
def test_killed_while_releasing(machine, agent, tmp_path_factory):
    before = machine.snapshot()
    assert machine.cli('guard', agent)[0] == 0
    for at in killed_at_each_change(machine, tmp_path_factory.mktemp('killed'), 'release', '--all'):
        assert_open(machine, agent)
        assert machine.cli('release', '--all')[0] == 0
        assert machine.snapshot() == before, f'killed at change {at}'
        assert machine.cli('guard', agent)[0] == 0


@pytest.mark.parametrize('interrupt', [fail_once, fail_from])
@pytest.mark.parametrize('agent', AGENTS)
def test_guarding_again_never_loses_the_originals(machine, agent, interrupt):
    """An upgrade that brings other forwarders fails halfway: the agent stays as guarded as
    it is, status stops vouching for it, and releasing still finds the way back."""
    before, launcher = machine.snapshot(), machine.setup.LAUNCHER
    assert machine.cli('guard', agent)[0] == 0
    machine.setup.LAUNCHER = '/usr/libexec/harness-guard/launcher-2'
    for status, output in each_change(machine, interrupt, 'guard', agent):
        if status:
            assert_open(machine, agent)
            assert report(machine, agent)['incomplete'], output
        assert machine.cli('release', '--all')[0] == 0
        assert_put_back(machine, before, output)
        machine.setup.LAUNCHER = launcher
        assert machine.cli('guard', agent)[0] == 0
        machine.setup.LAUNCHER = '/usr/libexec/harness-guard/launcher-2'
    assert report(machine, agent)['guarded']
    assert machine.cli('release', '--all')[0] == 0
    assert machine.snapshot() == before


@pytest.mark.parametrize('interrupt', [fail_once, fail_from])
@pytest.mark.parametrize('agent', AGENTS)
def test_a_release_that_failed_can_be_repeated(machine, agent, interrupt):
    before = machine.snapshot()
    assert machine.cli('guard', agent)[0] == 0
    failed = 0
    for status, output in each_change(machine, interrupt, 'release', '--all'):
        if report(machine, agent)['incomplete']:
            assert status == 1 and 'FAILED' in output
            assert_open(machine, agent)
            failed += 1
        assert machine.cli('release', '--all')[0] == 0
        assert_put_back(machine, before, output)
        assert machine.cli('guard', agent)[0] == 0
    assert failed


def test_a_receipt_from_0_7_counts_as_complete(machine):
    assert machine.cli('guard', 'agy')[0] == 0
    path = machine.receipts / 'agy.json'
    receipt = json.loads(path.read_text())
    assert receipt.pop('complete') is True
    path.write_text(json.dumps(receipt))
    assert report(machine, 'agy')['guarded'] and not report(machine, 'agy')['incomplete']


def test_an_agent_released_by_name_stays_released_when_guarding_it_fails(machine):
    assert machine.cli('guard', 'agy')[0] == machine.cli('release', 'agy')[0] == 0
    machine.changes, machine.interrupt = 0, fail_once(1)
    assert machine.cli('guard', 'agy')[0] == 1
    assert (machine.released / 'agy').exists()


def test_a_failed_reload_is_a_failed_guard(machine):
    """The profiles attach to the vendor's path only after a reload, so without one the
    agent is not guarded yet."""
    before = machine.snapshot()
    tool = machine.tool

    def no_reload(name, args):
        return ('', 1) if name == 'harness-guard-apply' else tool(name, args)
    machine.tool = no_reload
    status, output = machine.cli('guard', 'antigravity')
    assert status == 1 and 'harness-guard-apply' in output
    assert_open(machine, 'antigravity')
    assert machine.snapshot() == before


def test_a_guard_undone_at_the_very_end_is_detached_again(machine, monkeypatch):
    """Interrupted after the reload, before the receipt is complete: a released Antigravity
    that stayed attached by path could not even start."""
    save = machine.setup.save

    def interrupted(path, value):
        if value['complete']:
            raise KeyboardInterrupt
        save(path, value)
    monkeypatch.setattr(machine.setup, 'save', interrupted)
    before = machine.snapshot()
    with pytest.raises(KeyboardInterrupt):
        machine.cli('guard', 'antigravity')
    assert machine.reloads == [['antigravity'], []]
    assert machine.snapshot() == before


def private_agy_without_entry(machine):
    machine.file(machine.agy_real, machine.agy.read_bytes(), 0o755)
    machine.agy.unlink()
    return 'agy'


def desktop_diverted_with_a_forwarder(machine):
    machine.move(machine.desktop, f'{machine.desktop}.real')
    machine.state.diversions[str(machine.desktop)] = f'{machine.desktop}.real'
    machine.file(machine.desktop, b'#!/bin/sh\nexec something else\n', 0o755)
    return 'claude-desktop'


def forwarder_whose_receipt_was_lost(machine):
    machine.claude.unlink()
    machine.file(machine.claude, machine.forwarder('claude-code'), 0o755)
    machine.state.owners[str(machine.claude)] = [0, 0]
    return 'claude-code'


def immutable_forwarder_whose_receipt_was_lost(machine):
    agent = forwarder_whose_receipt_was_lost(machine)
    machine.state.immutable.append(str(machine.claude))
    return agent


def own_immutable_menu_entry(machine):
    machine.state.immutable.append(str(machine.menu))
    return 'antigravity'


@pytest.mark.parametrize('start', [private_agy_without_entry, desktop_diverted_with_a_forwarder,
                                   forwarder_whose_receipt_was_lost,
                                   immutable_forwarder_whose_receipt_was_lost, own_immutable_menu_entry])
def test_unusual_starting_points_are_put_back_too(machine, start):
    agent = start(machine)
    before = machine.snapshot()
    for status, output in each_change(machine, fail_once, 'guard', agent):
        if status == 0:
            assert machine.cli('release', '--all')[0] == 0
        assert_put_back(machine, before, output)
        assert not list(machine.receipts.iterdir())
    assert machine.cli('release', '--all')[0] == 0
    assert machine.snapshot() == before


def test_status_notices_an_entry_point_that_was_replaced(machine):
    """A vendor's reinstall puts its own command back; the receipt alone does not show it."""
    assert machine.cli('guard', 'antigravity')[0] == 0
    machine.app_entry.unlink()
    machine.link(machine.app_entry, machine.app)
    status, output = machine.cli('status')
    assert status == 1
    assert f'  FAIL  antigravity: {machine.app_entry} no longer runs the launcher' in output
    assert machine.cli('guard', 'antigravity')[0] == 0
    assert '  ok    antigravity: guarded since' in machine.cli('status')[1]


def test_only_one_change_at_a_time(machine, monkeypatch):
    before = machine.snapshot()
    machine.receipts.parent.mkdir(parents=True)

    def no_wait(lock, operation):
        fcntl.flock(lock, operation | fcntl.LOCK_NB)
    monkeypatch.setattr(machine.setup, 'fcntl', types.SimpleNamespace(flock=no_wait, LOCK_EX=fcntl.LOCK_EX))
    with open(machine.receipts.parent / 'lock', 'w') as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        status, output = machine.cli('guard', 'agy')
        assert status == 1 and 'temporarily unavailable' in output
    assert machine.snapshot() == before and not machine.receipts.exists()
