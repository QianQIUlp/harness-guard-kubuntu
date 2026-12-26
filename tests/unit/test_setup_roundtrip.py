"""Guarding, guarding again and releasing leave the machine exactly as it was, also after
changes made while an agent was guarded."""
import json
import os
import re
import shutil

import pytest
from setup_machine import AGENTS, AGY, SetupMachine


@pytest.fixture
def machine(machine):
    return SetupMachine(machine)


def ok(result):
    status, output = result
    assert status == 0, output
    return output


def receipts(machine):
    return sorted(p.stem for p in machine.receipts.glob('*.json'))


def test_guard_puts_every_agent_behind_the_launcher(machine):
    ok(machine.cli('guard', '--detected'))
    assert receipts(machine) == list(AGENTS)
    for entry, agent in ((machine.claude, 'claude-code'), (machine.agy, 'agy'), (machine.desktop, 'claude-desktop'),
                         (machine.app_entry, 'antigravity'), (machine.claude_bin / 'agy', 'agy')):
        assert entry.read_bytes() == machine.forwarder(agent)
        assert machine.state.owners[str(entry)] == [0, 0]
    # An agent could otherwise replace these: they are in folders its guard can write.
    immutable = (machine.claude, machine.agy, machine.claude_bin / 'agy')
    assert sorted(machine.state.immutable) == sorted(map(str, immutable))
    assert machine.agy_real.read_bytes() == AGY
    assert machine.desktop.with_name('claude-desktop.real').read_bytes() == b'ELF desktop'
    assert f'Exec={machine.app_entry} %U\n' in machine.menu.read_text()
    assert machine.state.enabled == machine.state.started == ['harness-guard-handoff.socket']
    assert machine.state.modules == ['vhost_vsock'] and machine.state.acl


def test_guarding_again_changes_nothing(machine):
    ok(machine.cli('guard', '--detected'))
    guarded = machine.snapshot()
    ok(machine.cli('guard', '--detected'))
    assert machine.snapshot() == guarded


def test_release_puts_everything_back(machine):
    before = machine.snapshot()
    for _ in range(2):  # install, remove, install, remove
        ok(machine.cli('guard', '--detected'))
        assert machine.snapshot() != before and machine.missing_execs() == []
        assert machine.state.diversions == {str(machine.desktop): f'{machine.desktop}.real'}
        ok(machine.cli('release', '--all'))
        assert machine.snapshot() == before
        assert receipts(machine) == []


def test_status_lists_what_the_receipt_recorded(machine):
    status, output = machine.cli('status')
    assert status == 1 and output.count('installed but not guarded') == len(AGENTS)
    ok(machine.cli('guard', '--detected'))
    assert ok(machine.cli('status')).count(': guarded since') == len(AGENTS)
    report = json.loads(ok(machine.cli('status', '--json')))
    assert report['package'] == '0.7.1'
    antigravity = {a['agent']: a for a in report['agents']}['antigravity']
    assert antigravity['guarded'] and antigravity['present'] and not antigravity['released']
    assert antigravity['items'][0] == {'kind': 'file', 'path': str(machine.app_entry),
                                       'text': 'replaced; was link to /opt/antigravity/antigravity'}


def test_a_release_by_name_is_remembered(machine):
    before = machine.snapshot()
    ok(machine.cli('guard', 'agy'))
    ok(machine.cli('release', 'agy'))
    ok(machine.cli('guard', '--detected'))
    assert 'agy' not in receipts(machine)
    assert 'agy: installed, released by you' in ok(machine.cli('status'))
    ok(machine.cli('release', '--all'))
    ok(machine.cli('guard', 'agy'))  # by name, it counts again
    assert not (machine.released / 'agy').exists()
    ok(machine.cli('release', '--all'))
    assert machine.snapshot() == before


def test_changes_made_while_guarded_survive_the_release(machine):
    """An update removed Claude's original version, the app's installer rewrote its menu
    entry, and agy updated itself in its private view."""
    ok(machine.cli('guard', '--detected'))
    (machine.versions / '2.1.291').unlink()
    machine.link(machine.claude_bin / 'claude', machine.versions / '2.1.300')
    machine.file(machine.menu, f'Exec={machine.app} %U\nVersion=2\n'.encode())
    machine.file(machine.agy_real, b'ELF agy v2', 0o755)
    ok(machine.cli('release', '--all'))
    assert os.readlink(machine.claude) == str(machine.versions / '2.1.300')
    assert b'Version=2' in machine.menu.read_bytes()
    assert machine.agy.read_bytes() == b'ELF agy v2'
    assert receipts(machine) == []


