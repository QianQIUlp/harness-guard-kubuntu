"""What harness-guard says about itself, on a real kernel: every way in which protection can
be missing has to show, and nothing may be called refused that was never tried."""
import re
import shutil
import subprocess

import pytest
from conftest import AGENTS, ENV, HOME, sh

APPLY, SETUP = '/usr/sbin/harness-guard-apply', '/usr/sbin/harness-guard-setup'
CHECK = '/usr/libexec/harness-guard/check'
AGY = AGENTS[2]


def section(profile, output):
    """The lines the check printed about one profile."""
    return re.search(rf'^{profile}:\n((?: .*\n)*)', output, re.M).group(1).splitlines()


@pytest.fixture
def restored():
    """The profile files and loaded profiles as they were, checked."""
    sh('sudo rm -rf /tmp/profiles && sudo cp -a /etc/apparmor.d /tmp/profiles')
    yield
    sh(f'sudo cp -a /tmp/profiles/. /etc/apparmor.d/ && sudo {APPLY}')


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
    files = [HOME / p for p in ('.bash_history', '.gitconfig')]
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
        ssh.rmdir()
        if away.exists():
            away.rename(ssh)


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
    assert {f'  FAIL  {what} is allowed' for what in denied} <= set(now)


# Guarding

def released(agent):
    """AGENT released for one test, then guarded again."""
    @pytest.fixture
    def fixture():
        sh(f'sudo {SETUP} release {agent.id}')
        yield
        sh(f'sudo {SETUP} guard {agent.id}')
    return fixture


agy_released = released(AGY)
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
