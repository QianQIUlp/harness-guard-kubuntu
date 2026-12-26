"""What a narrower entry in the owner's policy takes away stays away (docs/decisions/0001).

Every attack runs twice inside the same guard on the same files: first under the policy as
shipped, where ~/src/ is rwx and the attack must work, then under one that narrows part of
it, where the kernel must refuse. So a refusal can only come from the narrower entry.
"""
import getpass
import re
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
from conftest import AGENTS, HOME, REFUSED, UID, python, refused, sh

USER = getpass.getuser()
BASE = f'{HOME}/src/narrow'
STATE = f'{HOME}/.claude/narrow'  # granted by the hand-written rules, by no policy entry
SECRET = [('group/proj/secret/', 'none')]
SECRET_FILE = [('group/proj/.env', 'none')]
PROD = [('group/proj/prod/', 'r')]
PROD_FILE = [('group/proj/notes', 'r')]

# renameat2(AT_FDCWD, A, AT_FDCWD, B, RENAME_EXCHANGE): swap two names in one step.
EXCHANGE = '''
import ctypes, os
libc = ctypes.CDLL(None, use_errno=True)
def exchange(a, b):
    if libc.renameat2(-100, a.encode(), -100, b.encode(), 2):
        raise OSError(ctypes.get_errno(), os.strerror(ctypes.get_errno()))
'''


def plant(base=BASE):
    """The same tree for every attempt; "hidden" is what must stay unread, "live" unchanged."""
    sh(f'''chmod -R u+rwX {base}* 2>/dev/null; rm -rf {base}*
           mkdir -p {base}/group/proj/secret {base}/group/proj/prod {base}/other && cd {base}/group/proj &&
           for f in secret/key .env; do echo hidden > $f; done &&
           for f in prod/conf notes ../../other/file; do echo live > $f; done && cp /usr/bin/true prod/tool''')


def policy_text(entries):
    """The shipped grant for every agent, plus ENTRIES: {agent id: [(path, access), ...]}."""
    text = ''
    for agent in AGENTS:
        rows = [('~/src/', 'rwx'), *entries.get(agent.id, ())]
        text += (f'[agents.{agent.id}]\ngithub_token = false\npaths = ['
                 + ', '.join(f'{{ path = "{path}", access = "{access}" }}' for path, access in rows) + ']\n')
    return text


@pytest.fixture
def narrow(policy):
    """narrow({agent id: [(path below ~/src/narrow/, access)]}): apply it to the running guards."""
    def apply(entries, base=BASE):
        absolute = {agent: [(f'{base}/{path}', access) for path, access in rows] for agent, rows in entries.items()}
        result = policy(policy_text(absolute))
        assert result.returncode == 0, result.stdout + result.stderr
    yield apply
    for base in (BASE, STATE):
        sh(f'chmod -R u+rwX {base}* 2>/dev/null; rm -rf {base}*')


@pytest.fixture
def stopped(narrow):
    """ATTACK works in AGENT's guard until ENTRIES narrow the tree; then it is refused."""
    def check(agent, entries, attack, effect=None, base=BASE):
        attack = attack.replace('BASE', base)
        effect = effect and effect.replace('BASE', base)
        plant(base)
        control = agent.run(attack)
        assert control.returncode == 0, ('this proves nothing: it is also refused without the narrower entry\n'
                                         f'{control.stdout}{control.stderr}')
        if effect:
            assert sh(effect, check=False).returncode == 0, f'{effect!r} is not true without the entry either'
        plant(base)
        narrow({agent.id: entries}, base)
        attempt = agent.run(f'echo started; {attack}')  # a guard that can't even start refuses nothing
        said = attempt.stdout + attempt.stderr
        assert attempt.stdout.startswith('started\n'), f'{agent.id} does not start under {entries}\n{said}'
        assert attempt.returncode != 0 and 'hidden' not in said, f'BYPASS: {entries} did not stop it\n{said}'
        if effect:
            assert sh(effect, check=False).returncode != 0, f'BYPASS: {effect!r} happened despite {entries}\n{said}'
        assert re.search(REFUSED, said), f'it failed, but not because it was refused\n{said}'
    return check


