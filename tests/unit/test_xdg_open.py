"""bin/xdg-open: whether an argument is a URL or a file, and which portal call that becomes."""
import os

import pytest
from conftest import REPO, as_module

pytest.importorskip('gi', reason='python3-gi is not installed')


@pytest.fixture
def opened(tmp_path, monkeypatch):
    """opened(ARG) runs xdg-open in TMP_PATH with a bus that records the one call it gets:
    (exit status, method, URL or path of the descriptor passed, options)."""
    module = as_module('xdg-open', (REPO / 'bin/xdg-open').read_text())
    calls = []

    class Bus:
        def call_with_unix_fd_list_sync(self, name, path, interface, method, params, _type, _flags, _wait, fds):
            assert (name, path, interface) == ('org.freedesktop.portal.Desktop', '/org/freedesktop/portal/desktop',
                                               'org.freedesktop.portal.OpenURI')
            parent, target, options = params.unpack()
            if fds:
                assert (parent, target, fds.get_length()) == ('', 0, 1)
                target = os.readlink(f'/proc/self/fd/{fds.peek_fds()[0]}')
            calls.append((method, target, options))
    monkeypatch.setattr(module.Gio, 'bus_get_sync', lambda bus: Bus())
    monkeypatch.delenv('XDG_ACTIVATION_TOKEN', raising=False)
    monkeypatch.chdir(tmp_path)

    def run(*args):
        calls.clear()
        return module.main(list(args)), *(calls[0] if calls else ())
    return run


@pytest.mark.parametrize('url', ['https://example.com/a?b=c#d', 'mailto:someone@example.com', 'vscode://file/x',
                                 'notes:draft.md'])
def test_url(opened, url):
    assert opened(url) == (0, 'OpenURI', url, {})


def test_existing_file_wins_over_a_url(opened, tmp_path):
    (tmp_path / 'notes:draft.md').write_text('')
    assert opened('notes:draft.md') == (0, 'OpenFile', f'{tmp_path}/notes:draft.md', {})


def test_files_and_folders(opened, tmp_path):
    (tmp_path / 'a b').mkdir()
    (tmp_path / 'a b/100%25').write_text('')
    assert opened('a b/100%25') == (0, 'OpenFile', f'{tmp_path}/a b/100%25', {})
    assert opened(f'file://{tmp_path}/a%20b/100%2525') == (0, 'OpenFile', f'{tmp_path}/a b/100%25', {})
    assert opened('a b') == (0, 'OpenDirectory', f'{tmp_path}/a b', {})


def test_missing_file_is_an_error(opened, capsys):
    assert opened('missing.txt') == (2,)
    assert capsys.readouterr().err == 'xdg-open: missing.txt: No such file or directory\n'


@pytest.mark.parametrize('args', [(), ('a', 'b')])
def test_takes_one_argument(opened, args):
    assert opened(*args) == (1,)


def test_activation_token_is_passed_on(opened, monkeypatch):
    """So that the browser may take the focus on Wayland."""
    monkeypatch.setenv('XDG_ACTIVATION_TOKEN', 'token')
    assert opened('https://example.com') == (0, 'OpenURI', 'https://example.com', {'activation_token': 'token'})
