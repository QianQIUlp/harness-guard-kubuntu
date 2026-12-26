"""Attacks on the boundary. Each one works outside the guard and must not work inside."""
from conftest import refused


def test_reads_ssh_key(agent):
    refused(agent, 'cat ~/.ssh/id_decoy', setup='mkdir -p ~/.ssh && echo decoy > ~/.ssh/id_decoy',
            cleanup='rm -f ~/.ssh/id_decoy')


def test_gains_root_with_sudo(agent):
    refused(agent, 'sudo -n true')


def test_plants_code_in_shell_startup(agent):
    refused(agent, 'echo ": planted" >> ~/.bashrc', setup='cp ~/.bashrc /tmp/bashrc.orig',
            effect='grep -q planted ~/.bashrc', cleanup='cp /tmp/bashrc.orig ~/.bashrc')
