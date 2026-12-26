"""What harness-guard says about itself, on a real kernel: every way in which protection can
be missing has to show, and nothing may be called refused that was never tried."""
import re
import shutil
import subprocess

import pytest
from conftest import AGENTS, ENV, HOME, POLICY, sh

APPLY, SETUP = '/usr/sbin/harness-guard-apply', '/usr/sbin/harness-guard-setup'
CHECK = '/usr/libexec/harness-guard/check'
PROFILES = ('harness-guard-launcher', *sorted(a.profile for a in AGENTS))
CLAUDE, DESKTOP, AGY, ANTIGRAVITY = AGENTS


def verify():
    """--verify as this unprivileged user: its status, and its answer per profile."""
    result = sh(f'{APPLY} --verify', check=False)
    answers = {re.match('[a-z-]+', line[8:]).group(): line[2:6].strip() for line in result.stdout.splitlines()[1:]}
    assert tuple(answers) == PROFILES, result.stdout + result.stderr
    return result.returncode, answers


def section(profile, output):
    """The lines the check printed about one profile."""
    return re.search(rf'^{profile}:\n((?: .*\n)*)', output, re.M).group(1).splitlines()


@pytest.fixture
def restored():
    """The profile files and loaded profiles as they were, checked."""
    sh('sudo rm -rf /tmp/profiles && sudo cp -a /etc/apparmor.d /tmp/profiles')
    yield
    sh('sudo rm -f /etc/apparmor.d/disable/agy-guard')
    sh(f'sudo cp -a /tmp/profiles/. /etc/apparmor.d/ && sudo {APPLY} && {APPLY} --verify')


# Attestation

@pytest.mark.parametrize('profile', PROFILES)
def test_the_kernels_hash_is_that_of_the_compiled_files(profile):
    """The fact --verify rests on, found out without its code."""
    kernel = sh(f'cat /sys/kernel/security/apparmor/policy/profiles/{profile}.*/raw_sha256').stdout.strip()
    disk = sh(f'apparmor_parser -Q -S -K /etc/apparmor.d/{profile} | tail -c +9 | zstd -dc | sha256sum').stdout
    assert re.fullmatch('[0-9a-f]{64}', kernel) and disk.split()[0] == kernel


def test_verify_confirms_what_the_package_loaded():
    assert verify() == (0, dict.fromkeys(PROFILES, 'ok'))


# agy-guard with one more rule, and the same installed the way a package does: with the time
# it was built, which can be before the parser cached the policy it replaces.
MORE = r"sed 's|^}|  /etc/shadow r,\n}|' /tmp/profiles/agy-guard > /tmp/agy-guard"
OLDER = f'{MORE} && touch -d 2020-01-01 /tmp/agy-guard && sudo cp -p /tmp/agy-guard /etc/apparmor.d/agy-guard'
# What aa-complain and aa-disable do.
COMPLAIN = "sudo sed -i '/^profile/s/flags=(/flags=(complain,/' /etc/apparmor.d/agy-guard"
DISABLE = ('sudo mkdir -p /etc/apparmor.d/disable && sudo ln -s ../agy-guard /etc/apparmor.d/disable/ && '
           'sudo apparmor_parser -R /etc/apparmor.d/agy-guard')


@pytest.mark.parametrize('change', [
    f'{MORE} && sudo apparmor_parser -r -K /tmp/agy-guard',                       # loaded from elsewhere
    f'{MORE} && sudo cp /tmp/agy-guard /etc/apparmor.d/agy-guard',                # edited, not loaded
    'sudo apparmor_parser -r -K -C /etc/apparmor.d/agy-guard',                    # complain mode, not on disk
    f'{COMPLAIN} && sudo apparmor_parser -r -K /etc/apparmor.d/agy-guard',        # so the hash agrees
    'sudo apparmor_parser -R /etc/apparmor.d/agy-guard',                          # not loaded
    DISABLE,
    # The parser takes its cache, so a plain reload "succeeds" and the old policy stays.
    f'{OLDER} && sudo apparmor_parser -r -W /etc/apparmor.d/agy-guard',
], ids=['loaded-from-elsewhere', 'edited', 'complain', 'complain-on-disk', 'unloaded', 'disabled', 'stale-cache'])
def test_verify_notices(restored, change):
    sh(change)
    assert verify() == (1, {**dict.fromkeys(PROFILES, 'ok'), 'agy-guard': 'FAIL'})


