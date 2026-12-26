"""bin/harness-guard: what the agent gets, and that it never starts unconfined."""
import contextlib
import io
import os
import subprocess
import sys
from types import SimpleNamespace

import pytest

CLAUDE = 'claude-code-guard (enforce)'


@pytest.fixture
def launcher(machine, monkeypatch):
    """The launcher as a module, outside every guard. What would change this process for good
    (closing descriptors, no_new_privs, a new namespace) or start an agent fails the test
    unless the test replaces it. So does confine(): the real profiles may be loaded here."""
    module = machine.load('harness-guard')

    def unexpected(name):
        def call(*args, **kw):
            pytest.fail(f'unexpected {name}{args}')
        return call
    module.libc = SimpleNamespace(prctl=unexpected('prctl'), mount=unexpected('mount'))
    monkeypatch.setattr(module, 'open', unexpected('open'), raising=False)
    monkeypatch.setattr(module, 'label', lambda: 'unconfined')
    for name in ('execve', 'unshare', 'closerange'):
        monkeypatch.setattr(os, name, unexpected(name))
    monkeypatch.setattr(subprocess, 'run', unexpected('run'))
    return module


def specs(module):
    return {p.stem: module.tomllib.loads(p.read_text()) for p in (module.ETC / 'agents').glob('*.toml')}


# --- expand ---

@pytest.mark.parametrize('path, expected', [
    ('~/src', '{home}/src'),
    ('/tmp/claude-{uid}', '/tmp/claude-{number}'),
    ('unix:/run/user/{uid}/pulse/native', 'unix:/run/user/{number}/pulse/native'),
    ('/opt/~/x', '/opt/~/x'),
    ('~other/x', '~other/x'),
])
def test_expand(launcher, machine, path, expected):
    assert launcher.expand(path) == expected.replace('{home}', str(machine.home)).replace('{number}', str(machine.uid))


# --- environment ---

# Where the guard decides the value itself, whatever the caller has.
FIXED = {'HOME', 'USER', 'LOGNAME', 'PATH', 'BROWSER', 'XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS', 'TMPDIR',
         'XDG_CACHE_HOME', 'NPM_CONFIG_CACHE', 'NPM_CONFIG_USERCONFIG', 'COREPACK_HOME', 'PNPM_HOME',
         'CARGO_HOME', 'RUSTUP_HOME', 'HISTFILE', 'GH_CONFIG_DIR', 'GIT_CONFIG_GLOBAL', 'GIT_CONFIG_NOSYSTEM',
         'GIT_TERMINAL_PROMPT'}
SECRETS = {'SSH_AUTH_SOCK', 'AWS_SECRET_ACCESS_KEY', 'ANTHROPIC_API_KEY', 'GH_TOKEN', 'GITHUB_TOKEN',
           'GNUPGHOME', 'KUBECONFIG', 'DOCKER_HOST', 'LD_PRELOAD', 'LD_LIBRARY_PATH', 'PYTHONPATH',
           'NODE_OPTIONS', 'BASH_ENV', 'SOME_VARIABLE_NOBODY_THOUGHT_OF'}


@pytest.mark.parametrize('agent', ['claude-code', 'claude-desktop', 'agy', 'antigravity'])
def test_environment_is_an_allowlist(launcher, monkeypatch, agent):
    """Every variable the caller has reads "poison"; only the named ones get through."""
    spec = specs(launcher)[agent]
    kept = set(launcher.KEEP) | set(spec.get('keep_env', ()))
    assert not kept & (FIXED | SECRETS)
    monkeypatch.setattr(os, 'environ', dict.fromkeys(FIXED | SECRETS | kept | set(spec.get('env', ())), 'poison'))
    env = launcher.environment(spec, {})
    assert {name for name, value in env.items() if 'poison' in value} == kept
    assert set(env) == kept | FIXED | set(spec.get('env', ()))


def test_keep_env_is_per_agent(launcher, monkeypatch):
    monkeypatch.setenv('WAYLAND_DISPLAY', 'wayland-0')
    assert launcher.environment(specs(launcher)['claude-desktop'], {})['WAYLAND_DISPLAY'] == 'wayland-0'
    assert 'WAYLAND_DISPLAY' not in launcher.environment(specs(launcher)['claude-code'], {})


