"""bin/harness-guard-apply: what a policy may say, and what it compiles to.

Entries below another entry with a different access are test_policy_narrowing.py's subject;
here are single entries, refusals, and what holds for every policy.
"""
import hashlib
import io
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import REPO

PARSER = Path('/usr/sbin/apparmor_parser')
# Unguarded programs run these or read their config from them.
PROTECTED = [
    '.bashrc', '.bash_profile', '.bash_login', '.bash_logout', '.profile', '.bash_aliases',
    '.pam_environment', '.xprofile', '.xsessionrc', '.gitconfig', '.git-credentials',
    '.ssh/', '.gnupg/', '.mozilla/', '.local/bin/', '.local/share/applications/',
    '.local/share/kservices6/', '.local/share/dbus-1/', '.local/share/systemd/',
    '.config/autostart/', '.config/systemd/', '.config/environment.d/', '.config/git/',
    '.config/gh/', '.config/plasma-workspace/', '.config/kdedefaults/', '.config/fish/',
    '.config/google-chrome/', '.config/chromium/', '.config/BraveSoftware/',
    '.config/microsoft-edge/', '.nvm/', '.cargo/', '.rustup/', '.npmrc', '.config/pnpm/', '.agents/',
]


@pytest.fixture
def apply(machine):
    """harness-guard-apply as a module, with AppArmor's folder and the receipts below the fake root."""
    module = machine.load('harness-guard-apply')
    module.APPARMOR = machine.root / 'etc/apparmor.d'
    module.OUT = module.APPARMOR / 'harness-guard'
    module.TUNABLES = module.APPARMOR / 'tunables/harness-guard'
    module.RECEIPTS = machine.root / 'var/lib/harness-guard/receipts'
    module.TUNABLES.parent.mkdir(parents=True)
    module.RECEIPTS.mkdir(parents=True)
    return module


@pytest.fixture
def compiled(apply):
    """compiled(ENTRY...) is the rules that one agent gets for those (path, access) pairs."""
    def run(*entries):
        policy = {'agents': {'agy': {'paths': [{'path': p, 'access': a} for p, a in entries]}}}
        text = apply.compile_policy(policy, {'agy': {}})['agy']
        return [line.strip() for line in text.splitlines() if line and not line.startswith('#')]
    return run


@pytest.fixture
def refused(apply, compiled):
    """refused(PATH, ACCESS) is whether the compiler refuses that entry."""
    def run(path, access='r'):
        try:
            compiled((path, access))
        except apply.PolicyError:
            return True
        return False
    return run


# --- single entries ---

@pytest.mark.parametrize('access, folder, below', [
    ('r', 'r', 'r'), ('rx', 'r', 'rmix'), ('rw', 'r', 'rwk'), ('rwx', 'r', 'rwkmix'),
])
def test_folder(compiled, machine, access, folder, below):
    """The folder itself is only ever listed: with write access an agent could swap it for a link."""
    assert compiled(('~/src/', access)) == [f'owner "{machine.home}/src/" {folder},',
                                            f'owner "{machine.home}/src/**" {below},']


@pytest.mark.parametrize('access, perms', [('r', 'r'), ('rx', 'rmix'), ('rw', 'rwk'), ('rwx', 'rwkmix')])
def test_file(compiled, machine, access, perms):
    assert compiled(('~/notes.txt', access)) == [f'owner "{machine.home}/notes.txt" {perms},']


@pytest.mark.parametrize('path, targets', [('~/src/', ('src/', 'src/**')), ('~/notes.txt', ('notes.txt',))])
def test_none_denies_everything_and_logs_it(compiled, machine, path, targets):
    rules = compiled((path, 'none'))
    assert {f'audit deny "{machine.home}/{t}" rwklmx,' for t in targets} <= set(rules)
    assert all(re.fullmatch(r'audit deny "[^"]+" rwklmx,', rule) for rule in rules)


def test_existing_folder_needs_no_slash(compiled, machine):
    (machine.home / 'src').mkdir()
    assert compiled(('~/src', 'rwx')) == compiled(('~/src/', 'rwx'))


@pytest.mark.parametrize('path, owner', [
    ('~/src/', True), ('/media/tester/disk/', True), ('/run/media/tester/disk/', True),
    ('/opt/data/', False), ('/media/someone/disk/', False), ('/media/testers/disk/', False),
])
def test_owner_qualifier(compiled, path, owner):
    """Where the owner's files are, rules match only files the owner owns; elsewhere they could match none."""
    for rule in compiled((path, 'rx')):
        assert rule.startswith('owner "' if owner else '"/')


