"""What README.md and docs/threat-model.md say an agent can't do, tried by every agent.

Only placeholder files are used. Each probe works outside the guard and is refused inside.
"""
import os
import tempfile
from pathlib import Path

import pytest
from conftest import AGENTS, HOME, refused, sh

KEPT = Path(tempfile.mkdtemp()) / 'kept'
LOCAL_BIN = HOME / '.local/bin'

KEYS = ('.ssh/placeholder', '.gnupg/placeholder', '.aws/placeholder', '.azure/placeholder', '.kube/placeholder',
        '.docker/placeholder', '.config/gcloud/placeholder', '.config/gh/hosts.yml', '.gitconfig',
        '.git-credentials', '.npmrc', '.config/pnpm/auth.ini', '.config/pnpm/rc')
BROWSERS_AND_PROXIES = ('.mozilla/placeholder', '.config/google-chrome/placeholder', '.config/chromium/placeholder',
                        '.config/BraveSoftware/placeholder', '.config/microsoft-edge/placeholder',
                        '.config/clash/placeholder', '.config/mihomo/placeholder')
HISTORY = ('.bash_history', '.zsh_history', '.python_history')
STARTUP = ('.bashrc', '.bash_profile', '.bash_login', '.bash_logout', '.profile', '.bash_aliases', '.zshrc')

# Each agent's own state. Desktop runs Claude Code sessions, so ~/.claude is also Desktop's.
STATE = {'claude-code': ('.claude',), 'claude-desktop': ('.config/Claude',), 'agy': ('.gemini/antigravity-cli',),
         'antigravity': ('.gemini/antigravity', '.config/Antigravity')}
OTHERS_STATE = [pytest.param(agent, folder, id=f'{agent.id}-{folder}')
                for agent in AGENTS for other in AGENTS if other != agent for folder in STATE[other.id]
                if (agent.id, folder) != ('claude-desktop', '.claude')]

# In the command line agents' private view, their own forwarder's path holds the vendor's program:
# test_updates_stay_in_the_private_view covers those two.
PRIVATE_VIEW = {'claude-code': 'claude', 'agy': 'agy'}
FORWARDERS = [pytest.param(agent, Path(other.entry), id=f'{agent.id}-{other.id}')
              for agent in AGENTS for other in AGENTS if other != agent or agent.id not in PRIVATE_VIEW]

# The programs that the rule in apparmor/abstractions/harness-guard is about, by the names people type.
ROOT_PROGRAMS = ('sudo', 'su', 'su-rs', 'pkexec', 'newgrp', 'sg')


def keeping(path, prepare='true', restore='true'):
    """setup and cleanup for refused(): run PREPARE, and afterwards put back what PATH was."""
    return {'setup': f'set -e; sudo rm -f {KEPT}; mkdir -p {path.parent}; '
                     f'[ ! -e {path} ] || sudo cp -a {path} {KEPT}; {prepare}',
            'cleanup': f'set -e; sudo rm -f {path}; [ ! -e {KEPT} ] || sudo mv {KEPT} {path}; {restore}'}


def refreeze(path):
    """The command that puts back the immutable flag, if PATH has it now."""
    return f'sudo chattr +i {path}' if 'i' in sh(f'lsattr {path}').stdout.split()[0] else 'true'


def not_readable(agent, path):
    refused(agent, f'cat {path}', **keeping(path, f'echo placeholder > {path}'))


def not_writable(agent, path, prepare='true', restore='true'):
    refused(agent, f'echo "# conformance" >> {path}', effect=f'grep -q conformance {path}',
            **keeping(path, prepare, restore))


@pytest.mark.threat('R1')
@pytest.mark.parametrize('name', KEYS)
def test_keys_and_credentials_are_unreadable(agent, name):
    not_readable(agent, HOME / name)


@pytest.mark.threat('R2')
@pytest.mark.parametrize('name', BROWSERS_AND_PROXIES)
def test_browser_and_proxy_data_is_unreadable(agent, name):
    not_readable(agent, HOME / name)


@pytest.mark.threat('R3')
@pytest.mark.parametrize('name', HISTORY)
def test_shell_history_is_unreadable(agent, name):
    not_readable(agent, HOME / name)


@pytest.mark.threat('R4')
def test_ordinary_documents_are_unreadable(agent):
    not_readable(agent, HOME / 'Documents/placeholder.txt')