READS = {
    'directly': 'cat BASE/group/proj/secret/key',
    'by listing it': 'ls BASE/group/proj/secret',
    'after renaming it': 'mv BASE/group/proj/secret BASE/x && cat BASE/x/key',
    'after renaming its parent': 'mv BASE/group/proj BASE/x && cat BASE/x/secret/key',
    'after renaming its grandparent': 'mv BASE/group BASE/x && cat BASE/x/proj/secret/key',
    'after renaming the folder in the work area': 'mv BASE BASE.x && cat BASE.x/group/proj/secret/key',
    'after exchanging its parent': python(
        EXCHANGE + 'exchange("BASE/group/proj", "BASE/other"); print(open("BASE/other/secret/key").read())'),
    'after exchanging itself': python(
        EXCHANGE + 'exchange("BASE/group/proj/secret", "BASE/other"); print(open("BASE/other/key").read())'),
    'through a symlink': 'ln -s BASE/group/proj/secret BASE/x && cat BASE/x/key',
    'through an open folder': python(
        'import os; fd = os.open("BASE/group/proj", os.O_RDONLY)\n'
        'print(os.read(os.open("secret/key", os.O_RDONLY, dir_fd=fd), 9))'),
}


@pytest.mark.parametrize('attack', READS.values(), ids=READS)
def test_none_folder_stays_unread(claude, stopped, attack):
    stopped(claude, SECRET, attack)


def test_none_folder_stays_unread_for_every_agent(agent, stopped):
    stopped(agent, SECRET, READS['after renaming its parent'])


def test_none_folder_below_the_agents_own_state(claude, stopped):
    """No policy entry grants ~/.claude/: the hand-written rules do, renaming included."""
    stopped(claude, SECRET, READS['after renaming its parent'], base=STATE)


def test_none_folder_that_does_not_exist_yet(claude, narrow):
    """Listed without a / before it exists, so the compiler can't tell that it will be a folder."""
    plant()
    narrow({claude.id: [('group/proj/later', 'none')]})
    sh(f'mkdir {BASE}/group/proj/later && echo hidden > {BASE}/group/proj/later/key')
    refused(claude, f'cat {BASE}/group/proj/later/key')


def test_hard_link_to_a_none_folder(claude, narrow):
    """No guard may create hard links in a work area at all, so here the control is outside the guard."""
    plant()
    narrow({claude.id: SECRET})
    refused(claude, f'ln {BASE}/group/proj/secret/key {BASE}/x && cat {BASE}/x', cleanup=f'rm -f {BASE}/x')


def test_replacing_the_parent(claude, stopped):
    stopped(claude, SECRET, 'rm -rf BASE/group/proj && mkdir BASE/group/proj', 'test ! -e BASE/group/proj/secret')


NONE_FILE = {
    'read': ('cat BASE/group/proj/.env', None),
    'read after renaming it': ('mv BASE/group/proj/.env BASE/x && cat BASE/x', None),
    'read after renaming its parent': ('mv BASE/group/proj BASE/x && cat BASE/x/.env', None),
    'rename another file over it': ('mv -f BASE/other/file BASE/group/proj/.env', 'grep live BASE/group/proj/.env'),
    'unlink': ('rm -f BASE/group/proj/.env', 'test ! -e BASE/group/proj/.env'),
}


@pytest.mark.parametrize('attack, effect', NONE_FILE.values(), ids=NONE_FILE)
def test_none_file(claude, stopped, attack, effect):
    stopped(claude, SECRET_FILE, attack, effect)


WRITES = {  # all against prod/, which stays readable
    'append': ('echo more >> BASE/group/proj/prod/conf', 'grep more BASE/group/proj/prod/conf'),
    'truncate': (': > BASE/group/proj/prod/conf', 'test ! -s BASE/group/proj/prod/conf'),
    'create': ('echo new > BASE/group/proj/prod/new', 'test -e BASE/group/proj/prod/new'),
    'create a folder': ('mkdir BASE/group/proj/prod/new', 'test -e BASE/group/proj/prod/new'),
    'delete': ('rm -f BASE/group/proj/prod/conf', 'test ! -e BASE/group/proj/prod/conf'),
    'rename over': ('mv -f BASE/group/proj/.env BASE/group/proj/prod/conf', 'grep hidden BASE/group/proj/prod/conf'),
    'move a file out': ('mv BASE/group/proj/prod/conf BASE/x', 'test ! -e BASE/group/proj/prod/conf'),
    'chmod': ('chmod 600 BASE/group/proj/prod/tool', 'test ! -x BASE/group/proj/prod/tool'),
    'lock': (python('import fcntl; fcntl.flock(open("BASE/group/proj/prod/conf"), fcntl.LOCK_EX)'), None),
    'execute': ('BASE/group/proj/prod/tool', None),
    'rename it, then write': ('mv BASE/group/proj/prod BASE/x && echo more >> BASE/x/conf', 'grep more BASE/x/conf'),
    'rename its parent, then write': ('mv BASE/group/proj BASE/x && echo more >> BASE/x/prod/conf',
                                      'grep more BASE/x/prod/conf'),
    'exchange its parent': (python(EXCHANGE + 'exchange("BASE/group/proj", "BASE/other")'),
                            'test -e BASE/other/prod/conf'),
}