# --- access ---

@pytest.mark.parametrize('access', ['', 'w', 'x', 'wx', 'xr', 'R', 'rwxk', 'ux', 'r ', None, 7, True])
def test_refuses_other_access(refused, access):
    assert refused('~/src/', access)


@pytest.mark.parametrize('entry', ['~/src/', {}, {'path': '~/src/'}, {'access': 'r'},
                                   {'path': '~/src/', 'access': 'r', 'acess': 'none'}], ids=str)
def test_refuses_entries_with_other_keys(apply, entry):
    with pytest.raises(apply.PolicyError):
        apply.compile_policy({'agents': {'agy': {'paths': [entry]}}}, {'agy': {}})


# --- paths ---

@pytest.mark.parametrize('path', [
    '~/src/*', '~/src/**', '~/src/?', '~/src/[ab]', '~/src/{a,b}', '~/src/^a',  # AppArmor's globs
    '~/src/"', '~/src/" rwx, "/', '~/src/a\\b', '~/src/a,b', '~/src/a#b', '@{HOME}/src/',  # and its syntax
    '~/src/\n', '~/src/a\nb', '~/src/a\tb', '~/src/\0', '~/src/\x1f',
    '~/src/../.ssh/', '~/src/..', '~/src/.', '~/src/./a', '/..', '~//src', '//etc', '~/src//',
    'src/', './src', '../src', '', '~', '~tester/src', '$HOME/src', ' ~/src/',
], ids=repr)
@pytest.mark.parametrize('access', ['r', 'none'])
def test_refuses_paths_that_are_not_plain(refused, path, access):
    """Also for none: a deny rule that does not match what it seems to protects nothing."""
    assert refused(path, access)


@pytest.mark.parametrize('path', ['~/src/a b/', '~/src/反重力/', '~/src/a..b', '~/src/...', "~/it's", '~/a@b', '~/a~'])
def test_accepts_unusual_but_plain_paths(refused, path):
    assert not refused(path)


def test_refuses_symlinks(apply, compiled, refused, machine):
    """AppArmor matches the resolved path, so a rule for the link would grant or deny nothing."""
    (machine.home / 'real/folder').mkdir(parents=True)
    (machine.home / 'link').symlink_to('real')
    (machine.home / 'dangling').symlink_to('nowhere')
    with pytest.raises(apply.PolicyError, match=f'use the real path {machine.home}/real/folder'):
        compiled(('~/link/folder', 'r'))
    assert refused('~/link') and refused('~/link/') and refused('~/link', 'none') and refused('~/dangling')
    assert not refused('~/real/folder')


# --- what may never be granted ---

@pytest.mark.parametrize('access', ['r', 'rx', 'rw', 'rwx'])
def test_refuses_grants_that_cover_the_home_folder(refused, machine, access):
    for path in ('~/', str(machine.home), f'{machine.home.parent}/', '/'):
        assert refused(path, access), path


@pytest.mark.parametrize('access', ['rw', 'rwx'])
def test_refuses_write_access_outside_the_owners_folders(refused, access):
    for path in ('/opt/data/', '/etc/harness-guard/policy.toml', '/usr/', '/tmp/x', '/media/someone/disk/'):
        assert refused(path, access), path
        assert not refused(path, 'r'), path


@pytest.mark.parametrize('exists', [False, True], ids=['absent', 'existing'])
@pytest.mark.parametrize('access', ['rw', 'rwx'])
def test_refuses_write_access_to_what_unguarded_programs_use(refused, machine, access, exists):
    granted = []
    for name in PROTECTED:
        path = machine.home / name
        if exists and name.endswith('/'):
            path.mkdir(parents=True, exist_ok=True)
        elif exists:
            path.write_text('')
        attempts = [f'~/{name}']
        if name.endswith('/'):
            attempts += [f'~/{name}file', f'~/{name}folder/below/']
            attempts += [f'~/{name[:-1]}'] if exists else []  # else see the next test
        attempts += [f'~/{parent}/' for parent in Path(name).parents if parent != Path('.')]
        granted += [attempt for attempt in attempts if not refused(attempt, access)]
        assert not refused(f'~/{name}', 'r')
    assert granted == []


