"""A narrower entry in the owner's policy decides for its path (docs/decisions/0001).

The model below reads the compiled rules the way AppArmor does, and works out separately,
from the policy alone, what they should add up to. It shares no code with the compiler.
tests/kernel/test_policy.py checks the same against a kernel.
"""
import itertools
import random
import re
import shutil
import subprocess

import pytest

MEANS = {'none': set(), 'r': {'r'}, 'rx': {'r', 'm', 'x'}, 'rw': {'r', 'w', 'k'}, 'rwx': {'r', 'w', 'k', 'm', 'x'}}


@pytest.fixture
def apply(machine):
    return machine.load('harness-guard-apply')


@pytest.fixture
def compiled(apply):
    """compiled([(path, access), ...]): the rules for one agent, as a list of lines."""
    def run(entries):
        policy = {'agents': {'x': {'paths': [{'path': p, 'access': a} for p, a in entries]}}}
        return apply.compile_policy(policy, {'x': {}})['x'].splitlines()[1:]
    return run


# --- the model ---

def parse(lines):
    """[(denied?, target, permissions)]; a line the model does not know is an error, not ignored."""
    rule = re.compile(r'  (owner |audit deny |)"([^"*{}]+(?:\*\*|\{,\*\*\}|))" ([rwklmix]+),')
    parts = [rule.fullmatch(line).groups() for line in lines]
    return [('deny' in kind, target, set(perms.replace('ix', 'x'))) for kind, target, perms in parts]


def matches(target, path):
    """/** is everything below a folder but not the folder itself, /{,**} is both."""
    if target.endswith('{,**}'):
        return path.startswith(target[:-5])
    if target.endswith('**'):
        return path.startswith(target[:-2]) and path != target[:-2]
    return path == target


def effective(rules, path):
    """What the rules leave PATH: everything some rule allows, minus everything one denies."""
    hits = [(deny, perms) for deny, target, perms in rules if matches(target, path)]
    return set().union(*(p for deny, p in hits if not deny)) - set().union(*(p for deny, p in hits if deny))


def around(entries, path):
    """Access of every entry that contains PATH or is PATH, outermost first."""
    hits = [(p, a) for p, a in entries if p == path or p.endswith('/') and path.startswith(p)]
    return [a for _, a in sorted(hits, key=lambda hit: len(hit[0]))]


def takes_away(entries, path, access):
    return access == 'none' or any(MEANS[a] - MEANS[access] for a in around(entries, path))


def gives_back(entries):
    """True if, on the way down to some entry, a permission goes and then returns."""
    for path, _ in entries:
        lost = set()
        chain = around(entries, path)
        for depth, access in enumerate(chain):
            if MEANS[access] & lost:
                return True
            lost |= {'r', 'w', 'k', 'm', 'x'} if access == 'none' else set().union(
                *(MEANS[a] for a in chain[:depth])) - MEANS[access]
    return False


# --- many policies against the model ---

NAMES = ('a', 'b', 'ab')
ROOTS = ('{home}/src/', '{home}/.claude/', '/run/media/tester/disk/', '/usr/share/x/')


def random_policy(rng, home):
    entries = {}
    for _ in range(rng.randint(1, 6)):
        root = rng.choice(ROOTS).format(home=home)
        path = root + ''.join(rng.choice(NAMES) + '/' for _ in range(rng.randint(0, 3)))
        if path != root and rng.random() < 0.25:
            path = path.rstrip('/')
        accesses = [a for a in MEANS if 'w' not in a or not root.startswith('/usr')]
        if path.rstrip('/') not in (p.rstrip('/') for p in entries):
            entries[path] = rng.choice(accesses)
    return list(entries.items())


def probes(home):
    """Every folder and file of the little tree the policies are about, four names deep."""
    for root in ROOTS:
        for depth in range(5):
            for names in itertools.product(NAMES, repeat=depth):
                folder = root.format(home=home) + ''.join(f'{n}/' for n in names)
                yield from (folder, folder + 'file', folder.rstrip('/'))


