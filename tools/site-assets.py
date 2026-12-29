#!/usr/bin/env python3
"""Write the generated files of site/: tools/site-assets.py [--no-fonts]

  assets/policy.js     what the real compiler makes of every choice in the page's policy example
  assets/tests.js      the name, file and line of every kernel test
  assets/fonts/*       IBM Plex and Noto CJK, cut down to the characters the pages use

Run it after changing the page's text (the Chinese headlines above all) or the compiler. It needs
fonts-ibm-plex, fonts-noto-cjk, python3-fonttools and python3-brotli. The fonts' licence reserves
the name "Plex" for unchanged files, so these are renamed.
"""
import ast
import html
import io
import itertools
import json
import re
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SITE = REPO / 'site'
PATHS = ('~/src/', '~/src/production/', '~/src/client/secrets/')
LEVELS = ('none', 'r', 'rx', 'rw', 'rwx')
# The rule that keeps a folder above an exception where it is; the page explains it.
PIN = 'audit deny "/home/you/src/client/" w,'


def policy():
    """The text of policy.js: {lines, results: {"rwx,r,none": [line numbers] or an error}}."""
    sys.path.insert(0, str(REPO / 'tests/unit'))
    from conftest import Machine
    with tempfile.TemporaryDirectory() as root:
        machine = Machine(Path(root))
        machine.etc.joinpath('owner.toml').write_text('user = "you"\nuid = 1000\ngid = 1000\nhome = "/home/you"\n')
        compiler = machine.load('harness-guard-apply')
        lines, results = [], {}
        for choice in itertools.product(LEVELS, repeat=len(PATHS)):
            entries = [{'path': p, 'access': a} for p, a in zip(PATHS, choice, strict=True)]
            try:
                text = compiler.compile_policy({'agents': {'claude-code': {'paths': entries}}}, {'claude-code': {}})
            except compiler.PolicyError as error:
                results[','.join(choice)] = str(error).replace('claude-code: ', '')
                continue
            rules = [line.strip() for line in text['claude-code'].splitlines() if not line.startswith('#')]
            lines += [r for r in rules if r not in lines]
            results[','.join(choice)] = [lines.index(r) for r in rules]
    if PIN not in lines:
        sys.exit(f'the compiler no longer writes {PIN}; change it here and in the pages')
    body = json.dumps({'pin': PIN, 'lines': lines, 'results': results}, separators=(',', ':'))
    return f'/* Written by tools/site-assets.py with bin/harness-guard-apply. */\nwindow.POLICY = {body};\n'


def tests():
    """The text of tests.js: {base, list: [[file, line, name]]}."""
    found = [[f'{path.relative_to(REPO)}', node.lineno, node.name]
             for path in sorted(REPO.glob('tests/kernel/test_*.py'))
             for node in ast.parse(path.read_text()).body
             if isinstance(node, ast.FunctionDef) and node.name.startswith('test_')]
    base = 'https://github.com/QianQIUlp/harness-guard-kubuntu/blob/main/'
    body = json.dumps({'base': base, 'list': found}, separators=(',', ':'))
    return f'/* Written by tools/site-assets.py from tests/kernel. */\nwindow.TESTS = {body};\n'


def text_of(page):
    page = re.sub(r'<(script|style)\b.*?</\1>|<!--.*?-->', '', page, flags=re.S)
    return html.unescape(re.sub(r'<[^>]+>', '', page))


def fonts():
    from fontTools import subset
    from fontTools.ttLib import TTFont
    from fontTools.varLib import instancer

    pages = [p.read_text() for p in SITE.rglob('*.html')]
    used = set(''.join(text_of(p) for p in pages) + ''.join(re.findall(r'data-[\w-]+="([^"]*)"', ''.join(pages))))
    latin = {c for c in used if ord(c) < 0x2E80} | {chr(c) for c in range(0x20, 0x7F)}
    zh = (SITE / 'zh/index.html').read_text()
    heads = ''.join(re.findall(r'<h[12]\b.*?</h[12]>', re.sub(r'<em\b.*?</em>', '', zh, flags=re.S), re.S))
    phrases = ''.join(re.findall(r'<em\b.*?</em>', zh, re.S))
    heads, phrases = ({c for c in text_of(t) if ord(c) >= 0x2E80} for t in (heads, phrases))
    plex, noto = Path('/usr/share/fonts/truetype/ibm-plex'), Path('/usr/share/fonts/opentype/noto')
    jobs = [
        ('sans', plex / 'IBMPlexSansVar-Roman.ttf', latin),
        ('serif-italic', plex / 'IBMPlexSerif-Italic.ttf', latin),
        ('mono', plex / 'IBMPlexMono-Regular.ttf', latin),
        ('mono-medium', plex / 'IBMPlexMono-Medium.ttf', latin),
        ('cjk-sans', noto / 'NotoSansCJK-Bold.ttc', heads),
        ('cjk-serif', noto / 'NotoSerifCJK-Regular.ttc', phrases),
    ]
    for name, source, characters in jobs:
        options = subset.Options(flavor='woff2', drop_tables=['meta'], name_IDs=['*'], notdef_outline=True,
                                 layout_features=['kern', 'liga', 'mark', 'mkmk', 'ccmp', 'locl', 'tnum'])
        if source.suffix == '.ttc':  # face 2 is the simplified Chinese one
            font = TTFont(source, fontNumber=2)
            if 'SC' not in font['name'].getDebugName(1):
                sys.exit(f'{source}: face 2 is not the simplified Chinese one')
        else:
            font = TTFont(source)
        if 'fvar' in font:
            whole = io.BytesIO()  # the subsetter wants a font that has been written once
            instancer.instantiateVariableFont(font, {'wdth': None, 'wght': (400, 700)}).save(whole)
            whole.seek(0)
            font = TTFont(whole)
        subsetter = subset.Subsetter(options)
        subsetter.populate(unicodes=[ord(c) for c in characters if c.isprintable()])
        subsetter.subset(font)
        family = f'HG {name}'
        for record in list(font['name'].names):
            if record.nameID in (1, 3, 4, 6, 16, 18, 25):
                record.string = family.replace(' ', '-') if record.nameID in (3, 6, 25) else family
            elif record.nameID not in (0, 2, 5, 13, 14, 17):
                font['name'].removeNames(nameID=record.nameID)
        target = SITE / 'assets/fonts' / f'{name}.woff2'
        subset.save_font(font, target, options)
        print(f'{target.relative_to(REPO)}  {target.stat().st_size // 1024} KB')


if __name__ == '__main__':
    SITE.joinpath('assets/policy.js').write_text(policy())
    SITE.joinpath('assets/tests.js').write_text(tests())
    if '--no-fonts' not in sys.argv:
        fonts()
