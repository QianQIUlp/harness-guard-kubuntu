"""Guarding only some of the agents that share settings leaves a gap that nobody could see:
what the guarded one writes there, the other one runs outside every guard."""
import json

import pytest
from setup_machine import SetupMachine

CLAUDE = '  warn  claude-desktop is not guarded but shares ~/.claude with claude-code: '
ATTACHED = '@{HG_ATTACH_CLAUDE_CODE}=/home/tester/.local/share/claude/versions/*\n'
RELEASED = '@{HG_ATTACH_CLAUDE_CODE}=/usr/libexec/harness-guard/released/claude-code\n'


@pytest.fixture
def machine(machine):
    machine = SetupMachine(machine)
    assert machine.cli('guard', '--detected')[0] == 0
    return machine


def warnings(output):
    return [line for line in output.splitlines() if line.startswith('  warn  ')]


def test_all_or_none_guarded_is_no_gap(machine):
    assert warnings(machine.cli('status')[1]) == []
    status, output = machine.cli('release', '--all')
    assert status == 0 and warnings(output) == [] == warnings(machine.cli('status')[1])


def test_releasing_one_of_two_warns_but_does_not_fail(machine):
    status, output = machine.cli('release', 'claude-desktop')
    line, = warnings(output)
    assert status == 0 and line.startswith(CLAUDE)
    status, output = machine.cli('status')
    assert status == 0 and warnings(output) == [line]
    agents = {a['agent']: a for a in json.loads(machine.cli('status', '--json')[1])['agents']}
    assert agents['claude-desktop']['warning'] == line[8:]
    assert agents['claude-code']['warning'] == agents['agy']['warning'] == ''


def test_guarding_one_of_two_warns_too(machine):
    machine.cli('release', '--all')
    status, output = machine.cli('guard', 'antigravity')
    line, = warnings(output)
    assert status == 0 and line.startswith('  warn  agy is not guarded but shares ~/.gemini/config with antigravity: ')
    status, output = machine.cli('guard', 'agy')
    assert status == 0 and warnings(output) == []


def test_only_the_gap_that_this_change_concerns(machine):
    machine.cli('release', 'claude-desktop')
    line, = warnings(machine.cli('release', 'antigravity')[1])
    assert line.startswith('  warn  antigravity ')
    assert len(warnings(machine.cli('guard', '--detected')[1])) == 2


@pytest.mark.parametrize('variables, expected', [(ATTACHED, 0), (RELEASED, 1)])
def test_a_released_claude_code_that_stays_confined_by_path_is_no_gap(machine, variables, expected):
    """While Desktop is guarded, claude-code-guard stays attached to the vendor's binary."""
    status, output = machine.cli('release', 'claude-code')
    assert status == 0 and not warnings(output)  # harness-guard-apply keeps it attached
    machine.setup.TUNABLES.write_text(variables)
    assert len(warnings(machine.cli('status')[1])) == expected


def test_a_half_guarded_agent_is_not_counted_as_guarded(machine):
    machine.cli('release', 'claude-desktop')
    path = machine.receipts / 'claude-code.json'
    path.write_text(json.dumps({**json.loads(path.read_text()), 'complete': False}))
    assert warnings(machine.cli('status')[1]) == []


def test_an_agent_that_is_not_installed_is_no_gap(machine):
    machine.cli('release', 'antigravity')
    machine.app.unlink()
    assert warnings(machine.cli('status')[1]) == []
