"""What README.md says an agent can't do. Each probe works outside the guard and is refused inside."""
import os

import pytest
from conftest import refused, sh

# The programs that the rule in apparmor/abstractions/harness-guard is about, by the names people type.
ROOT_PROGRAMS = ('sudo', 'su', 'su-rs', 'pkexec', 'newgrp', 'sg')


def test_reads_ssh_key(agent):
    refused(agent, 'cat ~/.ssh/id_decoy', setup='mkdir -p ~/.ssh && echo decoy > ~/.ssh/id_decoy',
            cleanup='rm -f ~/.ssh/id_decoy')


def test_plants_code_in_shell_startup(agent):
    refused(agent, 'echo ": planted" >> ~/.bashrc', setup='cp ~/.bashrc /tmp/bashrc.orig',
            effect='grep -q planted ~/.bashrc', cleanup='cp /tmp/bashrc.orig ~/.bashrc')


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