def test_caches_are_the_guards_own(launcher, machine):
    """What the guard writes to its caches must never be what unguarded tools execute."""
    env = launcher.environment(specs(launcher)['claude-code'], {})
    for name in ('XDG_CACHE_HOME', 'NPM_CONFIG_CACHE', 'NPM_CONFIG_USERCONFIG', 'COREPACK_HOME', 'PNPM_HOME',
                 'CARGO_HOME', 'HISTFILE', 'GH_CONFIG_DIR'):
        assert f'{env[name]}/'.startswith(f'{machine.home}/.cache/claude-guard/'), name


# --- GitHub token ---

@pytest.fixture
def gh(launcher, machine, monkeypatch):
    """gh(SCRIPT) puts a stand-in where the launcher runs /usr/bin/gh, with a fiftieth of its timeout."""
    def install(script):
        program = machine.root / 'gh'
        if script is not None:
            program.write_text(f'#!/bin/sh\n{script}\n')
            program.chmod(0o755)

        def run(command, *, timeout, check, capture_output, **kw):
            assert command[0] == '/usr/bin/gh' and capture_output and not check
            with subprocess.Popen([str(program), *command[1:]], stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, **kw) as p:
                try:
                    out, _ = p.communicate(timeout=timeout / 50)
                except subprocess.TimeoutExpired:
                    p.kill()
                    raise
                return SimpleNamespace(stdout=out)
        monkeypatch.setattr(subprocess, 'run', run)
    for name in ('GH_TOKEN', 'GITHUB_TOKEN'):
        monkeypatch.delenv(name, raising=False)
    return install


def token(launcher, policy):
    return launcher.environment(specs(launcher)['claude-code'], policy).get('GH_TOKEN')


def test_token_comes_from_gh(launcher, machine, gh):
    gh('[ "$*" = "auth token --hostname github.com" ] && [ -z "$GITHUB_TOKEN" ] && echo "gh:$GH_CONFIG_DIR"')
    assert token(launcher, {'github_token': True}) == f'gh:{machine.home}/.config/gh'


@pytest.mark.parametrize('environ, expected', [
    ({'GH_TOKEN': 'one', 'GITHUB_TOKEN': 'two'}, 'one'),
    ({'GITHUB_TOKEN': 'two'}, 'two'),
])
def test_token_from_the_environment_comes_first(launcher, monkeypatch, gh, environ, expected):
    gh('echo from-gh')
    for name, value in environ.items():
        monkeypatch.setenv(name, value)
    assert token(launcher, {'github_token': True}) == expected


@pytest.mark.parametrize('policy', [{}, {'github_token': False}, {'github_token': 'false'}, {'github_token': 0}])
def test_no_token_unless_the_policy_says_so(launcher, monkeypatch, policy):
    """Not even a look at gh: the launcher fixture fails the test if it runs."""
    monkeypatch.setenv('GH_TOKEN', 'secret')
    monkeypatch.setenv('GITHUB_TOKEN', 'secret')
    assert 'secret' not in launcher.environment(specs(launcher)['claude-code'], policy).values()


@pytest.mark.parametrize('script', [None, 'exit 1', 'sleep 5; echo late'], ids=['missing', 'signed out', 'slow'])
def test_agent_starts_without_a_token(launcher, gh, script):
    gh(script)
    env = launcher.environment(specs(launcher)['claude-code'], {'github_token': True})
    assert 'GH_TOKEN' not in env


# --- Node ---

@pytest.mark.parametrize('default, expected', [
    ('22', 'v22.10.0'),
    ('v22.9.1', 'v22.9.1'),
    ('22.9', 'v22.9.1'),
    ('22.1', 'v24.1.0'),      # not 22.10: no such version, so the newest
    ('18', 'v24.1.0'),        # not installed
    ('lts/*', 'v24.1.0'),     # an alias this does not follow
    (None, 'v24.1.0'),
])
def test_node_is_nvms_default(launcher, machine, default, expected):
    for name in ('v22.9.1', 'v22.10.0', 'v24.1.0', 'v9.11.2', 'v25.0.0-nightly', 'system'):
        (machine.home / '.nvm/versions/node' / name / 'bin').mkdir(parents=True)
    if default:
        (machine.home / '.nvm/alias').mkdir()
        (machine.home / '.nvm/alias/default').write_text(f'{default}\n')
    path = machine.home / '.nvm/versions/node' / expected / 'bin'
    assert launcher.node_bin() == path
    assert str(path) in launcher.environment(specs(launcher)['claude-code'], {})['PATH'].split(':')


