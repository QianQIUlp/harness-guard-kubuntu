"""harness-guard-apply against a stand-in for apparmor_parser and the kernel's files: a
load that fails leaves the previous policy on disk and loaded, and --verify only says ok
when it has compared. tests/kernel/test_status.py asks the real ones the same."""
import hashlib
import os
import sys
import types
from pathlib import Path

import pytest

PROFILES = ('harness-guard-launcher', 'agy-guard', 'antigravity-guard', 'claude-code-guard', 'claude-desktop-guard')
# "Compiles" a profile to its text and that of everything it could include. `refuse` holds
# how many more profiles load before one is refused, and `keep-refusing` makes that last.
PARSER = '''#!{python} -IS
import hashlib, sys
from compression import zstd
from pathlib import Path
root = Path({root!r})
etc = root / 'etc/apparmor.d'
def policy(path):
    parts = [path, include / 'tunables/harness-guard', *sorted((include / 'harness-guard').iterdir())]
    return b''.join(p.read_bytes() for p in parts)
args = sys.argv[1:]
if '-I' in args:
    include = Path(args[args.index('-I') + 1])
else:
    include = etc
paths = [Path(a) for a in args if a.startswith('/') and Path(a).parent.name == 'apparmor.d']
for path in paths[:]:
    if (etc / 'disable' / path.name).exists():
        paths.remove(path)
        print('Skipping profile in', etc / 'disable:', path.name, file=sys.stderr)
if '-S' in args and paths:
    sys.stdout.buffer.write(b'\\x01\\x03' + bytes(6) + zstd.compress(policy(paths[0])))
elif '-r' in args:
    for path in paths:
        if (root / 'refuse').exists():
            left = int((root / 'refuse').read_text())
            if left == 0:
                (root / 'keep-refusing').exists() or (root / 'refuse').unlink()
                sys.exit('unable to load ' + path.name)
            (root / 'refuse').write_text(str(left - 1))
        entry = root / 'kernel' / (path.name + '.7')
        entry.mkdir(exist_ok=True)
        (entry / 'mode').write_text('enforce\\n')
        (entry / 'raw_sha256').write_text(hashlib.sha256(policy(path)).hexdigest() + '\\n')
'''


class RootOwned(type(Path())):
    """policy.toml has to belong to root and be writable by nobody else, which a test can't arrange."""

    def stat(self, **kwargs):
        return types.SimpleNamespace(st_uid=0, st_mode=super().stat(**kwargs).st_mode & ~0o022)


@pytest.fixture
def program(machine):
    program = machine.load('harness-guard-apply')
    program.root = machine.root
    program.ETC = RootOwned(machine.etc)
    program.APPARMOR = machine.root / 'etc/apparmor.d'
    program.OUT = program.APPARMOR / 'harness-guard'
    program.TUNABLES = program.APPARMOR / 'tunables/harness-guard'
    program.RECEIPTS = machine.root / 'receipts'
    program.KERNEL = machine.root / 'kernel'
    program.PARSER = str(machine.root / 'parser')
    program.KERNEL.mkdir()
    program.TUNABLES.parent.mkdir(parents=True)
    for profile in PROFILES:
        (program.APPARMOR / profile).write_text(f'profile {profile} {{ }}\n')
    parser = Path(program.PARSER)
    parser.write_text(PARSER.format(python=sys.executable, root=str(machine.root)))
    parser.chmod(0o755)
    return program


def state(program):
    folders = (program.ETC, program.APPARMOR, program.KERNEL)
    return {str(p): p.read_bytes() for folder in folders for p in sorted(folder.rglob('*')) if p.is_file()}


def new_policy(program):
    current = (program.ETC / 'policy.toml').read_bytes()
    text = '[agents.agy]\npaths = [{ path = "~/other/", access = "r" }]\n'
    return hashlib.sha256(current).hexdigest(), text


def test_what_was_applied_is_verified(program, capsys):
    program.apply()
    capsys.readouterr()
    assert program.verify() == 0
    lines = capsys.readouterr().out.splitlines()
    assert len(lines) == 1 + len(PROFILES) and all(line.startswith('  ok    ') for line in lines)
    assert [line.split()[1].rstrip(':') for line in lines[1:]] == list(PROFILES)
    program.apply(new_policy(program))
    assert program.verify() == 0


def other_policy_loaded(program):
    (program.KERNEL / 'agy-guard.7/raw_sha256').write_text('0' * 64 + '\n')
    return 1, 'agy-guard: the kernel enforces something else'


def edited_without_loading(program):
    with open(program.APPARMOR / 'agy-guard', 'a') as f:
        f.write('# one more rule\n')
    return 1, 'agy-guard: the kernel enforces something else'