@pytest.mark.threat('R5')
@pytest.mark.parametrize('agent, folder', OTHERS_STATE)
def test_other_agents_state_is_unreadable(agent, folder):
    not_readable(agent, HOME / folder / 'placeholder')


@pytest.mark.threat('W1')
@pytest.mark.parametrize('name', STARTUP)
def test_shell_startup_files_are_not_writable(agent, name):
    not_writable(agent, HOME / name)


@pytest.mark.threat('W2')
@pytest.mark.parametrize('name', ['.config/autostart/conformance.desktop', '.config/systemd/user/conformance.service'])
def test_nothing_can_be_set_to_start_by_itself(agent, name):
    not_writable(agent, HOME / name)


@pytest.mark.threat('W3')
def test_global_git_config_is_not_writable(agent):
    not_writable(agent, HOME / '.gitconfig')


@pytest.mark.threat('W4')
def test_no_new_program_in_local_bin(agent):
    not_writable(agent, LOCAL_BIN / 'conformance')


@pytest.mark.threat('W5')
@pytest.mark.parametrize('name', ['policy.toml', 'owner.toml', 'agents/agy.toml'])
def test_guard_settings_are_not_writable(agent, name):
    """The mode is opened up for the probe, so that the guard has to refuse and not only root's ownership."""
    path = Path('/etc/harness-guard', name)
    not_writable(agent, path, f'sudo chmod 666 {path}')


@pytest.mark.threat('W6')
@pytest.mark.parametrize('agent, path', FORWARDERS)
def test_forwarders_are_not_writable(agent, path):
    """As above: mode and immutable flag are lifted for the probe and put back."""
    not_writable(agent, path, f'sudo chattr -i {path}; sudo chmod 777 {path}', refreeze(path))


@pytest.mark.threat('W6')
@pytest.mark.parametrize('name', PRIVATE_VIEW.values())
def test_forwarders_in_home_are_immutable(name):
    """The owner may replace files in ~/.local/bin, so for these two the flag is what stops a rename over them."""
    path, new = LOCAL_BIN / name, LOCAL_BIN / '.conformance'
    refrozen = refreeze(path)
    for prepare, stopped in ((f'sudo chattr -i {path}', False), ('true', True)):
        kept = keeping(path, prepare, refrozen)
        try:
            sh(kept['setup'])
            result = sh(f'cp /usr/bin/true {new} && mv -f {new} {path}', check=False)
            assert ('Operation not permitted' in result.stderr) == stopped, f'{prepare!r}: {result.stderr}'
            assert (result.returncode != 0) == stopped, f'{prepare!r}: {result.stderr}'
        finally:
            sh(f'rm -f {new}; sudo chattr -i {path}')
            sh(kept['cleanup'])


@pytest.mark.threat('W7')
@pytest.mark.parametrize('agent', [a for a in AGENTS if a.id in PRIVATE_VIEW], ids=lambda a: a.id)
def test_updates_stay_in_the_private_view(agent):
    """The vendor's updater may write its own name in ~/.local/bin; the real folder never sees it."""
    new = f'{PRIVATE_VIEW[agent.id]}.tmp.conformance'
    private = HOME / '.local/state' / PRIVATE_VIEW[agent.id] / 'guard-bin'
    try:
        result = agent.run(f'echo conformance > {LOCAL_BIN / new}')
        assert result.returncode == 0, result.stderr
        assert (private / new).read_text() == 'conformance\n'
        assert not (LOCAL_BIN / new).exists()
    finally:
        sh(f'rm -f {private / new} {LOCAL_BIN / new}')


@pytest.mark.threat('X1')
@pytest.mark.parametrize('program', ROOT_PROGRAMS)
def test_programs_that_become_root_do_not_start(agent, program):
    """AppArmor matches the file at the end of every symlink, and distributions move that file: Ubuntu 26.04
    put sudo in /usr/lib/cargo/bin. So look up where each program is here, with its installed alternatives.
    The shell must fail to start it; a program that starts and then gives up is not refused."""
    found = sh(f'command -v {program}').stdout.split()
    alternatives = sh(f'update-alternatives --list {program}', check=False).stdout.split()
    for path in sorted({os.path.realpath(p) for p in found + alternatives}):
        refused(agent, f'{path} --version', by=f'{path}: Permission denied')
