"""Every relative link in the documentation leads to something, headings included."""
import re
import subprocess
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
PAGES = subprocess.run(['git', '-C', REPO, 'ls-files', '-co', '--exclude-standard', '*.md'], capture_output=True,
                       text=True, check=True).stdout.split() if (REPO / '.git').exists() else []


def anchors(page):
    """The names GitHub gives to the headings of a page."""
    text = re.sub(r'^```.*?^```', '', page.read_text(), flags=re.M | re.S)
    return {re.sub(r'[^\w\- ]', '', heading.lower()).strip().replace(' ', '-')
            for heading in re.findall(r'^#+ (.*)$', text, re.M)}


@pytest.mark.parametrize('page', PAGES)
def test_links(page):
    page = REPO / page
    text = re.sub(r'```.*?```|`[^`\n]*`(?!\])', '', page.read_text(), flags=re.S)
    for link in re.findall(r'\]\(([^)\s]+)\)', text):
        if re.match(r'\w+:', link):
            continue
        path, _, anchor = link.partition('#')
        target = page.parent / path if path else page
        assert target.exists(), f'{page.name}: {link}'
        if anchor:
            assert anchor in anchors(target), f'{page.name}: {link}'