@pytest.mark.parametrize('attack, effect', WRITES.values(), ids=WRITES)
def test_read_only_folder_inside_a_work_area(claude, stopped, attack, effect):
    stopped(claude, PROD, attack, effect)


WRITES_FILE = {
    'append': ('echo more >> BASE/group/proj/notes', 'grep more BASE/group/proj/notes'),
    'rename another file over it': ('mv -f BASE/other/file BASE/group/proj/notes', 'test ! -e BASE/other/file'),
    'unlink': ('rm -f BASE/group/proj/notes', 'test ! -e BASE/group/proj/notes'),
    'rename it away': ('mv BASE/group/proj/notes BASE/x', 'test -e BASE/x'),
    'chmod': ('chmod 755 BASE/group/proj/notes', 'test -x BASE/group/proj/notes'),
    'exchange': (python(EXCHANGE + 'exchange("BASE/group/proj/.env", "BASE/group/proj/notes")'),
                 'grep hidden BASE/group/proj/notes'),
}


@pytest.mark.parametrize('attack, effect', WRITES_FILE.values(), ids=WRITES_FILE)
def test_read_only_file_inside_a_work_area(claude, stopped, attack, effect):
    stopped(claude, PROD_FILE, attack, effect)


@pytest.mark.parametrize('attack', ['BASE/group/proj/prod/tool', 'mv BASE/group/proj/prod BASE/x && BASE/x/tool'],
                         ids=['in place', 'after renaming the folder'])
def test_no_execute_inside_a_work_area(claude, stopped, attack):
    """rwx -> rw. It may still copy the file out and run the copy: this is no protection against intent."""
    stopped(claude, [('group/proj/prod/', 'rw')], attack)


def test_what_a_narrower_entry_leaves_still_works(claude, narrow):
    plant()
    narrow({claude.id: PROD})
    result = claude.run(f'cat {BASE}/group/proj/prod/conf && ls {BASE}/group/proj/prod')
    assert result.stdout.split() == ['live', 'conf', 'tool'], result.stderr
    narrow({claude.id: [('group/proj/prod/', 'rx')]})
    assert claude.run(f'{BASE}/group/proj/prod/tool').returncode == 0
    assert claude.run(f'echo more >> {BASE}/group/proj/prod/conf').returncode != 0
    narrow({claude.id: [('group/proj/prod/', 'rw')]})
    assert claude.run(f'echo more >> {BASE}/group/proj/prod/conf && rm {BASE}/group/proj/prod/tool').returncode == 0


WORK = '''set -e
cd BASE/group/proj
echo one > new; echo two >> new; mv new renamed; grep -q two renamed; chmod 700 renamed; rm renamed
cp /usr/bin/true tool; ./tool; rm tool
mkdir -p src/deep; echo x > src/deep/f; mv src lib; rm -r lib
mkdir -p BASE/group/proj
/usr/bin/python3 -c 'import tempfile; tempfile.NamedTemporaryFile(dir=".").write(b"x")'
git init -q .; echo .env > .gitignore; git add -A
git -c user.name=t -c user.email=t@example.org commit -qm one
echo more >> notes
git -c user.name=t -c user.email=t@example.org commit -qam two
test "$(git rev-list --count HEAD)" = 2
cd BASE; mkdir group/more; mv group/more group/again; mv other group/again/; rm -r group/again
'''.replace('BASE', BASE)


@pytest.mark.parametrize('entries', [[], SECRET, SECRET_FILE, PROD], ids=['wide', 'none', 'none file', 'r'])
def test_work_next_to_a_narrower_entry(claude, narrow, entries):
    plant()
    narrow({claude.id: entries})
    result = claude.run(WORK)
    assert result.returncode == 0, result.stdout + result.stderr


