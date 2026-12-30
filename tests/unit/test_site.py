"""The website in site/ says what the repository does, in both languages, and loads nothing from elsewhere."""
import html
import importlib.util
import re
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
SITE = REPO / 'site'
BLOB = 'https://github.com/QianQIUlp/harness-guard-kubuntu/blob/main/'
PAGES = {'en': SITE / 'index.html', 'zh': SITE / 'zh/index.html'}


def tool():
    spec = importlib.util.spec_from_file_location('site_assets', REPO / 'tools/site-assets.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_policy_example_is_what_the_compiler_writes():
    assert SITE.joinpath('assets/policy.js').read_text() == tool().policy(), 'run tools/site-assets.py'


def test_the_list_of_tests_is_the_one_in_the_repository():
    assert SITE.joinpath('assets/tests.js').read_text() == tool().tests(), 'run tools/site-assets.py'


def test_the_languages_have_the_same_structure():
    # Tags with their ids and classes, in order: a section that only one page has shows up here.
    shape = {lang: [m for m in re.findall(r'<(?!wbr)(/?\w+)(?:[^>]*?\b(?:id|class)="([^"]*)")?', page.read_text())]
             for lang, page in PAGES.items()}
    assert shape['en'] == shape['zh']


def test_the_languages_show_the_same_commands_rules_and_links():
    def exact(page):
        text = re.sub(r'href="https://me\.qianqiulp\.com/(en/)?"|href="/(zh/)?"', '', page.read_text())
        return (re.findall(r'href="([^"]+)"', text), re.findall(r'<p class="cmd">(.*?)</p>', text, re.S),
                re.findall(r'<div class="in">.*?<pre>(.*?)</pre>', text, re.S),
                re.findall(r'<td>([\d.]+ .?s)</td>', text))
    assert exact(PAGES['en']) == exact(PAGES['zh'])


@pytest.mark.parametrize('page', [*PAGES.values(), SITE / '404.html'], ids=lambda p: str(p.relative_to(SITE)))
def test_a_page_is_complete_and_loads_only_its_own_files(page):
    text = page.read_text()
    used = re.findall(r'\bsrc="([^"]+)"', text) + re.findall(r'<link\b[^>]*?href="([^"]+)"', text)
    for path in used + re.findall(r'<a\b[^>]*?href="(/[^"]*)"', text):
        assert path.startswith('/'), path
        target = SITE / path[1:]
        assert (target / 'index.html' if path.endswith('/') else target).is_file(), path
    ids = re.findall(r'\bid="([^"]+)"', text)
    assert len(ids) == len(set(ids))
    named = re.findall(r'(?:href="#|aria-controls="|data-(?:copy|for|try)=")([^"]+)"', text)
    assert set(named) <= set(ids)
    # The content security policy in _headers would drop these.
    assert not re.search(r'\sstyle="|\son\w+="|<style|<script(?![^>]*\bsrc=)', text)


def test_a_link_into_the_repository_shows_what_its_text_says():
    links = re.findall(rf'(?:<code>([^<]*)</code> )?<a href="{BLOB}([^"#]+)(?:#([^"]+))?">(?:<code>)?([^<]*)',
                       PAGES['en'].read_text())
    assert links
    for rule, path, anchor, label in links:
        text = REPO.joinpath(path).read_text()
        if anchor.startswith('L'):
            line = text.splitlines()[int(anchor[1:]) - 1]
            assert (html.unescape(rule) or f'def {label}(') in line, f'{path}#{anchor}'
        elif anchor:
            heads = {re.sub(r'[^\w -]', '', h.lower()).replace(' ', '-') for h in re.findall(r'^#+ (.+)$', text, re.M)}
            assert anchor in heads, f'{path}#{anchor}'


def test_the_fonts_have_every_character_of_the_pages():
    ttlib = pytest.importorskip('fontTools.ttLib')
    pytest.importorskip('brotli')

    def has(name):
        return set(ttlib.TTFont(SITE / f'assets/fonts/{name}.woff2').getBestCmap())
    pages = ''.join(map(tool().text_of, (p.read_text() for p in PAGES.values())))
    latin = {ord(c) for c in pages if c.isprintable() and ord(c) < 0x2E80}
    assert latin <= has('sans'), 'run tools/site-assets.py'
    zh = PAGES['zh'].read_text()
    heads = {ord(c) for c in tool().text_of(''.join(re.findall(r'<h[12]\b.*?</h[12]>', zh, re.S))) if ord(c) >= 0x2E80}
    assert heads <= has('cjk-sans') | has('cjk-serif'), 'run tools/site-assets.py'