def test_longest_match_decides_for_every_path(apply, compiled, machine):
    rng = random.Random(20261226)
    kept = refused = narrowed = 0
    everywhere = sorted(set(probes(machine.home)))
    for _ in range(400):
        entries = random_policy(rng, machine.home)
        if gives_back(entries):
            refused += 1
            with pytest.raises(apply.PolicyError):
                compiled(entries)
            continue
        kept += 1
        lines = compiled(entries)
        shuffled = entries[:]
        rng.shuffle(shuffled)
        assert sorted(compiled(shuffled)) == sorted(lines)
        rules = parse(lines)

        taken = [p for p, a in entries if takes_away(entries, p, a)]
        narrowed += bool(taken)
        files = [p for p, _ in entries if not p.endswith('/')]
        for path in everywhere:
            chain = around(entries, path)
            wanted, got = MEANS[chain[-1]] if chain else set(), effective(rules, path)
            if any(path.startswith(f'{f}/') for f in files):
                continue  # below something listed as a file: test_file_that_becomes_a_folder
            if not path.endswith('/'):
                assert got == wanted, f'{path}: {got} instead of {wanted}\n{entries}'
            elif any(p.startswith(path) for p in taken):
                assert 'w' not in got, f'{path} can be renamed away from above {taken}\n{entries}'
                assert got <= wanted and 'r' in got or 'r' not in wanted, f'{path}: {got}\n{entries}'
            elif path in dict(entries):  # a folder's own rule only lists it
                assert {'r'} & wanted <= got <= wanted, f'{path}: {got}\n{entries}'
            else:
                assert got == wanted, f'{path}: {got} instead of {wanted}\n{entries}'
    assert min(kept, refused, narrowed) > 30, (kept, refused, narrowed)  # the seed still covers each kind


@pytest.mark.skipif(not shutil.which('apparmor_parser', path='/usr/sbin:/sbin'), reason='no apparmor_parser')
def test_the_parser_accepts_the_rules(apply, compiled, machine, tmp_path):
    rng, blocks = random.Random(7), []
    while len(blocks) < 40:
        entries = random_policy(rng, machine.home)
        if not gives_back(entries):
            blocks.append('\n'.join([f'profile t{len(blocks)} {{', *compiled(entries), '}\n']))
    profile = tmp_path / 'profile'
    profile.write_text('abi <abi/5.0>,\n' + ''.join(blocks))
    result = subprocess.run(['/usr/sbin/apparmor_parser', '-Q', '-K', str(profile)], capture_output=True, text=True)
    assert result.returncode == 0, result.stderr


# --- the same, one case at a time ---

def denials(lines):
    return {target: perms for target, perms in re.findall(r'  audit deny "([^"]+)" (\w+),', '\n'.join(lines))}


def test_none_cannot_be_renamed_away(compiled, machine):
    src = f'{machine.home}/src'
    assert denials(compiled([('~/src/', 'rwx'), ('~/src/team/proj/secret/', 'none')])) == {
        f'{src}/': 'w', f'{src}/team/': 'w', f'{src}/team/proj/': 'w',
        f'{src}/team/proj/secret/': 'rwklmx', f'{src}/team/proj/secret/**': 'rwklmx'}


def test_none_without_a_container(compiled, machine):
    """The hand-written rules may grant it and the folders above it, so nothing here can be left out."""
    assert denials(compiled([('~/.claude/projects/old/', 'none')])) == {
        f'{machine.home}/.claude/': 'w', f'{machine.home}/.claude/projects/': 'w',
        f'{machine.home}/.claude/projects/old/': 'rwklmx', f'{machine.home}/.claude/projects/old/**': 'rwklmx'}


def test_the_owners_roots_stay_out_of_it(compiled, machine):
    assert f'{machine.home}/' not in denials(compiled([('~/a/b/', 'none')]))
    assert denials(compiled([('/run/media/tester/disk/x', 'none')])).keys() == {
        '/run/media/tester/disk/', '/run/media/tester/disk/x', '/run/media/tester/disk/x/{,**}'}


def test_outside_the_owners_roots_every_folder_counts(compiled):
    assert denials(compiled([('/tmp/claude-1000/a/b/', 'none')])).keys() == {
        '/tmp/', '/tmp/claude-1000/', '/tmp/claude-1000/a/', '/tmp/claude-1000/a/b/', '/tmp/claude-1000/a/b/**'}


@pytest.mark.parametrize('outer, inner, own, below', [
    ('rwx', 'r', 'wkmx', 'wkmx'), ('rw', 'r', 'wk', 'wk'), ('rwx', 'rx', 'wk', 'wk'), ('rw', 'rx', 'wk', 'wk'),
    ('rwx', 'rw', 'wmx', 'mx'), ('rx', 'r', 'wmx', 'mx'), ('rx', 'rw', 'wmx', 'mx')])
