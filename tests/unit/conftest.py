"""Load the programs in bin/ as modules against a throwaway /etc/harness-guard.

They are single files that root and the launcher run with `python3 -I`, and they read
owner.toml when they start. There is deliberately no way to point an installed program at
another folder (that would be a way to feed a root program your own policy), so the tests
rewrite that one line of the source instead, and fail if it is not there exactly once.
"""
import os
import types
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
ETC_LINE = "ETC = Path('/etc/harness-guard')"


class Machine:
    """A fake machine below one folder: an owner, their home and the repository's specs."""

    def __init__(self, root):
        self.root = root
        self.etc = root / 'etc/harness-guard'
        self.home = root / 'home/tester'
        self.user, self.uid = 'tester', os.getuid()
        (self.etc / 'agents').mkdir(parents=True)
        self.home.mkdir(parents=True)
        self.etc.joinpath('owner.toml').write_text(
            f'user = "{self.user}"\nuid = {self.uid}\ngid = {os.getgid()}\nhome = "{self.home}"\n')
        self.etc.joinpath('policy.toml').write_text((REPO / 'etc/policy.toml').read_text())
        for spec in (REPO / 'agents').glob('*.toml'):
            self.etc.joinpath('agents', spec.name).write_text(spec.read_text())

    def load(self, program):
        """bin/PROGRAM as a module whose ETC is this machine's; nothing in it has run yet."""
        path = REPO / 'bin' / program
        source = path.read_text()
        assert source.count(ETC_LINE) == 1, f'{path}: expected exactly one {ETC_LINE!r}'
        module = types.ModuleType(program.replace('-', '_'))
        module.__file__ = str(path)
        code = compile(source.replace(ETC_LINE, f'ETC = Path({str(self.etc)!r})'), str(path), 'exec')
        exec(code, module.__dict__)
        return module


@pytest.fixture
def machine(tmp_path):
    return Machine(tmp_path)
