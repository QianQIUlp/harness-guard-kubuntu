"""What the guards allow on purpose (docs/threat-model.md, "Accepted limits"), so the document can't
promise more, or less, than the guards do."""
import pytest
from conftest import python, sh


@pytest.mark.threat('A1')
def test_work_area_is_writable_and_executable(agent):
    result = agent.run('d=$(mktemp -d ~/src/.t.XXXX) && cp /usr/bin/true "$d/t" && "$d/t" && rm -r "$d"')
    assert result.returncode == 0, result.stderr


@pytest.mark.threat('A2')
def test_outgoing_connections_work(agent):
    connect = python("import socket; socket.create_connection(('github.com', 443), 10).close()")
    sh(connect)
    result = agent.run(connect)
    assert result.returncode == 0, result.stderr