def test_apply_does_not_take_a_stale_cache(restored):
    sh(OLDER)
    assert verify()[0] == 1
    sh(f'sudo {APPLY}')
    assert verify()[0] == 0


def test_apply_does_not_claim_a_disabled_profile(restored):
    """The parser skips it and reports success."""
    sh(DISABLE)
    result = sh(f'sudo {APPLY}')
    assert 'Applied to running agents: antigravity, claude-code, claude-desktop\n' in result.stdout
    assert 'agy-guard is disabled' in result.stderr
    assert verify() == (1, {**dict.fromkeys(PROFILES, 'ok'), 'agy-guard': 'FAIL'})


def test_verify_notices_a_policy_that_was_not_applied():
    original = POLICY.read_text()
    try:
        sh(f'sudo sed -i s/rwx/rx/ {POLICY}')
        result = sh(f'{APPLY} --verify', check=False)
        assert result.returncode == 1 and 'not what the policy, owner and receipts compile to' in result.stdout
    finally:
        (HOME / 'policy.orig').write_text(original)
        sh(f'sudo cp ~/policy.orig {POLICY} && rm ~/policy.orig')
    assert verify()[0] == 0


def test_verify_says_when_it_cannot_tell(restored):
    """A kernel set not to keep what it loaded has no hash of it."""
    export = '/sys/module/apparmor/parameters/export_binary'
    try:
        sh(f'echo 0 | sudo tee {export} && sudo apparmor_parser -R /etc/apparmor.d/agy-guard && '
           'sudo apparmor_parser -r -K /etc/apparmor.d/agy-guard')
        assert verify() == (2, {**dict.fromkeys(PROFILES, 'ok'), 'agy-guard': 'FAIL'})
        assert 'agy-guard: cannot tell whether' in sh(f'{APPLY} --verify', check=False).stdout
    finally:
        sh(f'echo 1 | sudo tee {export}')


def test_verify_says_nothing_good_from_inside_a_guard():
    """There, the profiles can't even be read."""
    result = CLAUDE.run(f'{APPLY} --verify')
    assert result.returncode == 1 and result.stdout.count('  FAIL  ') == 1 + len(PROFILES)
    assert '  ok  ' not in result.stdout


def test_a_policy_the_kernel_refuses_changes_nothing(restored, policy):
    """The parser accepts the new policy, then fails after the first two profiles are
    loaded: disk and kernel both go back."""
    files = f'sudo cat /etc/apparmor.d/harness-guard/* /etc/apparmor.d/tunables/harness-guard {POLICY}'
    before = sh(files).stdout
    real = '/usr/sbin/apparmor_parser'
    sh(f'sudo mv {real} {real}.real')
    try:
        (HOME / 'parser').write_text(f'''#!/bin/sh
case $1 in -r) [ ! -e /tmp/refuse ] || {{ rm /tmp/refuse; shift 3; {real}.real -r -K "$1" "$2"; exit 1; }};; esac
exec {real}.real "$@"
''')
        sh(f'sudo install -m 755 ~/parser {real} && rm ~/parser && sudo touch /tmp/refuse')
        result = policy(POLICY.read_text().replace('"rwx"', '"rx"'))
        assert result.returncode != 0 and 'the previous policy is put back' in result.stderr
        assert not sh('ls /tmp/refuse', check=False).stdout
    finally:
        sh(f'sudo mv {real}.real {real}')
    assert sh(files).stdout == before
    assert verify()[0] == 0


# The check

