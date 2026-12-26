"""Guarding is all or nothing: whatever fails or is killed halfway, `status` never says an
agent is guarded that is not, and the machine can always be put back exactly."""
import fcntl
import json
import os
import shutil
import signal
import types
from dataclasses import asdict

import pytest
from setup_machine import AGENTS, SetupMachine, State


@pytest.fixture
def machine(machine):
    machine = SetupMachine(machine)
    shutil.rmtree(machine.home / '.local/state')  # so that every folder has to be created
    return machine


def fail_once(at):
    def interrupt(change):
        if change == at:
            raise OSError(5, f'change {at} failed')
    return interrupt


def fail_from(at):
    def interrupt(change):
        if change >= at:
            raise OSError(5, f'change {at} and all later ones failed')
    return interrupt


def each_change(machine, interrupt, *command):
    """Run COMMAND over and over, interrupted at its first change, its second, and so on,
    until it needs no more changes. The caller puts the machine back after each."""
    at = 0
    while True:
        at += 1
        machine.changes, machine.interrupt = 0, interrupt(at)
        result = machine.cli(*command)
        machine.interrupt = None
        if machine.changes < at:
            assert result[0] == 0, result[1]
            return
        yield result


def assert_put_back(machine, before, output):
    if 'module vhost_vsock is in use; it unloads at the next boot' in output:
        machine.state.modules.clear()  # the next boot
    assert machine.snapshot() == before, output


def report(machine, agent):
    status, output = machine.cli('status', '--json')
    assert status == 0, output
    return {a['agent']: a for a in json.loads(output)['agents']}[agent]


def assert_open(machine, agent):
    """Status says that AGENT is not guarded, and exits with a failure."""
    status, output = machine.cli('status')
    line, = (line for line in output.splitlines() if f' {agent}: ' in line)
    assert status == 1 and line.startswith('  FAIL  '), output
    assert not report(machine, agent)['guarded']


@pytest.mark.parametrize('agent', AGENTS)
def test_a_failing_step_is_undone(machine, agent):
    before, failed = machine.snapshot(), set()
    apply = machine.setup.apply

    def note(item, content):
        try:
            apply(item, content)
        except Exception:
            failed.add(machine.setup.key(item))
            raise
    machine.setup.apply = note
    steps = {machine.setup.key(item) for item in machine.setup.plan(agent)}

    for status, output in each_change(machine, fail_once, 'guard', agent):
        if status == 0:  # what failed is optional: the hand-off socket starts at the next login
            assert 'starts at your next login' in output or agent == 'agy', output
            assert report(machine, agent)['guarded']
            assert machine.cli('release', '--all')[0] == 0
        else:
            assert 'failed' in output  # the original error
            assert 'changed since' not in output  # nobody else did anything here
            assert_open(machine, agent)
            assert not list(machine.receipts.iterdir())
        assert_put_back(machine, before, output)
    assert failed == steps  # every step of the plan has failed at least once


@pytest.mark.parametrize('agent', AGENTS)
def test_when_undoing_fails_too_the_receipt_stays_incomplete(machine, agent):
    before, incomplete = machine.snapshot(), 0
    for status, output in each_change(machine, fail_from, 'guard', agent):
        if status == 0:
            assert report(machine, agent)['guarded']
        else:
            assert_open(machine, agent)
            if machine.snapshot() != before:
                assert report(machine, agent)['incomplete'], output
                incomplete += 1
        assert machine.cli('release', '--all')[0] == 0
        assert_put_back(machine, before, output)
    assert incomplete


def killed_at_each_change(machine, folder, *command):
    """Like each_change(), but with a real SIGKILL, in a child that writes the emulated
    state down first."""
    notes, at = folder / 'state.json', 0

    def write_down():
        notes.write_text(json.dumps(asdict(machine.state)))

    def interrupt(change):
        if change == at:
            write_down()
            os.kill(os.getpid(), signal.SIGKILL)

    while True:
        at += 1
        if not (child := os.fork()):
            machine.changes, machine.interrupt = 0, interrupt
            status, _ = machine.cli(*command)
            write_down()
            os._exit(status)
        result = os.waitstatus_to_exitcode(os.waitpid(child, 0)[1])
        machine.state = State(**json.loads(notes.read_text()))
        if result != -signal.SIGKILL:
            assert result == 0
            return
        yield at