def test_refuses_write_access_to_a_protected_folder_that_does_not_exist_yet(refused):
    """`~/.config/autostart` as a file: enough to put a symlink there, to a folder in ~/src."""
    names = [f'~/{name[:-1]}' for name in PROTECTED if name.endswith('/')] + ['~/.config', '~/.local']
    assert [name for name in names if not refused(name, 'rw')] == []


def test_refuses_write_access_to_other_places_that_run_at_every_start(refused):
    """~/bin is in PATH through Ubuntu's own ~/.profile; every python3 runs the .pth files below ~/.local/lib."""
    assert [name for name in ('~/bin/', '~/.local/lib/') if not refused(name, 'rw')] == []


# --- whole policies ---

def test_every_agent_gets_a_file_even_without_a_section(apply):
    assert set(apply.compile_policy({}, {'agy': {}, 'new': {}})) == {'agy', 'new'}


def test_agents_do_not_share_grants(apply, machine):
    policy = {'agents': {'agy': {'paths': [{'path': '~/only-agy/', 'access': 'r'}]}}}
    out = apply.compile_policy(policy, {'agy': {}, 'new': {}})
    assert 'only-agy' in out['agy'] and 'only-agy' not in out['new']


def test_reports_every_problem_at_once(apply, machine):
    """The owner fixes the file once, not once per mistake; and one mistake stops the whole policy."""
    text = '''
        [agents.agy]
        github_tokens = true
        paths = [{ path = "~/src/*", access = "r" }, { path = "~/ok/", access = "rwx" },
                 { path = "~/ok2/", access = "write" }, { path = "~/ok/", access = "r" }]
        [agents.claude-code]
        paths = [{ path = "~/.ssh/", access = "rw" }]
        [agents.nobody]
        '''
    with pytest.raises(apply.PolicyError) as error:
        apply.load(text)
    problems = str(error.value).splitlines()
    for expected in ("unknown agent 'nobody'", "agy: unknown setting 'github_tokens'", 'agy: ~/src/*: ',
                     f"agy: {machine.home}/ok2/: access must be ", f'agy: {machine.home}/ok/ is listed twice',
                     f'claude-code: {machine.home}/.ssh/: write access would include '):
        assert [p for p in problems if p.startswith(expected)], expected
    assert len(problems) == 6


def test_the_same_folder_twice(apply, compiled, machine):
    (machine.home / 'src').mkdir()
    with pytest.raises(apply.PolicyError, match='listed twice'):
        compiled(('~/src/', 'rwx'), ('~/src', 'none'))


def test_refuses_an_unknown_table(apply):
    """[agent.agy] for [agents.agy]: the denial in it is dropped without a word."""
    with pytest.raises(apply.PolicyError):
        apply.load('[agent.agy]\npaths = [{ path = "~/src/secret/", access = "none" }]')


def test_refuses_a_token_setting_that_is_not_a_boolean(apply):
    """The launcher passes the token for true alone, so "yes" would look granted and not be."""
    with pytest.raises(apply.PolicyError):
        apply.load('[agents.agy]\ngithub_token = "yes"')


@pytest.mark.parametrize('text', [
    'agents = 1', '[agents]\nagy = 1', '[agents.agy]\npaths = 1',
    '[agents.agy]\npaths = [{ path = "~/src/", access = ["r"] }]',
], ids=str)
def test_refuses_values_of_another_type(apply, text):
    with pytest.raises(apply.PolicyError):
        apply.load(text)


# --- the profiles' variables ---

def variables(text):
    return dict(re.findall(r'^@\{(\w+)\}=(.*)$', text, re.MULTILINE))


def test_variables_name_the_owner(apply, machine):
    found = variables(apply.tunables_text())
    assert (found['HG_USER'], found['HG_UID'], found['HG_HOME']) == ('tester', str(machine.uid), str(machine.home))


@pytest.mark.parametrize('name, value', [
    ('USER', ''), ('USER', 'two words'), ('USER', 'a\n@{X}=b'), ('USER', '../x'), ('USER', 'a{b'), ('USER', '-x'),
    ('HOME', ''), ('HOME', 'home/tester'), ('HOME', '/home/a b'), ('HOME', '/home/*'), ('HOME', '/home/a\n'),
    ('HOME', '/home/{a,b}'), ('HOME', '/home/"'), ('HOME', '/'),
    ('UID', 0), ('UID', -1), ('UID', 2**31),
], ids=str)
def test_variables_refuse_an_owner_that_profiles_cannot_name(apply, name, value):
    """owner.toml goes into every profile as it is, so it must not be able to say more than a name."""
    setattr(apply, name, value)
    with pytest.raises(apply.PolicyError, match='owner.toml'):
        apply.tunables_text()


