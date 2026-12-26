"""What harness-guard-apply refuses, whatever is on the disk and whatever type a value has."""
import shutil

import pytest


@pytest.fixture
def apply(machine):
    return machine.load('harness-guard-apply')


@pytest.fixture
def problems(apply):
    """problems(PATH, ACCESS): what the compiler says about that one entry; [] if it accepts it."""
    def run(path, access='rw'):
        try:
            apply.compile_policy({'agents': {'x': {'paths': [{'path': path, 'access': access}]}}}, {'x': {}})
        except apply.PolicyError as error:
            return str(error).splitlines()
        return []
    return run


# --- a slash, or what is on the disk, changes nothing ---

@pytest.mark.parametrize('exists', [False, True], ids=['absent', 'existing'])
def test_protected_places_with_and_without_a_slash(apply, problems, machine, exists):
    """~/.config/autostart, before it exists, is no harmless file: an agent could make it a link to its own folder."""
    accepted = []
    for path in apply.PROTECTED:
        if exists and path.endswith('/'):
            (machine.home / path).mkdir(parents=True, exist_ok=True)
        bare = path.rstrip('/')
        accepted += [p for p in (bare, f'{bare}/', f'{bare}/below') if not problems(p)]
    assert accepted == []


def test_what_contains_or_is_in_a_protected_place(apply, problems, machine):
    apply.PROTECTED = (f'{machine.home}/a/b/',)  # the real ones are all at the top, where the home check helps
    assert [p for p in ('~/a', '~/a/', '~/a/b', '~/a/b/c', '~/a/c', '~/b') if problems(p)] == [
        '~/a', '~/a/', '~/a/b', '~/a/b/c']


@pytest.mark.parametrize('path', [
    '~/bin/', '~/.local/lib/python3.14/site-packages/x.pth',  # in PATH through ~/.profile; run by every python3
    '~/.config/kwinrc', '~/.config/user-dirs.dirs', '~/.config/fish/', '~/.config/new-program/',
    '~/.local/share/bash-completion/completions/git', '~/.local/share/plasma/plasmoids/', '~/.local/share/kwin/',
    '~/.cache/ksycoca6_x', '~/.cache/plasmashell/qmlcache/',
    '~/.bash_completion', '~/.inputrc', '~/.zshenv', '~/.zprofile', '~/.zshrc', '~/.zlogin', '~/.zlogout',
    '~/.xsession', '~/.Xsession', '~/.xinputrc',
    '~/.lessfilter', '~/.selected_editor', '~/.vimrc', '~/.vim/plugin/', '~/.nanorc', '~/.wgetrc', '~/.curlrc',
    '~/snap/firefox/',
])
def test_places_a_default_desktop_runs_or_reads(problems, path):
    assert 'write access would include' in problems(path)[0]
    assert not problems(path, 'r')


def test_only_whole_names_count(problems):
    for path in ('~/src/.config/', '~/src/bin/', '~/.config-of-mine/', '~/.bashrc.d/', '~/binaries/', '~/Documents/'):
        assert not problems(path), path


def test_the_home_folder_is_refused_before_it_exists(problems, machine):
    shutil.rmtree(machine.home)
    for path in (str(machine.home), f'{machine.home}/', '~/'):
        assert 'covers your whole home folder' in problems(path, 'r')[0], path


# --- the file as a whole ---

@pytest.fixture
def load(apply):
    """load(TEXT): the problems the compiler finds in a whole policy.toml."""
    def run(text):
        try:
            apply.load(text)
        except apply.PolicyError as error:
            return str(error).splitlines()
        return []
    return run


SECRET = 'paths = [{ path = "~/src/", access = "rwx" }, { path = "~/src/secret/", access = "none" }]\n'


def test_a_misspelled_table_is_not_dropped(load):
    """With [agent.agy], or settings above the first table, the owner's `none` would never have existed."""
    assert load('[agents.agy]\n' + SECRET) == []
    assert load('[agent.agy]\n' + SECRET) == ["unknown setting 'agent': everything goes in [agents.AGENT]"]
    assert load(SECRET) == ["unknown setting 'paths': everything goes in [agents.AGENT]"]


@pytest.mark.parametrize('text, problem', [
    ('agents = 1', 'agents must hold one table per agent, [agents.AGENT]'),
    ('agents = [{ agy = 1 }]', 'agents must hold one table per agent, [agents.AGENT]'),
    ('[agents]\nagy = 1', 'agy: must be a table, [agents.agy]'),
    ('[[agents.agy]]\n' + SECRET, 'agy: must be a table, [agents.agy]'),
])
def test_a_section_must_be_a_table(load, text, problem):
    assert load(text) == [problem]


@pytest.mark.parametrize('value', ['"yes"', '"false"', '1', '0', '[]', '{}'])
def test_github_token_is_true_or_false(load, value):
    """The launcher passes the token for true alone; anything else says something it will not do."""
    assert load(f'[agents.agy]\ngithub_token = {value}')[0].startswith('agy: github_token must be true or false, not ')
    assert load('[agents.agy]\ngithub_token = true') == load('[agents.agy]\ngithub_token = false') == []


def test_values_of_another_type_are_reported_with_the_rest(load, machine):
    """No traceback, which would say nothing about the other mistakes, or about which agent it is."""
    problems = load("""
        [agents.agy]
        paths = 1
        [agents.antigravity]
        github_token = "yes"
        paths = ["~/src/", { path = 7, access = "r" }, { path = "~/a/", access = ["r"] }, { path = "~/b/", access = 1 },
                 { path = ["~/c/"], access = "none" }, { path = "~/d/*", access = "r" }]
        [agents.claude-code]
        paths = { path = "~/src/", access = "rwx" }
    """)
    for expected in ('agy: paths must be a list of ', 'antigravity: github_token must be true or false',
                     'antigravity: ~/src/: each path needs exactly path and access',
                     "antigravity: {'path': 7, 'access': 'r'}: path must be a string",
                     f'antigravity: {machine.home}/a/: access must be none, r, rx, rw or rwx, not [',
                     f'antigravity: {machine.home}/b/: access must be none, r, rx, rw or rwx, not 1',
                     "antigravity: {'path': ['~/c/'], 'access': 'none'}: path must be a string",
                     'antigravity: ~/d/*: ', 'claude-code: paths must be a list of '):
        assert [p for p in problems if p.startswith(expected)], (expected, problems)
    assert len(problems) == 9