def complain_mode(program):
    (program.KERNEL / 'agy-guard.7/mode').write_text('complain\n')
    return 1, 'agy-guard is in complain mode'


def not_loaded(program):
    (program.KERNEL / 'agy-guard.7').rename(program.KERNEL / 'agy-guard-of-another.7')
    return 1, 'agy-guard is not loaded'


def disable(program, profile):
    """What aa-disable does."""
    (program.APPARMOR / 'disable').mkdir()
    (program.APPARMOR / 'disable' / profile).symlink_to(f'../{profile}')
    (program.KERNEL / f'{profile}.7').rename(program.root / 'removed')


def disabled(program):
    disable(program, 'agy-guard')
    return 1, 'agy-guard does not compile: Skipping profile in'


def policy_not_applied(program):
    (program.ETC / 'policy.toml').write_text(new_policy(program)[1])
    return 1, 'not what the policy, owner and receipts compile to'


def receipt_not_applied(program):
    program.RECEIPTS.mkdir()
    (program.RECEIPTS / 'antigravity.json').write_text('{}')
    return 1, 'tunables/harness-guard: not what the policy, owner and receipts compile to'


def invalid_policy(program):
    (program.ETC / 'policy.toml').write_text('[agents.agy]\npaths = [{ path = "~/*", access = "r" }]\n')
    return 1, 'without globs'


def hash_not_exported(program):
    (program.KERNEL / 'agy-guard.7/raw_sha256').unlink()
    return 2, 'agy-guard: cannot tell'


def kernel_files_unreadable(program):
    program.KERNEL = program.root / 'nowhere'
    return 2, 'agy-guard: cannot tell'


def unknown_format(program):
    parser = Path(program.PARSER)
    parser.write_text(parser.read_text().replace('zstd.compress(', 'bytes('))
    return 2, 'agy-guard: cannot tell'


@pytest.mark.parametrize('change', [
    other_policy_loaded, edited_without_loading, complain_mode, not_loaded, disabled, policy_not_applied,
    receipt_not_applied, invalid_policy, hash_not_exported, kernel_files_unreadable, unknown_format],
    ids=lambda f: f.__name__)
def test_verify_is_never_ok_about_what_it_did_not_confirm(program, capsys, change):
    program.apply()
    status, text = change(program)
    capsys.readouterr()
    assert program.verify() == status
    line, = (line for line in capsys.readouterr().out.splitlines() if text in line)
    assert line.startswith('  FAIL  ')


def test_a_disabled_profile_is_not_called_applied(program, capsys):
    """The parser skips it and reports success."""
    program.apply()
    disable(program, 'agy-guard')
    capsys.readouterr()
    program.apply()
    result = capsys.readouterr()
    assert result.out == 'Applied to running agents: antigravity, claude-code, claude-desktop\n'
    assert 'agy-guard is disabled' in result.err
    assert program.verify() == 1


@pytest.mark.parametrize('replace', [False, True])
@pytest.mark.parametrize('loaded', range(len(PROFILES)))
def test_a_refused_load_leaves_everything_as_it_was(program, loaded, replace):
    program.apply()
    before = state(program)
    program.UID += 1  # so that every profile compiles to something else
    (program.root / 'refuse').write_text(str(loaded))
    with pytest.raises(program.subprocess.CalledProcessError):
        program.apply(new_policy(program) if replace else None)
    program.UID -= 1
    assert state(program) == before
    assert program.verify() == 0


@pytest.mark.skipif(os.geteuid() == 0, reason='root can write everywhere')
def test_a_failed_write_leaves_everything_as_it_was(program):
    program.apply()
    before = state(program)
    program.UID += 1  # the variables change too, and can't be written
    program.TUNABLES.parent.chmod(0o555)
    with pytest.raises(PermissionError):
        program.apply(new_policy(program))
    program.TUNABLES.parent.chmod(0o755)
    program.UID -= 1
    assert state(program) == before
    assert program.verify() == 0


def test_when_the_way_back_fails_too_it_says_so(program):
    program.apply()
    (program.root / 'refuse').write_text('2')
    (program.root / 'keep-refusing').touch()
    with pytest.raises(program.PolicyError, match='putting it back failed too.*--verify'):
        program.apply(new_policy(program))
    assert program.verify() == 1


def test_a_first_load_that_fails_leaves_no_files(program):
    before = state(program)
    (program.root / 'refuse').write_text('0')
    with pytest.raises(program.subprocess.CalledProcessError):
        program.apply()
    assert state(program) == before


def test_rules_of_an_agent_that_is_gone_are_removed(program):
    program.apply()
    (program.OUT / 'gone').write_text('')
    assert program.verify() == 1
    program.apply()
    assert not (program.OUT / 'gone').exists() and program.verify() == 0