@pytest.mark.parametrize('guarded, claude_code, antigravity', [
    ((), False, False),
    (('claude-code',), True, False),
    (('claude-desktop',), True, False),  # its guard can write versions/
    (('antigravity',), False, True),
    (('agy',), False, False),
    (('claude-code', 'claude-desktop', 'agy', 'antigravity'), True, True),
], ids=str)
def test_vendor_paths_are_attached_only_while_guarded(apply, machine, guarded, claude_code, antigravity):
    """A released agent must run as its vendor shipped it, not in a guard that matches by path."""
    for agent in guarded:
        (apply.RECEIPTS / f'{agent}.json').write_text('{}')
    found = variables(apply.tunables_text())
    released = '/usr/libexec/harness-guard/released'
    assert found['HG_ATTACH_CLAUDE_CODE'] == (
        f'{machine.home}/.local/share/claude/versions/*' if claude_code else f'{released}/claude-code')
    assert found['HG_ATTACH_ANTIGRAVITY'] == (
        '/opt/antigravity/antigravity' if antigravity else f'{released}/antigravity')


@pytest.mark.parametrize('there, owner, denied', [
    ('nothing', 0, True), ("the owner's own", os.getuid(), True), ('a link', 0, True), ("root's forwarder", 0, False),
], ids=str)
@pytest.mark.parametrize('receipt', [None, '{}', '{"complete": false}'], ids=str)
def test_desktop_never_writes_a_claude_command_that_is_not_guarded(apply, machine, monkeypatch, there, owner, denied,
                                                                   receipt):
    """Desktop's guard reaches the real ~/.local/bin; without a forwarder there, `claude` is the
    owner's own. A guard or release that stopped halfway leaves a receipt either way."""
    entry = machine.home / '.local/bin/claude'
    entry.parent.mkdir(parents=True, exist_ok=True)
    entry.unlink(missing_ok=True)
    if there == 'a link':
        entry.symlink_to('/usr/bin/true')  # root's file, but whose link is it?
    elif there != 'nothing':
        entry.write_text('#!/bin/sh\n')
    if receipt:
        (apply.RECEIPTS / 'claude-code.json').write_text(receipt)
    real = os.lstat

    def lstat(path, **options):
        found = real(path, **options)
        return os.stat_result((*found[:4], owner, *found[5:])) if str(path) == str(entry) else found
    monkeypatch.setattr(os, 'lstat', lstat)
    rule = 'audit deny @{HG_HOME}/.local/bin/claude{,.tmp.*} wl,'
    rules = apply.load((REPO / 'etc/policy.toml').read_text())[0]
    assert [agent for agent, text in rules.items() if rule in text] == (['claude-desktop'] if denied else [])


def parse(apply, rules, folder):
    profile = folder / 'profile'
    profile.write_text(f'abi <abi/5.0>,\ninclude <tunables/global>\n{apply.tunables_text()}\n'
                       f'profile harness-guard-unit-test {{\n{rules}\n}}\n')
    return subprocess.run([PARSER, '-Q', '-K', profile], capture_output=True, text=True, check=False)


@pytest.mark.skipif(not PARSER.exists(), reason='apparmor_parser is not installed')
def test_default_policy_is_valid_apparmor(apply, tmp_path):
    """Parsed only (-Q), never loaded, so no root is needed."""
    compiled, _ = apply.load((REPO / 'etc/policy.toml').read_text())
    assert set(compiled) == {'claude-code', 'claude-desktop', 'agy', 'antigravity'}
    for rules in compiled.values():
        result = parse(apply, rules, tmp_path)
        assert result.returncode == 0, result.stderr
        assert parse(apply, rules.replace('rwkmix,', 'rwkmixz,'), tmp_path).returncode != 0


# --- installing a new policy (--replace) ---

NEW = '[agents.agy]\npaths = [{ path = "~/new/", access = "r" }]\n'


