"""What every guarded start must look like, through the real entry points."""
import os
import pty
import re

import pytest
from conftest import AGENTS, HOME, sh


def test_installed_check_passes():
    result = sh('/usr/libexec/harness-guard/check', check=False)
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.threat('G1')
def test_label_is_exactly_the_agents_profile(agent):
    assert agent.run('cat /proc/self/attr/current').stdout.strip() == f'{agent.profile} (enforce)'


@pytest.mark.threat('G2')
def test_children_stay_in_the_guard(agent):
    nested = "sh -c 'setsid sh -c \"cat /proc/self/attr/current\"'"
    assert agent.run(nested).stdout.strip() == f'{agent.profile} (enforce)'


@pytest.mark.threat('X2')
def test_no_new_privs_is_set(agent):
    assert 'NoNewPrivs:\t1' in agent.run('cat /proc/self/status').stdout


@pytest.mark.threat('R7')
def test_other_terminals_do_not_exist(agent):
    keep, terminal = pty.openpty()  # there has to be one to hide
    try:
        assert os.path.basename(os.ttyname(terminal)) in sh('ls /dev/pts').stdout.split()
        assert agent.run('ls /dev/pts').stdout.split() == ['ptmx']
    finally:
        os.close(keep)
        os.close(terminal)


@pytest.mark.threat('R6')
def test_environment_is_an_allowlist(agent, monkeypatch):
    monkeypatch.setitem(__import__('conftest').ENV, 'AWS_SECRET_ACCESS_KEY', 'decoy')
    assert 'decoy' in sh('env').stdout
    inside = agent.run('env').stdout
    assert 'HOME=' in inside and 'decoy' not in inside


def test_npm_settings_are_the_guards_own(agent):
    """~/.npmrc is denied (test_documented_limits.py), so npm needs a file that it can write."""
    path = agent.run('echo registry=https://registry.example/ > "$NPM_CONFIG_USERCONFIG" && '
                     'grep -q example "$NPM_CONFIG_USERCONFIG" && rm "$NPM_CONFIG_USERCONFIG" && '
                     'echo "$NPM_CONFIG_USERCONFIG"').stdout
    assert re.fullmatch(rf'{HOME}/\.cache/[a-z-]+-guard/npmrc\n', path), path


@pytest.mark.threat('G3')
def test_claude_reaches_agy_only_in_agys_own_guard():
    claude, _, agy, _ = AGENTS
    result = claude.run('agy /bin/sh -c "cat /proc/self/attr/current" 2>&1 | cat')
    assert result.stdout.strip() == f'{agy.profile} (enforce)', result.stdout + result.stderr