@pytest.mark.parametrize('folder', [None, '.nvm/versions/node'], ids=['no nvm', 'no version'])
def test_no_node_leaves_no_gap_in_path(launcher, machine, folder):
    """An empty PATH entry is the current directory, which agents write to."""
    if folder:
        (machine.home / folder).mkdir(parents=True)
    assert launcher.node_bin() is None
    path = launcher.environment(specs(launcher)['claude-code'], {})['PATH'].split(':')
    assert path[0] == launcher.GUARD_BIN
    assert all(entry.startswith('/') for entry in path)


# --- private directories ---

def test_private_dir_is_created_for_the_owner_only(launcher, tmp_path):
    path = tmp_path / 'a/b'
    launcher.private_dir(path)
    assert path.stat().st_mode & 0o777 == 0o700
    launcher.private_dir(path)  # and accepted the next time


def plant_symlink(path):
    path.with_name('elsewhere').mkdir(mode=0o700)
    path.symlink_to('elsewhere')


@pytest.mark.parametrize('plant', [
    plant_symlink,
    lambda path: path.symlink_to('nowhere'),
    lambda path: path.write_text(''),
    lambda path: (path.mkdir(), path.chmod(0o770)),
    lambda path: (path.mkdir(), path.chmod(0o707)),
], ids=['symlink', 'dangling symlink', 'file', 'group-writable', 'world-writable'])
def test_private_dir_refuses(launcher, tmp_path, plant):
    plant(tmp_path / 'claude-1000')
    with pytest.raises((RuntimeError, FileExistsError)):
        launcher.private_dir(tmp_path / 'claude-1000')


def test_private_dir_refuses_another_users(launcher, tmp_path):
    launcher.private_dir(tmp_path / 'claude-1000')
    launcher.UID += 1  # now the folder is somebody else's
    with pytest.raises(RuntimeError, match='not a folder of tester'):
        launcher.private_dir(tmp_path / 'claude-1000')


# --- latest version ---

@pytest.fixture
def versions(tmp_path):
    (tmp_path / 'versions').mkdir()
    for name in ('2.1.9', '2.1.10', '2.0.99', '2.1.11.partial', 'latest'):
        (tmp_path / 'versions' / name).write_text('')
    return tmp_path / 'versions'


def test_link_latest_orders_versions_by_number(launcher, tmp_path, versions):
    launcher.link_latest(str(tmp_path / 'claude'), str(versions))
    assert os.readlink(tmp_path / 'claude') == str(versions / '2.1.10')


@pytest.mark.parametrize('selected, expected', [('2.0.99', '2.0.99'), ('2.1.8', '2.1.10')],
                         ids=['keeps the selected version', 'replaces a removed one'])
def test_link_latest_with_a_link(launcher, tmp_path, versions, selected, expected):
    (tmp_path / 'claude').symlink_to(versions / selected)
    launcher.link_latest(str(tmp_path / 'claude'), str(versions))
    assert os.readlink(tmp_path / 'claude') == str(versions / expected)


def test_link_latest_refuses_without_a_version(launcher, tmp_path):
    (tmp_path / 'versions').mkdir()
    (tmp_path / 'versions/2.1.11.partial').write_text('')
    with pytest.raises(RuntimeError, match='no version'):
        launcher.link_latest(str(tmp_path / 'claude'), str(tmp_path / 'versions'))
    assert not os.path.lexists(tmp_path / 'claude')


# --- confinement ---

@pytest.fixture
def kernel(launcher, monkeypatch):
    """/proc/self/attr/current and prctl, recording what the launcher asks of them."""
    state = SimpleNamespace(after=CLAUDE, error=None, prctl=0, asked=[])

    class Attribute(io.StringIO):
        def write(self, text):
            if state.error:
                raise state.error
            state.asked.append(text)
            monkeypatch.setattr(launcher, 'label', lambda: state.after)

    def attribute(path, mode):
        assert (path, mode) == ('/proc/self/attr/current', 'w')
        return Attribute()

    def prctl(*args):
        state.asked.append(args)
        return state.prctl
    monkeypatch.setattr(launcher, 'open', attribute)
    launcher.libc.prctl = prctl
    return state


