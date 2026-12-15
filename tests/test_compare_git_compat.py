"""The script that measures the README's "Git compatibility" table covers what the README publishes.

The measurement itself needs two libraries the project does not depend on, so it runs only in the
integration lane. What every run checks is the link between the two files: each published row has a
case that measures it, and the script notices a README that disagrees with the measurements.
"""

from __future__ import annotations

import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

if TYPE_CHECKING:
    from types import ModuleType

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SCRIPT = PROJECT_ROOT / "scripts" / "compare_git_compat.py"
README = PROJECT_ROOT / "README.md"

pytestmark = pytest.mark.skipif(not SCRIPT.is_file(), reason="scripts/ is not part of the source distribution")


@pytest.fixture(scope="module")
def compare() -> ModuleType:
    """The script as a module."""
    spec = importlib.util.spec_from_file_location("compare_git_compat", SCRIPT)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # A dataclass with string annotations looks its module up while the class is being built.
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _published(compare: ModuleType) -> list[object]:
    """Measurements that agree with the README: its own rows, and one fixed answer for every other path."""
    words = _rows_by_path(compare)
    answers = {answer.value: answer for answer in compare.Answer}
    plain = (compare.Answer.NOT_IGNORED,) * 4
    measured: list[object] = []
    for case in compare.CASES:
        for path in case.paths:
            cells = words.get((case.rules, path))
            read = tuple(answers[_word(cell)] for cell in cells) if cells else plain
            measured.append(compare.Measurement(case.rules, path, *read))
    return measured


def _rows_by_path(compare: ModuleType) -> dict[tuple[tuple[str, ...], str], tuple[str, ...]]:
    rows = compare.readme_rows(README.read_text(encoding="utf-8"))
    return {(row.rules, path): row.cells for row in rows for path in row.paths}


def _word(cell: str) -> str:
    return cell.removeprefix(r"$\color{red}{\textsf{").removesuffix("}}$")


@pytest.mark.os_agnostic
def test_every_published_row_names_a_path(compare: ModuleType) -> None:
    rows = compare.readme_rows(README.read_text(encoding="utf-8"))

    assert len(rows) >= 20
    assert all(row.rules and row.paths and len(row.cells) == 4 for row in rows)


@pytest.mark.os_agnostic
def test_a_readme_that_agrees_with_the_measurements_is_current(compare: ModuleType) -> None:
    assert compare.stale_readme(README.read_text(encoding="utf-8"), _published(compare)) == []


@pytest.mark.os_agnostic
@pytest.mark.parametrize(
    ("published", "edited", "finding"),
    [
        ("on 34 cases (67 paths)", "on 33 cases (67 paths)", "the text does not say 'on 34 cases (67 paths)'"),
        ("| `[d/]` ", "| `[q/]` ", "[q/] on d/f: no case measures this row"),
        # The same word without the red markup: the cell no longer shows that it differs from git.
        (
            r"| `.venv/Lib/site-packages/m.py`       | ignored     | ignored     | ignored                             "
            r"| $\color{red}{\textsf{not ignored}}$ |",
            r"| `.venv/Lib/site-packages/m.py`       | ignored     | ignored     | ignored                             "
            r"| not ignored |",
            ".venv on .venv/Lib/site-packages/m.py: measured ignored, ignored, ignored, not ignored",
        ),
    ],
    ids=["count", "row-without-case", "cell-not-red"],
)
def test_a_readme_that_disagrees_is_reported(compare: ModuleType, published: str, edited: str, finding: str) -> None:
    text = README.read_text(encoding="utf-8")
    assert text.count(published) == 1

    assert compare.stale_readme(text.replace(published, edited), _published(compare)) == [finding]


@pytest.mark.os_agnostic
def test_a_readme_without_the_table_is_refused(compare: ModuleType) -> None:
    with pytest.raises(ValueError, match="no 'Git compatibility' table"):
        compare.readme_rows("### Git compatibility\n\nNo table here.\n\n### Speed\n\n| `a` | `b` |\n")


@pytest.mark.os_posix
@pytest.mark.local_only
@pytest.mark.integration
@pytest.mark.skipif(sys.platform == "win32", reason="the cases need file names Windows does not allow")
@pytest.mark.skipif(shutil.which("uv") is None, reason="uv installs the two other libraries for the script")
def test_the_published_table_matches_a_fresh_measurement() -> None:
    result = subprocess.run(
        ["uv", "run", str(SCRIPT), "--json"], capture_output=True, encoding="utf-8", timeout=300, check=False
    )

    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)["data"]
    assert len(data["measurements"]) == 67
    assert data["stale_readme"] == []
