"""What every guarded start must look like, through the real entry points."""
from conftest import AGENTS, sh


def test_installed_check_passes():
    result = sh('/usr/libexec/harness-guard/check', check=False)
    assert result.returncode == 0, result.stdout + result.stderr


def test_label_is_exactly_the_agents_profile(agent):
    assert agent.run('cat /proc/self/attr/current').stdout.strip() == f'{agent.profile} (enforce)'


def test_children_stay_in_the_guard(agent):
    nested = "sh -c 'setsid sh -c \"cat /proc/self/attr/current\"'"
    assert agent.run(nested).stdout.strip() == f'{agent.profile} (enforce)'


def test_no_new_privs_is_set(agent):
    assert 'NoNewPrivs:\t1' in agent.run('cat /proc/self/status').stdout


def test_other_terminals_do_not_exist(agent):
    assert agent.run('ls /dev/pts').stdout.split() == ['ptmx']


def test_environment_is_an_allowlist(agent, monkeypatch):
    monkeypatch.setitem(__import__('conftest').ENV, 'AWS_SECRET_ACCESS_KEY', 'decoy')
    assert 'decoy' in sh('env').stdout
    assert 'decoy' not in agent.run('env').stdout


def test_work_area_is_usable(agent):
    result = agent.run('d=$(mktemp -d ~/src/.t.XXXX) && cp /usr/bin/true "$d/t" && "$d/t" && rm -r "$d"')
    assert result.returncode == 0, result.stderr


def test_claude_reaches_agy_only_in_agys_own_guard():
    claude, _, agy, _ = AGENTS
    result = claude.run('agy /bin/sh -c "cat /proc/self/attr/current" 2>&1 | cat')
    assert result.stdout.strip() == f'{agy.profile} (enforce)', result.stdout + result.stderr