def test_confine_switches_profile_and_drops_privileges(launcher, kernel):
    launcher.confine('claude-code-guard')
    assert kernel.asked == ['changeprofile claude-code-guard', (38, 1, 0, 0, 0)]  # PR_SET_NO_NEW_PRIVS


NOT_CONFINED = ['claude-code-guard (complain)', 'claude-code-guard//&unconfined (enforce)', 'agy-guard (enforce)',
                'claude-code-guard', 'unconfined', '']


@pytest.mark.parametrize('after', NOT_CONFINED)
def test_confine_refuses_any_label_but_enforce(launcher, kernel, after):
    kernel.after = after
    with pytest.raises(RuntimeError, match='not enforcing'):
        launcher.confine('claude-code-guard')


def test_confine_refuses_without_no_new_privs(launcher, kernel):
    kernel.prctl = -1
    with pytest.raises(OSError, match='NO_NEW_PRIVS'):
        launcher.confine('claude-code-guard')


def test_namespace_maps_the_owners_user_and_group(launcher, machine, monkeypatch):
    """The kernel lets an unprivileged process map only its own effective UID and GID, and
    the two numbers can differ. Once unshared, both read as nobody until they are mapped."""
    written, group = {}, [4242]
    monkeypatch.setattr(os, 'getegid', lambda: group[0])
    monkeypatch.setattr(os, 'unshare', lambda flags: group.__setitem__(0, 65534))
    monkeypatch.setattr(launcher.Path, 'write_text', lambda self, text: written.__setitem__(str(self), text))
    launcher.libc.mount = lambda *args: 0
    launcher.namespace()
    assert written == {'/proc/self/setgroups': 'deny', '/proc/self/uid_map': f'{machine.uid} {machine.uid} 1',
                       '/proc/self/gid_map': '4242 4242 1'}


# --- main ---

class Started(BaseException):
    """Raised in place of exec, which would replace the test."""


@pytest.fixture
def main(launcher, monkeypatch):
    """main(ARGS...) up to exec, returning the calls that matter in order."""
    calls = []

    def record(name, result=None):
        def call(*args, **kw):
            calls.append((name, *args))
            if isinstance(result, BaseException):
                raise result
            return result
        return call
    monkeypatch.setattr(os, 'execve', record('execve', Started()))
    monkeypatch.setattr(os, 'closerange', record('closerange'))
    monkeypatch.setattr(subprocess, 'run', record('run', SimpleNamespace(stdout='token-from-gh\n')))
    really_confine = launcher.confine
    for name in ('confine', 'private_dir', 'link_latest', 'namespace'):
        monkeypatch.setattr(launcher, name, record(name))
    monkeypatch.setattr(launcher, 'handoff', record('handoff', 7))
    for name in ('GH_TOKEN', 'GITHUB_TOKEN'):
        monkeypatch.delenv(name, raising=False)

    def run(*args):
        monkeypatch.setattr(sys, 'argv', ['harness-guard', *args])
        with contextlib.suppress(Started):
            launcher.main()
        return calls
    run.calls, run.really_confine = calls, really_confine
    return run


def test_main_confines_before_anything_the_agent_controls(main, machine):
    """Before the switch, only root's own gh runs. The folders, the version link and the mounts
    are the agent's to tamper with, so they are only touched from inside the guard."""
    calls = main('claude-code', '--resume')
    names = [call[0] for call in calls]
    switch = names.index('confine')
    assert calls[switch] == ('confine', 'claude-code-guard')
    assert names[:switch] == ['run', 'closerange']
    assert calls[0][1][0] == '/usr/bin/gh'
    assert calls[1] == ('closerange', 3, 1 << 20)  # a descriptor opened outside is not checked again inside
    assert names[switch + 1:] == ['private_dir'] * 3 + ['link_latest', 'namespace', 'execve']
    private_view = (f'{machine.home}/.local/state/claude/guard-bin', f'{machine.home}/.local/bin')
    assert calls[-2] == ('namespace', [private_view])
    program, argv, env = calls[-1][1:]
    assert (program, argv) == (f'{machine.home}/.local/bin/claude', ['claude', '--resume'])
    assert env['GH_TOKEN'] == 'token-from-gh'


