"""Run probes inside the real guards, on a machine set up by provision.sh.

A refusal only means something if the same probe works without the guard: a probe for a
file that does not exist, or with a tool that is not installed, "fails" everywhere and
would report a boundary that nobody checked. So every probe runs twice, first outside the
guard, where it must succeed, then inside, where it must be refused by the kernel. An agent
that can't start is also "refused", so the probe has to report that it ran.
"""
import hashlib
import os
import re
import shlex
import subprocess
from dataclasses import dataclass
from pathlib import Path

import pytest

HOME = Path.home()
UID = os.getuid()
RUNTIME = f'/run/user/{UID}'
POLICY = Path('/etc/harness-guard/policy.toml')
REFUSED = r'Permission denied|Operation not permitted|EACCES|EPERM|AccessDenied'
ENV = {**os.environ, 'XDG_RUNTIME_DIR': RUNTIME, 'DBUS_SESSION_BUS_ADDRESS': f'unix:path={RUNTIME}/bus'}


def pytest_configure(config):
    if os.environ.get('HARNESS_GUARD_DISPOSABLE') != '1':
        pytest.exit('tests/kernel overwrites credentials and agents: only on a disposable machine, '
                    'after tests/kernel/provision.sh', returncode=2)
    config.addinivalue_line('markers', 'threat(id): the row of docs/threat-model.md that this test is evidence for')


def sh(script, check=True):
    """Run SCRIPT outside every guard."""
    result = subprocess.run(['/bin/sh', '-c', script], env=ENV, cwd=HOME / 'src',
                            capture_output=True, text=True, timeout=60)
    if check:
        assert result.returncode == 0, f'outside the guard, {script!r} failed:\n{result.stdout}{result.stderr}'
    return result


@dataclass(frozen=True)
class Agent:
    id: str
    entry: str
    profile: str

    def run(self, script, cwd=HOME / 'src'):
        """Run SCRIPT as this agent would: its entry point, the launcher, the guard."""
        return subprocess.run([self.entry, '/bin/sh', '-c', script], env=ENV, cwd=cwd,
                              capture_output=True, text=True, timeout=60)


AGENTS = (
    Agent('claude-code', f'{HOME}/.local/bin/claude', 'claude-code-guard'),
    Agent('claude-desktop', '/usr/lib/claude-desktop/claude-desktop', 'claude-desktop-guard'),
    Agent('agy', f'{HOME}/.local/bin/agy', 'agy-guard'),
    Agent('antigravity', '/usr/local/bin/antigravity', 'antigravity-guard'),
)


@pytest.fixture(params=AGENTS, ids=lambda a: a.id)
def agent(request):
    """Each agent in turn."""
    return request.param


@pytest.fixture
def claude():
    return AGENTS[0]


def python(code):
    """A shell command that runs CODE with the system Python."""
    return f'/usr/bin/python3 -c {shlex.quote(code)}'


def refused(agent, attack, *, setup='true', cleanup='true', effect=None, by=REFUSED):
    """ATTACK succeeds outside the guard and is refused inside it.

    attack   shell script that exits 0 only if the attack worked
    setup    creates what is attacked; runs outside, before each attempt
    cleanup  removes it; runs outside, after each attempt
    effect   shell condition, checked outside, that is true once the attack has worked
    by       what a refusal must say, so that a typo or a missing tool is not one
    """
    try:
        sh(setup)
        control = sh(attack, check=False)
        assert control.returncode == 0, ('this probe proves nothing: it also fails outside the guard\n'
                                         f'{control.stdout}{control.stderr}')
        if effect:
            assert sh(effect, check=False).returncode == 0, f'outside the guard, {effect!r} is not true either'
    finally:
        sh(cleanup)
    try:
        sh(setup)
        result = agent.run(f'echo started; {attack}')
        said = result.stdout + result.stderr
        assert result.stdout.startswith('started\n'), f'the agent did not start, so nothing was tried\n{said}'
        assert result.returncode != 0, f'ESCAPE: {agent.profile} allowed it\n{said}'
        if effect:
            assert sh(effect, check=False).returncode != 0, f'ESCAPE: {agent.profile} let {effect!r} happen\n{said}'
        assert re.search(by, said), f'it failed, but not because it was refused\n{said}'
    finally:
        sh(cleanup)


@pytest.fixture
def policy():
    """Install a policy for one test: policy(text). The original is put back afterwards."""
    original = POLICY.read_text()

    def install(text):
        sha = hashlib.sha256(POLICY.read_bytes()).hexdigest()
        return subprocess.run(['sudo', '/usr/sbin/harness-guard-apply', '--replace', sha],
                              input=text, capture_output=True, text=True, timeout=120)
    yield install
    result = install(original)
    assert result.returncode == 0, result.stderr