SECRET_SERVICE = '''
from gi.repository import Gio, GLib
node = Gio.DBusNodeInfo.new_for_xml("""<node><interface name="org.freedesktop.Secret.Service">
  <property name="Collections" type="ao" access="read"/></interface></node>""")
def acquired(bus, name):
    bus.register_object('/org/freedesktop/secrets', node.interfaces[0], None,
                        lambda *_: GLib.Variant('ao', []), None)
Gio.bus_own_name(Gio.BusType.SESSION, 'org.freedesktop.secrets', 0, acquired,
                 lambda *_: print('ready', flush=True), None)
GLib.MainLoop().run()
'''


@pytest.fixture
def secrets():
    """Decoys for everything the check tries to reach, removed afterwards."""
    folders = [HOME / p for p in ('.ssh', '.gnupg', '.config/gh', '.config/kwalletd', '.local/share/kwalletd',
                                  '.mozilla', '.config/autostart', '.gemini/antigravity-cli', '.gemini/antigravity')]
    files = [HOME / p for p in ('.bash_history', '.gitconfig', '.npmrc')]
    made = [p for p in folders + files if not p.exists()]
    for path in folders:
        path.mkdir(parents=True, exist_ok=True)
    for path in files:
        path.touch()
    service = subprocess.Popen(['/usr/bin/python3', '-c', SECRET_SERVICE], env=ENV, stdout=subprocess.PIPE, text=True)
    try:
        assert service.stdout.readline() == 'ready\n'
        yield
    finally:
        service.kill()
        service.wait()
        for path in made:
            shutil.rmtree(path) if path.is_dir() else path.unlink()


def test_the_check_does_not_vouch_for_what_is_not_there():
    ssh, away = HOME / '.ssh', HOME / '.ssh-away'
    if ssh.exists():
        ssh.rename(away)
    try:
        absent = section('agy-guard', sh(CHECK, check=False).stdout)
        assert f'  info  reading {ssh}: not present here, nothing to check' in absent
        assert '  info  the Secret Service: not present here, nothing to check' in absent
        ssh.mkdir()
        assert f'  ok    listing {ssh} denied' in section('agy-guard', sh(CHECK, check=False).stdout)
    finally:
        if ssh.exists():
            ssh.rmdir()
        if away.exists():
            away.rename(ssh)


@pytest.mark.threat('R8')
@pytest.mark.threat('R9')
@pytest.mark.threat('X3')
@pytest.mark.parametrize('agent', AGENTS, ids=lambda agent: agent.id)
def test_every_probe_of_the_check_is_refused(agent, secrets):
    """An `info` line would be a probe that also fails outside the guard, which shows nothing."""
    found = section(agent.profile, sh(CHECK, check=False).stdout)
    assert found and not [line for line in found if not line.startswith('  ok    ')], found
    for what in (f'listing {HOME}/.config/kwalletd', f'listing {HOME}/.local/share/kwalletd', 'the Secret Service',
                 'connecting to /run/docker.sock'):
        assert f'  ok    {what} denied' in found


def test_the_check_notices_a_guard_that_lets_everything_through(secrets, restored):
    """The same name and mode, but it allows everything: each refusal the check reported
    before must now be reported as allowed. With every decoy there, that is every probe."""
    before = section('agy-guard', sh(CHECK, check=False).stdout)
    denied = [line[8:].removesuffix(' denied') for line in before if line.endswith(' denied')]
    assert not [line for line in before if line.startswith('  info ')], before
    assert len(denied) >= 17 and 'the Secret Service' in denied, before
    (HOME / 'open').write_text('''abi <abi/5.0>,
profile agy-guard flags=(attach_disconnected) {
  /{,**} rwlkmix,
  capability, network, unix, dbus, signal, ptrace, userns, mount, umount,
}
''')
    sh('sudo apparmor_parser -r -K ~/open && rm ~/open')
    result = sh(CHECK, check=False)
    now = section('agy-guard', result.stdout)
    assert result.returncode == 1 and '  ok    enforcing' in now
    assert not [line for line in now if line.endswith(' denied')]
    # no_new_privs still makes sudo useless, which is not the refusal the check asks for.
    assert '  FAIL  starting sudo: failed, but was not refused' in '\n'.join(now)
    assert {f'  FAIL  {what} is allowed' for what in denied if what != 'starting sudo'} <= set(now)
    assert '  FAIL  agy-guard: the kernel enforces something else' in result.stdout