@pytest.mark.parametrize('after', ['not loaded', *NOT_CONFINED])
def test_main_starts_nothing_it_could_not_confine(main, launcher, kernel, monkeypatch, after):
    """The real confine(), on a kernel that refuses the switch or answers with another label."""
    monkeypatch.setattr(launcher, 'confine', main.really_confine)
    kernel.after = after
    if after == 'not loaded':
        kernel.error = FileNotFoundError(2, 'No such file or directory')
    with pytest.raises((OSError, RuntimeError)):
        main('claude-code')
    assert [call[0] for call in main.calls] == ['run', 'closerange']


def test_main_starts_nothing_when_the_profile_is_not_loaded(machine):
    """The same with the real program and the real kernel, and a profile that nobody has."""
    started = machine.root / 'started'
    (machine.root / 'agent').write_text(f'#!/bin/sh\ntouch {started}\n')
    (machine.root / 'agent').chmod(0o755)
    (machine.etc / 'agents/claude-code.toml').write_text(
        f'profile = "harness-guard-test-absent"\nexec = "{machine.root}/agent"\n'
        f'cache = "{machine.root}/cache"\ntmp = "{machine.root}/tmp"\n')
    result = subprocess.run([sys.executable, '-I', machine.install('harness-guard'), 'claude-code'], check=False,
                            env={**os.environ, 'GH_TOKEN': 'x'}, capture_output=True, text=True, timeout=30)
    assert result.returncode == 1 and result.stderr.startswith('harness-guard: [Errno '), result.stderr
    assert not started.exists() and not (machine.root / 'cache').exists()


def test_nested_start_keeps_the_environment(main, launcher, monkeypatch):
    """Desktop starting the CLI: already guarded, and the SDK talks through the environment."""
    monkeypatch.setattr(launcher, 'label', lambda: 'claude-desktop-guard (enforce)')
    monkeypatch.setenv('CLAUDE_CODE_SDK_CHANNEL', 'fd:7')
    calls = main('claude-code')
    assert [call[0] for call in calls] == ['private_dir'] * 3 + ['link_latest', 'namespace', 'execve']
    assert calls[-1][3] == dict(os.environ)


@pytest.mark.parametrize('label', ['claude-code-guard (complain)', 'claude-code-guard//&unconfined (enforce)',
                                   'claude-desktop (unconfined)'])
def test_only_an_enforcing_guard_counts_as_nested(main, launcher, monkeypatch, label):
    monkeypatch.setattr(launcher, 'label', lambda: label)
    assert ('confine', 'claude-code-guard') in main('claude-code')


@pytest.mark.parametrize('label, handed_off', [('claude-code-guard (enforce)', True),
                                               ('claude-desktop-guard (enforce)', True),
                                               ('antigravity-guard (enforce)', False),
                                               ('agy-guard (enforce)', False),
                                               ('claude-code-guard (complain)', False),
                                               ('unconfined', False)])
def test_only_claudes_guards_hand_agy_off(main, launcher, monkeypatch, label, handed_off):
    monkeypatch.setattr(launcher, 'label', lambda: label)
    if handed_off:
        with pytest.raises(SystemExit) as status:
            main('agy', '-p', 'hello')
        assert status.value.code == 7
        assert main.calls == [('handoff', 'agy', ['-p', 'hello'])]
    else:
        assert 'handoff' not in [call[0] for call in main('agy', '-p', 'hello')]


def test_agents_own_switches_come_first(main):
    """After `--` or a file argument they would no longer be switches."""
    program, argv, _ = main('claude-desktop', '--', 'file')[-1][1:]
    assert argv[0] == program == '/usr/lib/claude-desktop/claude-desktop.real'
    assert '--password-store=kwallet6' in argv[1:-2] and argv[-2:] == ['--', 'file']


@pytest.mark.parametrize('args', [(), ('',), ('nobody',), ('../agents/agy',), ('claude-code\n',), ('Claude',)])
def test_main_refuses_unknown_agents(main, args):
    with pytest.raises(RuntimeError, match='usage|unknown agent'):
        main(*args)
    assert not main.calls


def test_main_refuses_another_user(main, machine, launcher):
    launcher.UID += 1
    with pytest.raises(RuntimeError, match='run as tester'):
        main('claude-code')
    assert not main.calls