@pytest.mark.parametrize('then', ['release', 'guard'])
@pytest.mark.parametrize('agent', AGENTS)
def test_killed_while_guarding(machine, agent, then, tmp_path_factory):
    before = machine.snapshot()
    assert machine.cli('guard', agent)[0] == 0
    guarded = machine.snapshot(times=False)
    assert machine.cli('release', '--all')[0] == 0

    for at in killed_at_each_change(machine, tmp_path_factory.mktemp('killed'), 'guard', agent):
        assert_open(machine, agent)
        assert report(machine, agent)['incomplete']
        if then == 'guard':
            assert machine.cli('guard', agent)[0] == 0
            assert machine.snapshot(times=False) == guarded, f'killed at change {at}'
            assert report(machine, agent)['guarded']
        assert machine.cli('release', '--all')[0] == 0
        assert machine.snapshot() == before, f'killed at change {at}'
    assert at >= len(machine.setup.plan(agent))


@pytest.mark.parametrize('agent', AGENTS)
def test_killed_while_releasing(machine, agent, tmp_path_factory):
    before = machine.snapshot()
    assert machine.cli('guard', agent)[0] == 0
    for at in killed_at_each_change(machine, tmp_path_factory.mktemp('killed'), 'release', '--all'):
        assert_open(machine, agent)
        assert machine.cli('release', '--all')[0] == 0
        assert machine.snapshot() == before, f'killed at change {at}'
        assert machine.cli('guard', agent)[0] == 0


@pytest.mark.parametrize('interrupt', [fail_once, fail_from])
@pytest.mark.parametrize('agent', AGENTS)
def test_guarding_again_never_loses_the_originals(machine, agent, interrupt):
    """An upgrade that brings other forwarders fails halfway: the agent stays as guarded as
    it is, status stops vouching for it, and releasing still finds the way back."""
    before, launcher = machine.snapshot(), machine.setup.LAUNCHER
    assert machine.cli('guard', agent)[0] == 0
    machine.setup.LAUNCHER = '/usr/libexec/harness-guard/launcher-2'
    for status, output in each_change(machine, interrupt, 'guard', agent):
        if status:
            assert_open(machine, agent)
            assert report(machine, agent)['incomplete'], output
        assert machine.cli('release', '--all')[0] == 0
        assert_put_back(machine, before, output)
        machine.setup.LAUNCHER = launcher
        assert machine.cli('guard', agent)[0] == 0
        machine.setup.LAUNCHER = '/usr/libexec/harness-guard/launcher-2'
    assert report(machine, agent)['guarded']
    assert machine.cli('release', '--all')[0] == 0
    assert machine.snapshot() == before


@pytest.mark.parametrize('interrupt', [fail_once, fail_from])
@pytest.mark.parametrize('agent', AGENTS)
def test_a_release_that_failed_can_be_repeated(machine, agent, interrupt):
    before = machine.snapshot()
    assert machine.cli('guard', agent)[0] == 0
    failed = 0
    for status, output in each_change(machine, interrupt, 'release', '--all'):
        if report(machine, agent)['incomplete']:
            assert status == 1 and 'FAILED' in output
            assert_open(machine, agent)
            failed += 1
        assert machine.cli('release', '--all')[0] == 0
        assert_put_back(machine, before, output)
        assert machine.cli('guard', agent)[0] == 0
    assert failed


def test_a_receipt_from_0_7_counts_as_complete(machine):
    assert machine.cli('guard', 'agy')[0] == 0
    path = machine.receipts / 'agy.json'
    receipt = json.loads(path.read_text())
    assert receipt.pop('complete') is True
    path.write_text(json.dumps(receipt))
    assert report(machine, 'agy')['guarded'] and not report(machine, 'agy')['incomplete']


def test_an_agent_released_by_name_stays_released_when_guarding_it_fails(machine):
    assert machine.cli('guard', 'agy')[0] == machine.cli('release', 'agy')[0] == 0
    machine.changes, machine.interrupt = 0, fail_once(1)
    assert machine.cli('guard', 'agy')[0] == 1
    assert (machine.released / 'agy').exists()


