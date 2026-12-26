"""Load the programs in bin/ against a throwaway /etc/harness-guard.

They are single files that root and the launcher run with `python3 -I`, and they read
owner.toml when they start. There is deliberately no way to point an installed program at
another folder (that would be a way to feed a root program your own policy), so the tests
rewrite that one line of the source instead, and fail if it is not there exactly once.
"""
import os
import re
import sys
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]

# Runs a program as __main__ with one thing faked: the AppArmor label that the kernel
# reports for this process, and for the other end of a socket. argv: LABEL PROGRAM ARGS...
LABELLED = '''
import pathlib, runpy, socket, sys
del sys.argv[0]
label = sys.argv.pop(0)
read_text, getsockopt = pathlib.Path.read_text, socket.socket.getsockopt
pathlib.Path.read_text = lambda self, *args, **kw: (
    label if str(self) == '/proc/self/attr/current' else read_text(self, *args, **kw))
socket.socket.getsockopt = lambda self, level, option, *size: (
    label.encode() + b'\\0' if option == socket.SO_PEERSEC else getsockopt(self, level, option, *size))
runpy.run_path(sys.argv[0], run_name='__main__')
'''


def as_module(program, source):
    """SOURCE of bin/PROGRAM as a module; its main() has not run."""
    module = types.ModuleType(program.replace('-', '_'))
    module.__file__ = str(REPO / 'bin' / program)
    exec(compile(source, module.__file__, 'exec'), module.__dict__)
    return module


class Machine:
    """A fake machine below one folder: an owner, their home and the repository's specs."""

    def __init__(self, root):
        self.root = root
        self.etc = root / 'etc/harness-guard'
        self.home = root / 'home/tester'
        self.user, self.uid = 'tester', os.getuid()
        (self.etc / 'agents').mkdir(parents=True)
        self.home.mkdir(parents=True)
        self.owner()
        self.etc.joinpath('policy.toml').write_text((REPO / 'etc/policy.toml').read_text())
        for spec in (REPO / 'agents').glob('*.toml'):
            self.etc.joinpath('agents', spec.name).write_text(spec.read_text())

    def owner(self, uid=None):
        """Write owner.toml; the owner is whoever runs the tests unless UID says otherwise."""
        self.etc.joinpath('owner.toml').write_text(
            f'user = "{self.user}"\nuid = {self.uid if uid is None else uid}\ngid = {os.getgid()}\n'
            f'home = "{self.home}"\n')

    def source(self, program, **constants):
        """bin/PROGRAM with ETC, and any other top-level constant given, set for this machine."""
        text = (REPO / 'bin' / program).read_text()
        for name, value in {'ETC': self.etc, **constants}.items():
            line = f'{name} = ' + (f'Path({str(value)!r})' if isinstance(value, Path) else repr(value))
            text, count = re.subn(rf'^{name} = .*$', lambda _, line=line: line, text, flags=re.MULTILINE)
            assert count == 1, f'bin/{program}: expected exactly one line {name} = ...'
        return text

    def load(self, program, **constants):
        """bin/PROGRAM as a module whose ETC is this machine's; nothing in it has run yet."""
        return as_module(program, self.source(program, **constants))

    def install(self, program, **constants):
        """bin/PROGRAM as a file to run as a process; its ETC is this machine's."""
        path = self.root / 'libexec' / program
        path.parent.mkdir(exist_ok=True)
        path.write_text(self.source(program, **constants))
        path.chmod(0o755)
        return path


def labelled(label, program, *args):
    """The command that runs an installed PROGRAM as if the kernel reported LABEL."""
    return [sys.executable, '-I', '-c', LABELLED, label, str(program), *args]


@pytest.fixture
def machine(tmp_path):
    return Machine(tmp_path)