def test_exactly_what_is_missing_is_denied(compiled, machine, outer, inner, own, below):
    """Except that the folder itself is never writable: renaming it would undo the entry."""
    denied = denials(compiled([('~/src/', outer), ('~/src/in/', inner)]))
    assert denied == {f'{machine.home}/src/': 'w', f'{machine.home}/src/in/': own, f'{machine.home}/src/in/**': below}


@pytest.mark.parametrize('outer, inner', [('r', 'r'), ('r', 'rwx'), ('rx', 'rwx'), ('rw', 'rwx'), ('rwx', 'rwx')])
def test_wider_entries_need_no_denial(compiled, outer, inner):
    assert not denials(compiled([('~/src/', outer), ('~/src/in/', inner)]))


def test_no_container_no_denial(compiled):
    assert not denials(compiled([('~/src/', 'rwx'), ('~/.agents/skills/', 'rx'), ('~/src-old/', 'r')]))


def test_file_that_becomes_a_folder(compiled, machine):
    """~/src/later may not exist yet, so it can't be known to be a file."""
    later = f'{machine.home}/src/later'
    rules = parse(compiled([('~/src/', 'rwx'), ('~/src/later', 'none')]))
    assert [effective(rules, p) for p in (later, f'{later}/', f'{later}/key', f'{later}r')] == [
        set(), set(), set(), MEANS['rwx']]


@pytest.mark.parametrize('entries, wide, narrow', [
    ([('~/src/', 'rwx'), ('~/src/a/', 'r'), ('~/src/a/b/', 'rw')], 'src/a/b/', 'src/a/'),
    ([('~/src/a/b/', 'r'), ('~/src/a/', 'none')], 'src/a/b/', 'src/a/'),
    ([('~/src/', 'rwx'), ('~/src/a/', 'rw'), ('~/src/a/run', 'rx')], 'src/a/run', 'src/a/'),
    ([('~/src/', 'rwx'), ('~/src/a/', 'r'), ('~/src/a/b/', 'r'), ('~/src/a/b/c/', 'rx')], 'src/a/b/c/', 'src/a/b/'),
])
def test_giving_back_is_an_error_that_names_both(apply, compiled, machine, entries, wide, narrow):
    with pytest.raises(apply.PolicyError) as error:
        compiled(entries)
    assert str(error.value).startswith(f'x: {machine.home}/{wide}: ')
    assert f' is more than {machine.home}/{narrow} (' in str(error.value)


def test_the_same_path_as_file_and_folder_is_listed_twice(apply, compiled):
    with pytest.raises(apply.PolicyError, match='listed twice'):
        compiled([('~/src/a', 'none'), ('~/src/a/', 'rwx')])


def test_agents_do_not_narrow_each_other(apply):
    wide = {'path': '~/src/', 'access': 'rwx'}
    policy = {'agents': {'x': {'paths': [wide, {'path': '~/src/a/', 'access': 'none'}]}, 'y': {'paths': [wide]}}}
    rules = apply.compile_policy(policy, {'x': {}, 'y': {}})
    assert denials(rules['x'].splitlines()) and not denials(rules['y'].splitlines())


@pytest.mark.parametrize('listed', ['~/src/Key', '~/src/Key.d/'])
def test_a_name_that_ignores_case_is_refused(apply, compiled, machine, monkeypatch, listed):
    """A disk that ignores case, played by os.lstat; tests/kernel has a real one."""
    src = machine.home / 'src'
    (src / 'Key.d').mkdir(parents=True)
    (src / 'Key').touch()
    entries = [('~/src/', 'rwx'), (listed, 'r')]
    assert compiled(entries)
    real = apply.os.lstat
    monkeypatch.setattr(apply.os, 'lstat', lambda p: real(str(p).replace('kEY.D', 'Key.d').replace('kEY', 'Key')))
    with pytest.raises(apply.PolicyError, match='ignores upper and lower case'):
        compiled(entries)
    assert compiled([(listed, 'none')]) and compiled(entries[:1])  # nothing grants it, or nothing narrows


def test_another_file_or_a_symlink_in_other_case_is_fine(compiled, machine):
    src = machine.home / 'src'
    src.mkdir()
    for name in ('Key', 'Env', 'eNV'):
        (src / name).touch()
    (src / 'kEY').symlink_to('Key')
    assert compiled([('~/src/', 'rwx'), ('~/src/Key', 'none'), ('~/src/Env', 'none')])