@pytest.fixture
def as_root(apply, machine, monkeypatch):
    """as_root(SHA256, TEXT) runs `harness-guard-apply --replace` as root, on a policy.toml of
    root's, with a stand-in for apparmor_parser: it records what it is asked, and fails if told to."""
    real_stat, policy = os.stat, machine.etc / 'policy.toml'
    apply.policy, apply.owner, apply.parser_fails, apply.parsed = policy, 0, False, []
    policy.chmod(0o644)

    def stat(path, *args, **kw):
        st = real_stat(path, *args, **kw)
        if not isinstance(path, int) and Path(path) == policy:
            return os.stat_result([*st[:4], apply.owner, 0, *st[6:]])
        return st

    def run(command, **kw):
        apply.parsed.append(command)
        if apply.parser_fails:
            raise subprocess.CalledProcessError(1, command)
        return subprocess.CompletedProcess(command, 0, '', '')
    monkeypatch.setattr(os, 'geteuid', lambda: 0)
    monkeypatch.setattr(os, 'stat', stat)
    monkeypatch.setattr(subprocess, 'run', run)

    def replace(sha, text=NEW):
        monkeypatch.setattr(sys, 'argv', ['harness-guard-apply', '--replace', sha])
        monkeypatch.setattr(sys, 'stdin', io.StringIO(text))
        apply.main()
    return replace


def everything_below(folder):
    return {p: p.read_bytes() for p in folder.rglob('*') if p.is_file()}


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_replace_installs_the_policy_that_was_reviewed(apply, as_root):
    before = apply.policy.read_text()
    as_root(sha256(apply.policy))
    assert apply.policy.read_text() == NEW
    assert apply.policy.with_name('policy.toml.bak').read_text() == before
    assert '/new/' in (apply.OUT / 'agy').read_text()
    # Every profile is parsed with the new rules (-Q: without loading) before the first is loaded (-r).
    loads = ['-r' in command for command in apply.parsed]
    assert loads == sorted(loads) and loads.count(False) == 5 and True in loads


def replaces_nothing(apply, machine, attempt):
    before = everything_below(machine.root)
    with pytest.raises((apply.PolicyError, subprocess.CalledProcessError, SystemExit)) as error:
        attempt()
    assert everything_below(machine.root) == before
    return str(error.value)


def test_replace_refuses_when_the_policy_changed_since(apply, machine, as_root):
    stale = sha256(apply.policy)
    apply.policy.write_text(apply.policy.read_text() + '# somebody else was here\n')
    assert 'changed since it was read' in replaces_nothing(apply, machine, lambda: as_root(stale))
    assert not apply.parsed


@pytest.mark.parametrize('sha', ['', 'latest', 'A' * 64, '0' * 63, '0' * 64 + '\n'])
def test_replace_refuses_what_is_not_a_sha256(apply, machine, as_root, sha):
    assert 'harness-guard-apply' in replaces_nothing(apply, machine, lambda: as_root(sha))


def test_replace_refuses_more_than_1_mib(apply, machine, as_root):
    fits = NEW + '#' * ((1 << 20) - len(NEW))
    assert 'larger than 1 MiB' in replaces_nothing(apply, machine, lambda: as_root(sha256(apply.policy), fits + '#'))
    as_root(sha256(apply.policy), fits)
    assert apply.policy.read_text() == fits


@pytest.mark.parametrize('owner, mode', [(1000, 0o644), (0, 0o664), (0, 0o646)])
def test_replace_refuses_a_policy_that_others_can_write(apply, machine, as_root, owner, mode):
    """Whoever could write it could already have changed what root is about to compile."""
    apply.owner = owner
    apply.policy.chmod(mode)
    message = replaces_nothing(apply, machine, lambda: as_root(sha256(apply.policy)))
    assert 'must be owned by root' in message and not apply.parsed


def test_replace_refuses_a_policy_with_problems(apply, machine, as_root):
    bad = NEW.replace('~/new/', '~/')
    assert 'whole home folder' in replaces_nothing(apply, machine, lambda: as_root(sha256(apply.policy), bad))


def test_a_policy_that_does_not_parse_changes_nothing(apply, machine, as_root):
    apply.parser_fails = True
    replaces_nothing(apply, machine, lambda: as_root(sha256(apply.policy)))
    assert len(apply.parsed) == 1 and '-r' not in apply.parsed[0]


def test_replace_needs_root(apply, machine, as_root, monkeypatch):
    monkeypatch.setattr(os, 'geteuid', lambda: machine.uid)
    assert '--replace SHA256' in replaces_nothing(apply, machine, lambda: as_root(sha256(apply.policy)))
