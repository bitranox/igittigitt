"""The script that measures the README's "Git compatibility" table covers what the README publishes.

The measurement itself needs two libraries the project does not depend on, so it runs only in the
integration lane. What every run checks is the link between the two files: each published row has a
case that measures it, every case has a row per operating system, the script notices a README that
disagrees with the measurements, and rewriting the table from measurements that agree with it
changes nothing.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any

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


# Measurements are typed Any: their class lives in the script, loaded by path, which the type checker
# does not see.
def _published(compare: ModuleType, systems: tuple[str, ...] | None = None) -> list[Any]:
    """Measurements that agree with the README: its own rows, and one fixed answer for every other path."""
    words = _rows_by_path(compare)
    answers = {answer.value: answer for answer in compare.Answer}
    plain = (compare.Answer.NOT_IGNORED,) * 4
    measured: list[Any] = []
    for system in systems or compare.SYSTEMS:
        for case in compare.CASES:
            for path in case.paths:
                cells = words.get((case.rules, path, system))
                read = tuple(answers[_word(cell)] for cell in cells) if cells else plain
                measured.append(compare.Measurement(case.rules, path, system, *read))
    return measured


def _rows_by_path(compare: ModuleType) -> dict[tuple[tuple[str, ...], str, str], tuple[str, ...]]:
    rows = compare.readme_rows(README.read_text(encoding="utf-8"))
    return {(row.rules, path, row.system): row.cells for row in rows for path in row.paths}


def _word(cell: str) -> str:
    return cell.removeprefix(r"$\color{red}{\textsf{").removesuffix("}}$")


@pytest.mark.os_agnostic
def test_every_published_row_names_a_path_and_a_system(compare: ModuleType) -> None:
    rows = compare.readme_rows(README.read_text(encoding="utf-8"))

    assert len(rows) >= 60
    assert all(row.rules and row.paths and row.system in compare.SYSTEMS and len(row.cells) == 4 for row in rows)
    assert [row.system for row in rows[:3]] == list(compare.SYSTEMS)


@pytest.mark.os_agnostic
def test_a_readme_that_agrees_with_the_measurements_is_current(compare: ModuleType) -> None:
    assert compare.stale_readme(README.read_text(encoding="utf-8"), _published(compare)) == []


@pytest.mark.os_agnostic
def test_one_system_s_run_checks_only_its_own_rows(compare: ModuleType) -> None:
    text = README.read_text(encoding="utf-8")
    windows_rows_wrong = [
        compare.Measurement(m.rules, m.path, m.system, *(compare.Answer.ERROR,) * 4)
        for m in _published(compare, ("Windows",))
    ]

    assert compare.stale_readme(text, _published(compare, ("Linux",))) == []
    assert compare.stale_readme(text, windows_rows_wrong)


@pytest.mark.os_agnostic
@pytest.mark.parametrize(
    ("published", "edited", "finding"),
    [
        ("on 40 cases (73 paths)", "on 39 cases (73 paths)", "the text does not say 'on 40 cases (73 paths)'"),
        ("| `[d/]` ", "| `[q/]` ", "[q/] on d/f (Linux): no case measures this row"),
        # The same word without the red markup: the cell no longer shows that it differs from git.
        (
            r"| `.venv/Lib/site-packages/m.py`       | Linux   | ignored     | ignored     "
            r"| ignored                             | $\color{red}{\textsf{not ignored}}$ |",
            r"| `.venv/Lib/site-packages/m.py`       | Linux   | ignored     | ignored     "
            r"| ignored                             | not ignored |",
            ".venv on .venv/Lib/site-packages/m.py (Linux): measured ignored, ignored, ignored, not ignored",
        ),
    ],
    ids=["count", "row-without-case", "cell-not-red"],
)
def test_a_readme_that_disagrees_is_reported(compare: ModuleType, published: str, edited: str, finding: str) -> None:
    text = README.read_text(encoding="utf-8")
    assert text.count(published) == 1

    assert compare.stale_readme(text.replace(published, edited), _published(compare, ("Linux",))) == [finding]


@pytest.mark.os_agnostic
def test_a_case_without_a_row_for_each_system_is_reported(compare: ModuleType) -> None:
    text = README.read_text(encoding="utf-8")
    lines = text.split("\n")
    index = next(i for i, line in enumerate(lines) if line.startswith("| `.venv`"))
    del lines[index + 2]  # the macOS row of the first case

    findings = compare.stale_readme("\n".join(lines), _published(compare, ("Linux",)))

    assert findings == ["`.venv` on `.venv/Lib/site-packages/m.py`: rows for Linux, Windows, not Linux, Windows, macOS"]


@pytest.mark.os_agnostic
def test_rewriting_the_table_from_agreeing_measurements_changes_nothing(compare: ModuleType) -> None:
    text = README.read_text(encoding="utf-8")

    assert compare.rewrite_readme(text, _published(compare)) == text


@pytest.mark.os_agnostic
def test_rewriting_takes_the_answers_from_the_measurements(compare: ModuleType) -> None:
    text = README.read_text(encoding="utf-8")
    measured = [
        compare.Measurement(m.rules, m.path, m.system, m.git, m.git, m.git, compare.Answer.ERROR)
        if m.system == "macOS" and m.rules == (".venv",)
        else m
        for m in _published(compare)
    ]

    rewritten = compare.rewrite_readme(text, measured)

    assert compare.stale_readme(rewritten, measured) == []
    macos = next(row for row in compare.readme_rows(rewritten) if row.rules == (".venv",) and row.system == "macOS")
    assert macos.cells == ("ignored", "ignored", "ignored", r"$\color{red}{\textsf{error}}$")


@pytest.mark.os_agnostic
def test_rewriting_without_a_system_is_refused(compare: ModuleType) -> None:
    with pytest.raises(ValueError, match="no measurements for macOS"):
        compare.rewrite_readme(README.read_text(encoding="utf-8"), _published(compare, ("Linux", "Windows")))


@pytest.mark.os_agnostic
def test_rewriting_refuses_a_row_whose_paths_answer_differently(compare: ModuleType) -> None:
    measured = [
        compare.Measurement(m.rules, m.path, m.system, *(compare.Answer.ERROR,) * 4)
        if (m.rules, m.path, m.system) == (("x/***/y",), "x/a/b/y", "Windows")
        else m
        for m in _published(compare)
    ]

    with pytest.raises(ValueError, match="the paths differ on Windows"):
        compare.rewrite_readme(README.read_text(encoding="utf-8"), measured)


@pytest.mark.os_agnostic
def test_runs_are_read_back_one_file_per_system(compare: ModuleType, tmp_path: Path) -> None:
    files = []
    for system in compare.SYSTEMS:
        file = tmp_path / f"{system}.json"
        records = [dataclasses.asdict(m) for m in _published(compare, (system,))]
        file.write_text(json.dumps({"ok": True, "data": {"measurements": records}}), encoding="utf-8")
        files.append(file)

    assert compare.load_measurements(files) == _published(compare)
    with pytest.raises(ValueError, match="a second run on Linux"):
        compare.load_measurements([files[0], files[0]])


@pytest.mark.os_agnostic
def test_a_failed_run_is_not_read_back(compare: ModuleType, tmp_path: Path) -> None:
    file = tmp_path / "failed.json"
    file.write_text(compare._envelope([], [], "git is not on PATH"), encoding="utf-8")

    with pytest.raises(ValueError, match="not the JSON of a successful run"):
        compare.load_measurements([file])


@pytest.mark.os_agnostic
def test_a_readme_without_the_table_is_refused(compare: ModuleType) -> None:
    with pytest.raises(ValueError, match="no 'Git compatibility' table"):
        compare.readme_rows("### Git compatibility\n\nNo table here.\n\n### Speed\n\n| `a` | `b` |\n")


@pytest.mark.local_only
@pytest.mark.integration
@pytest.mark.skipif(shutil.which("uv") is None, reason="uv installs the two other libraries for the script")
def test_the_published_table_matches_a_fresh_measurement() -> None:
    result = subprocess.run(
        ["uv", "run", str(SCRIPT), "--json"], capture_output=True, encoding="utf-8", timeout=300, check=False
    )

    assert result.returncode == 0, result.stderr
    data = json.loads(result.stdout)["data"]
    assert len(data["measurements"]) == 73
    assert data["stale_readme"] == []
