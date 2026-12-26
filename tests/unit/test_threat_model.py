"""docs/threat-model.md may only claim what a test shows, so its table and the `threat` markers in
tests/kernel must name each other."""
import ast
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
STATUSES = ('tested', 'by configuration, not tested', 'accepted')


def rows():
    """{ID: (status, names of the tests)} from the table."""
    found = {}
    for line in (REPO / 'docs/threat-model.md').read_text().splitlines():
        if re.match(r'\| [A-Z]\d+ \|', line):
            name, _, _, tests, status = (cell.strip() for cell in line.strip('|').split('|'))
            assert name not in found, f'{name} has two rows'
            found[name] = status, set(re.findall(r'`(\w+)`', tests))
    return found


def marked():
    """{ID: names of the tests marked threat(ID)}. Read and not imported: tests/kernel refuses to load
    anywhere but on a disposable machine."""
    found = {}
    for path in (REPO / 'tests/kernel').glob('test_*.py'):
        for node in ast.parse(path.read_text()).body:
            for decorator in getattr(node, 'decorator_list', ()):
                if isinstance(decorator, ast.Call) and ast.unparse(decorator.func) == 'pytest.mark.threat':
                    found.setdefault(decorator.args[0].value, set()).add(node.name)
    return found


def test_rows_claim_exactly_the_tests_they_have():
    tests = marked()
    for name, (status, named) in rows().items():
        assert status in STATUSES, f'{name}: unknown status {status!r}'
        assert named == tests.get(name, set()), f'{name} does not name the tests that are marked with it'
        if status != 'accepted':
            assert bool(named) == (status == 'tested'), f'{name} says {status!r}, but its tests are {named or "none"}'


def test_marked_tests_have_a_row():
    assert set(marked()) <= set(rows())