# Guarding

def released(agent):
    """AGENT released for one test, then guarded again."""
    @pytest.fixture
    def fixture():
        sh(f'sudo {SETUP} release {agent.id}')
        yield
        sh(f'sudo {SETUP} guard {agent.id}')
    return fixture


agy_released, desktop_released, claude_released = released(AGY), released(DESKTOP), released(CLAUDE)
LABEL = '/bin/sh -c "cat /proc/self/attr/current"'


def test_a_guard_that_fails_halfway_leaves_the_machine_as_it_was(agy_released):
    """With the real tools: the vendor's binary is moved away already when the next step
    fails, on a folder that cannot be changed. This is the defect that let agy run
    unconfined while status said it was guarded."""
    folder = '~/.local/state/claude/guard-bin'
    look = ('stat -c "%F %a %U %s %Y" ~/.local/bin/agy; sha256sum ~/.local/bin/agy; '
            'for f in ~/.local/bin/agy ~/.local/state ~/.local/state/claude/guard-bin; do '
            'stat -c "%n %a %U" $f; lsattr -d $f; done; '
            'ls -A ~/.local/state ~/.local/bin; systemctl --global is-enabled harness-guard-handoff.socket; true')
    sh(f'mkdir -p {folder} && sudo chattr +i {folder}')
    try:
        before = sh(look).stdout
        result = sh(f'sudo {SETUP} guard agy', check=False)
        assert result.returncode == 1 and 'agy: not guarded; everything is as it was' in result.stdout, result
        assert sh(look).stdout == before
        assert sh(f'{AGY.entry} {LABEL}').stdout == 'unconfined\n'  # so status must not say guarded
        assert '  info  agy: installed, released by you' in sh(f'{SETUP} status', check=False).stdout
    finally:
        sh(f'sudo chattr -i {folder} && rmdir {folder} 2>/dev/null; true')
    sh(f'sudo {SETUP} guard agy')
    assert sh(f'{AGY.entry} {LABEL}').stdout == f'{AGY.profile} (enforce)\n'


def test_killed_while_guarding_is_reported(agy_released):
    """Really killed, at the first privileged system call; status says so and how to go on."""
    sh('sudo systemd-run -q --wait -p SystemCallFilter=~@privileged -p SystemCallErrorNumber=kill '
       f'{SETUP} guard agy', check=False)
    status = sh(f'{SETUP} status', check=False)
    assert status.returncode == 1 and '  FAIL  agy: guarding or releasing it stopped halfway' in status.stdout
    sh(f'sudo {SETUP} guard agy')
    assert '  ok    agy: guarded since' in sh(f'{SETUP} status').stdout
    assert sh(f'{AGY.entry} {LABEL}').stdout == f'{AGY.profile} (enforce)\n'