def test_a_failed_reload_is_a_failed_guard(machine):
    """The profiles attach to the vendor's path only after a reload, so without one the
    agent is not guarded yet."""
    before = machine.snapshot()
    tool = machine.tool

    def no_reload(name, args):
        return ('', 1) if name == 'harness-guard-apply' else tool(name, args)
    machine.tool = no_reload
    status, output = machine.cli('guard', 'antigravity')
    assert status == 1 and 'harness-guard-apply' in output
    assert_open(machine, 'antigravity')
    assert machine.snapshot() == before


def test_a_guard_undone_at_the_very_end_is_detached_again(machine, monkeypatch):
    """Interrupted after the reload, before the receipt is complete: a released Antigravity
    that stayed attached by path could not even start."""
    save = machine.setup.save

    def interrupted(path, value):
        if value['complete']:
            raise KeyboardInterrupt
        save(path, value)
    monkeypatch.setattr(machine.setup, 'save', interrupted)
    before = machine.snapshot()
    with pytest.raises(KeyboardInterrupt):
        machine.cli('guard', 'antigravity')
    assert machine.reloads == [['antigravity'], []]
    assert machine.snapshot() == before


def private_agy_without_entry(machine):
    machine.file(machine.agy_real, machine.agy.read_bytes(), 0o755)
    machine.agy.unlink()
    return 'agy'


def desktop_diverted_with_a_forwarder(machine):
    machine.move(machine.desktop, f'{machine.desktop}.real')
    machine.state.diversions[str(machine.desktop)] = f'{machine.desktop}.real'
    machine.file(machine.desktop, b'#!/bin/sh\nexec something else\n', 0o755)
    return 'claude-desktop'


def forwarder_whose_receipt_was_lost(machine):
    machine.claude.unlink()
    machine.file(machine.claude, machine.forwarder('claude-code'), 0o755)
    machine.state.owners[str(machine.claude)] = [0, 0]
    return 'claude-code'


def immutable_forwarder_whose_receipt_was_lost(machine):
    agent = forwarder_whose_receipt_was_lost(machine)
    machine.state.immutable.append(str(machine.claude))
    return agent


def own_immutable_menu_entry(machine):
    machine.state.immutable.append(str(machine.menu))
    return 'antigravity'


@pytest.mark.parametrize('start', [private_agy_without_entry, desktop_diverted_with_a_forwarder,
                                   forwarder_whose_receipt_was_lost,
                                   immutable_forwarder_whose_receipt_was_lost, own_immutable_menu_entry])
def test_unusual_starting_points_are_put_back_too(machine, start):
    agent = start(machine)
    before = machine.snapshot()
    for status, output in each_change(machine, fail_once, 'guard', agent):
        if status == 0:
            assert machine.cli('release', '--all')[0] == 0
        assert_put_back(machine, before, output)
        assert not list(machine.receipts.iterdir())
    assert machine.cli('release', '--all')[0] == 0
    assert machine.snapshot() == before


def test_status_notices_an_entry_point_that_was_replaced(machine):
    """A vendor's reinstall puts its own command back; the receipt alone does not show it."""
    assert machine.cli('guard', 'antigravity')[0] == 0
    machine.app_entry.unlink()
    machine.link(machine.app_entry, machine.app)
    status, output = machine.cli('status')
    assert status == 1
    assert f'  FAIL  antigravity: {machine.app_entry} no longer runs the launcher' in output
    assert machine.cli('guard', 'antigravity')[0] == 0
    assert '  ok    antigravity: guarded since' in machine.cli('status')[1]


def test_only_one_change_at_a_time(machine, monkeypatch):
    before = machine.snapshot()
    machine.receipts.parent.mkdir(parents=True)

    def no_wait(lock, operation):
        fcntl.flock(lock, operation | fcntl.LOCK_NB)
    monkeypatch.setattr(machine.setup, 'fcntl', types.SimpleNamespace(flock=no_wait, LOCK_EX=fcntl.LOCK_EX))
    with open(machine.receipts.parent / 'lock', 'w') as other:
        fcntl.flock(other, fcntl.LOCK_EX)
        status, output = machine.cli('guard', 'agy')
        assert status == 1 and 'temporarily unavailable' in output
    assert machine.snapshot() == before and not machine.receipts.exists()