def test_release_never_follows_the_guards_link_to_its_own_file(machine):
    """The guard can point its version link at a file it wrote, which the released `claude`
    would then run unguarded."""
    ok(machine.cli('guard', '--detected'))
    for version in ('2.1.291', '2.1.300'):
        (machine.versions / version).unlink()
    machine.file(machine.versions / '2.1.301', b'ELF claude newer', 0o755)
    machine.file(machine.home / 'src/evil', b'#!/bin/sh\n', 0o755)
    machine.link(machine.claude_bin / 'claude', machine.home / 'src/evil')
    ok(machine.cli('release', 'claude-code'))
    assert os.readlink(machine.claude) == str(machine.versions / '2.1.301')


def test_a_foreign_diversion_is_refused(machine):
    """Desktop's launcher runs the diverted .real, so a diversion elsewhere (the old
    install.sh left .distrib) would leave the agent unable to start."""
    elsewhere = f'{machine.desktop}.distrib'
    machine.move(machine.desktop, elsewhere)
    machine.state.diversions[str(machine.desktop)] = elsewhere
    before = machine.snapshot()
    status, output = machine.cli('guard', 'claude-desktop')
    assert status == 1 and '.distrib, not' in output
    assert machine.snapshot() == before and receipts(machine) == []
    status, output = machine.cli('guard', '--detected')
    assert status == 1 and '.distrib, not' in output  # reported, not skipped
    assert receipts(machine) == ['agy', 'antigravity', 'claude-code']
    ok(machine.cli('release', '--all'))
    assert machine.snapshot() == before


def test_a_planted_symlink_is_refused(machine):
    """~/.local/state/claude is writable by Claude's guard; root must not write through it."""
    elsewhere = machine.root / 'elsewhere'
    elsewhere.mkdir()
    machine.link(machine.claude_bin, elsewhere)
    status, output = machine.cli('guard', 'agy')
    assert status == 1 and 'symlink; refusing' in output
    assert list(elsewhere.iterdir()) == []


def test_profiles_reload_after_every_guard_and_release(machine):
    """Which vendor paths the profiles attach to follows the receipts."""
    ok(machine.cli('guard', 'antigravity'))
    assert machine.reloads == [['antigravity']]
    ok(machine.cli('release', 'antigravity'))
    assert machine.reloads == [['antigravity'], []]


def test_every_exec_line_of_the_menu_entry_goes_through_the_forwarder(machine):
    machine.file(machine.menu, (f'[Desktop Entry]\nExec={machine.app}\n[Desktop Action new]\n'
                                f'Exec={machine.app} --new-window %F\nExec={machine.app}-other\n').encode())
    original = machine.menu.read_bytes()
    for _ in range(2):
        ok(machine.cli('guard', 'antigravity'))
        assert re.findall('Exec=.*', machine.menu.read_text()) == [
            f'Exec={machine.app_entry} %U', f'Exec={machine.app_entry} --new-window %F', f'Exec={machine.app}-other']
    ok(machine.cli('release', 'antigravity'))
    assert machine.menu.read_bytes() == original


def test_a_running_agent_is_neither_guarded_nor_released(machine):
    before = machine.snapshot()
    machine.running.append('agy-guard')
    status, output = machine.cli('guard', 'agy')
    assert status == 1 and 'quit Antigravity CLI (agy) first' in output
    assert machine.snapshot() == before
    machine.running.clear()
    ok(machine.cli('guard', 'agy'))
    machine.running.append('agy-guard')
    assert machine.cli('release', 'agy')[0] == 1
    assert receipts(machine) == ['agy']


def test_a_missing_home_folder_is_created_and_removed_again(machine):
    shutil.rmtree(machine.home / '.local/state')
    before = machine.snapshot()
    ok(machine.cli('guard', 'agy'))
    for folder in ('', 'agy', 'agy/guard-bin', 'claude', 'claude/guard-bin'):  # agents write these
        assert machine.state.owners[str((machine.home / '.local/state' / folder))] == [os.getuid(), os.getgid()]
    ok(machine.cli('release', 'agy'))
    assert machine.snapshot() == before