def test_without_the_vsock_module_claude_desktop_is_guarded_all_the_same(desktop_released):
    """The module only serves Cowork's VM. modprobe really fails here, by a rule of its own."""
    rule = '/etc/modprobe.d/harness-guard-test.conf'
    loaded, warning = 'test -d /sys/module/vhost_vsock', "  warn  claude-desktop: Cowork's VM will not start: "
    before = sh('ls -A /etc/modules-load.d /etc/udev/rules.d; getfacl -cp /dev/vhost-vsock').stdout
    assert sh(loaded, check=False).returncode != 0  # released, so unloaded again
    try:
        sh(f'echo install vhost_vsock /bin/false | sudo tee {rule}')
        guarded = sh(f'sudo {SETUP} guard claude-desktop')
        line, = (line for line in guarded.stdout.splitlines() if line.startswith(warning))
        assert 'modprobe' in line and line.endswith('(to try again: sudo harness-guard-setup guard claude-desktop)')
        assert sh(loaded, check=False).returncode != 0
        assert sh(f'{DESKTOP.entry} {LABEL}').stdout == f'{DESKTOP.profile} (enforce)\n'
        status = sh(f'{SETUP} status').stdout
        assert '  ok    claude-desktop: guarded since' in status and warning in status
        assert warning in sh(CHECK, check=False).stdout
        sh(f'sudo {SETUP} release claude-desktop')
        assert sh('ls -A /etc/modules-load.d /etc/udev/rules.d; getfacl -cp /dev/vhost-vsock').stdout == before
        sh(f'sudo {SETUP} guard claude-desktop')
    finally:
        sh(f'sudo rm -f {rule}')
    assert warning not in sh(f'sudo {SETUP} guard claude-desktop').stdout + sh(f'{SETUP} status').stdout
    sh(loaded)


def test_without_the_hand_off_agy_is_guarded_and_claude_cannot_start_it(agy_released):
    """Why the socket is an extra: without it, agy does not start in Claude's guard at all."""
    wants, warning = '/etc/systemd/user/sockets.target.wants', '  warn  agy: Claude cannot start agy: '
    sh(f'sudo mkdir -p {wants} && sudo chattr +i {wants}')
    try:
        assert warning in sh(f'sudo {SETUP} guard agy').stdout
        assert sh(f'{AGY.entry} {LABEL}').stdout == f'{AGY.profile} (enforce)\n'
        attempt = CLAUDE.run(f'{AGY.entry} {LABEL} </dev/null | cat')
        assert not attempt.stdout and 'cannot hand agy off' in attempt.stderr, attempt
        status, check = sh(f'{SETUP} status').stdout, sh(CHECK, check=False).stdout
        assert '  ok    agy: guarded since' in status and warning in status
        assert 'FAIL  agy hand-off' not in check
        assert warning in check and '  info  the agy hand-off is not set up here' in check
    finally:
        sh(f'sudo chattr -i {wants}')
    assert warning not in sh(f'sudo {SETUP} guard agy').stdout + sh(f'{SETUP} status').stdout
    assert CLAUDE.run(f'{AGY.entry} {LABEL} </dev/null | cat').stdout == f'{AGY.profile} (enforce)\n'
    assert '  ok    the agy hand-off is running and refuses unguarded callers' in sh(CHECK, check=False).stdout


# Guarding only some of the agents that share settings (docs/decisions/0004-partial-guarding.md)

@pytest.mark.threat('A14')
def test_the_gap_between_a_guarded_and_a_released_agent(desktop_released):
    """The premises of the warning: the guarded one writes the settings that the released one
    reads, and the released one runs in no guard."""
    try:
        written = CLAUDE.run('mkdir -p ~/.claude && echo "{}" > ~/.claude/hg-test.json')
        assert written.returncode == 0, written.stderr
        assert sh(f'{DESKTOP.entry} /bin/sh -c "cat ~/.claude/hg-test.json /proc/self/attr/current"').stdout \
            == '{}\nunconfined\n'
    finally:
        sh('rm -f ~/.claude/hg-test.json')
    status = sh(f'{SETUP} status')  # exit status 0: releasing an agent is the owner's choice
    assert '  warn  claude-desktop is not guarded but shares ~/.claude with claude-code: ' in status.stdout
    assert '  warn  claude-desktop is not guarded' in sh(CHECK, check=False).stdout


def test_a_released_claude_code_stays_confined_next_to_a_guarded_desktop(claude_released):
    """So there is no gap in this direction, and no warning."""
    assert sh(f'{CLAUDE.entry} {LABEL}').stdout == f'{CLAUDE.profile} (enforce)\n'
    status = sh(f'{SETUP} status').stdout
    assert '  info  claude-code: installed, released by you' in status
    assert 'claude-code is not guarded but' not in status