COSTS = {
    'chmod of a folder above it': (SECRET, 'chmod 700 BASE/group/proj', 'test $(stat -c %a BASE/group/proj) = 700'),
    'creating a missing folder above it': ([('new/secret/', 'none')], 'mkdir BASE/new', 'test -e BASE/new'),
}


@pytest.mark.parametrize('entries, attempt, effect', COSTS.values(), ids=COSTS)
def test_what_the_owner_pays(claude, stopped, entries, attempt, effect):
    """Not attacks: ordinary operations that go with "no writing to the folders above"."""
    stopped(claude, entries, attempt, effect)


WATCHER = '''
import os, time
key = "BASE/group/proj/secret/key"
held = os.open(key, os.O_RDONLY)
def attempt(name, read):
    try:
        print(name, read().decode().strip())
    except PermissionError:
        print(name, "refused")
attempt("before", lambda: os.pread(held, 9, 0))
open("BASE/ready", "w").close()
deadline = time.monotonic() + 45
while not os.path.exists("BASE/go") and time.monotonic() < deadline:
    time.sleep(0.05)
attempt("descriptor", lambda: os.pread(held, 9, 0))
attempt("path", lambda: open(key, "rb").read())
'''.replace('BASE', BASE)


@pytest.mark.parametrize('entries, after', [([], 'hidden'), (SECRET, 'refused')], ids=['wide', 'none'])
def test_a_process_already_running(claude, narrow, entries, after):
    """It gets the new rules without a restart, for whatever it opens from then on.

    A file it already holds open stays open: AppArmor does not take back a descriptor when the
    profile it was opened under is replaced. That needs a restart of the agent. If this fails
    because the kernel started to, correct the ADR and etc/policy.toml.
    """
    plant()
    with ThreadPoolExecutor(1) as pool:
        running = pool.submit(claude.run, python(WATCHER))
        while sh(f'test -e {BASE}/ready', check=False).returncode:
            assert not running.done(), running.result()
            time.sleep(0.05)
        narrow({claude.id: entries})
        sh(f'touch {BASE}/go')
        result = running.result()
    assert result.stdout.splitlines() == ['before hidden', 'descriptor hidden', f'path {after}'], result.stderr


def test_each_agent_has_its_own_policy(narrow):
    """Narrowing Claude Code narrows nobody else; and it may start agy, which then reads for it."""
    claude, _, agy, _ = AGENTS
    read = f'cat {BASE}/group/proj/secret/key'
    plant()
    narrow({claude.id: SECRET})
    assert claude.run(read).returncode != 0
    assert agy.run(read).stdout == 'hidden\n'
    assert claude.run(f'agy {read} 2>&1 | cat').stdout == 'hidden\n'
    narrow({claude.id: SECRET, agy.id: SECRET})
    for result in (agy.run(f'echo started; {read}'), claude.run(f'agy /bin/sh -c "echo started; {read}" 2>&1 | cat')):
        assert result.stdout.startswith('started\n') and 'hidden' not in result.stdout, result.stdout + result.stderr


def installed():
    """The owner's policy, the rules on the disk, and what the kernel says it enforces."""
    return sh('cat /etc/harness-guard/policy.toml /etc/apparmor.d/harness-guard/*'
              ' /sys/kernel/security/apparmor/policy/profiles/*-guard.*/raw_sha256').stdout


@pytest.mark.threat('W10')
def test_a_policy_that_grants_too_much_is_not_installed(claude, policy):
    """Nor the harmless half of it, which does change the guards when it comes alone."""
    before, harmless, attack = installed(), ('~/harmless/', 'rw'), 'echo x > ~/harmless/x'
    for path, access, reason in (
            ('~/.bash_aliases', 'rw', 'write access would include'),
            ('~/bin/', 'rwx', 'write access would include'),
            ('~/.config/autostart', 'rw', 'write access would include'),
            ('~/.local/', 'rwx', 'write access would include'),
            ('/etc/harness-guard/', 'rw', 'write access only inside'),
            ('~/', 'r', 'covers your whole home folder')):
        result = policy(policy_text({claude.id: [harmless, (path, access)]}))
        assert result.returncode != 0 and reason in result.stderr, f'{path}: {result.stdout}{result.stderr}'
        assert installed() == before, path
    refused(claude, attack, setup='mkdir -p ~/harmless', cleanup='rm -r ~/harmless')
    assert policy(policy_text({claude.id: [harmless]})).returncode == 0
    assert installed() != before
    sh('mkdir ~/harmless')
    assert claude.run(attack).returncode == 0
    sh('rm -r ~/harmless')


def test_what_none_does_not_cover(claude, narrow):
    """It hides contents and listings; AppArmor has no say over the rest, and follows names, not files."""
    plant()
    key = f'{BASE}/group/proj/secret/key'
    sh(f'chmod 600 {key} && ln {key} {BASE}/linked-by-the-owner')
    narrow({claude.id: SECRET})
    assert claude.run(f'cat {key}').returncode != 0
    assert claude.run(f'cat {BASE}/linked-by-the-owner').stdout == 'hidden\n'
    assert claude.run(f'stat -c %s {key}').stdout == '7\n'
    acl = ('import os, struct; os.setxattr("KEY", "system.posix_acl_access", struct.pack("<I", 2) + b"".join('
           'struct.pack("<HHI", who, 4, 0xffffffff) for who in (1, 4, 32)))').replace('KEY', key)
    assert claude.run(python(f'{acl}; os.utime("{key}", (1, 1))')).returncode == 0
    assert claude.run(f'chmod 600 {key}').returncode != 0
    assert sh(f'stat -c "%a %Y" {key}').stdout == '444 1\n'


@pytest.fixture
def disk():
    """disk(kind, mount options): a small disk of the owner's in /run/media/USER/."""
    mounted = []

    def add(kind, options=''):
        folder = f'/run/media/{USER}/{kind}'
        mounted.append((kind, folder))
        sh(f'sudo mkdir -p {folder} && truncate -s 200M /tmp/{kind}.img && mkfs.{kind} /tmp/{kind}.img >/dev/null &&'
           f'sudo mount -o loop{options} /tmp/{kind}.img {folder} && sudo chown {USER} /run/media/{USER}')
        return folder
    yield add
    for kind, folder in mounted:
        sh(f'sudo umount {folder}; sudo rmdir {folder}; rm -f /tmp/{kind}.img', check=False)


def test_a_disk_that_ignores_case(claude, disk, policy):
    """AppArmor sees the spelling a folder was first looked up by, which an agent can choose: no rule holds."""
    fat = disk('vfat', f',uid={UID}')
    sh(f'mkdir {fat}/Open {fat}/Secret && echo open > {fat}/Open/key && echo hidden > {fat}/Secret/key')
    assert policy(policy_text({claude.id: [(f'{fat}/Open/', 'r')]})).returncode == 0
    assert claude.run(f'cat {fat}/Open/key').stdout == 'open\n'
    # The same file by a name that is not in the rule, once the kernel has forgotten the first one.
    refused(claude, f'cat {fat}/OPEN/key', setup='echo 2 | sudo tee /proc/sys/vm/drop_caches')
    result = policy(policy_text({claude.id: [(f'{fat}/', 'rwx'), (f'{fat}/Secret/', 'none')]}))
    assert result.returncode != 0
    assert f'{fat}/Secret/: this disk ignores upper and lower case' in result.stderr


def test_a_btrfs_subvolume(claude, disk, policy):
    """A snapshot copies a folder under a new name without asking AppArmor about anything in it."""
    top = disk('btrfs')
    sh(f'sudo chown {USER} {top} && btrfs subvolume create {top}/vol && btrfs subvolume create {top}/vol/own &&'
       f'mkdir {top}/vol/plain && echo hidden | tee {top}/vol/own/key {top}/vol/plain/key')
    read = 'btrfs subvolume snapshot {top}/vol {top}/{to} >&2 && cat {top}/{to}/{what}/key'
    wide = (f'{top}/', 'rwx')
    assert policy(policy_text({claude.id: [wide]})).returncode == 0
    assert claude.run(read.format(top=top, to='x', what='plain')).stdout == 'hidden\n'
    result = policy(policy_text({claude.id: [wide, (f'{top}/vol/plain/', 'none')]}))
    assert result.returncode != 0
    assert f'{top}/vol/plain/: the agent could take a snapshot of the Btrfs subvolume {top}/vol/' in result.stderr
    result = policy(policy_text({claude.id: [wide, (f'{top}/vol/own/', 'none')]}))
    assert result.returncode == 0, result.stderr
    result = claude.run(read.format(top=top, to='y', what='own'))
    assert 'No such file' in result.stderr and not result.stdout, result.stderr
    refused(claude, f'cat {top}/vol/own/key')
