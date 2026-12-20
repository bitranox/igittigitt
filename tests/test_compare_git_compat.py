"""The script that measures the README's "Git compatibility" table covers what the README publishes.

The measurement itself needs libraries the project does not depend on, and pathspec master needs
uv and the network, so it runs only in the integration lane. What every run checks is the link
between the two files: each published row has a case that measures it, every case has a row per
operating system, the script notices a README that disagrees with the measurements or holds a cell
that is no answer, and rewriting the table from measurements that agree with it changes nothing.
It also checks how the script talks to the worker that answers for pathspec master.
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
WORKER = PROJECT_ROOT / "scripts" / "pathspec_master_worker.py"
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
    """Measurements that agree with the README: its own rows, and one fixed answer for every other path.

    A cell that holds no answer yet (``not measured``) takes git's answer.
    """
    words = _rows_by_path(compare)
    answers = {answer.value: answer for answer in compare.Answer}
    plain = (compare.Answer.NOT_IGNORED,) * len(compare.HEADER[3:])
    measured: list[Any] = []
    for system in systems or compare.SYSTEMS:
        for case in compare.CASES:
            for path in case.paths:
                cells = words.get((case.rules, path, system))
                git = answers[_word(cells[0])] if cells else plain[0]
                read = tuple(answers.get(_word(cell), git) for cell in cells) if cells else plain
                measured.append(compare.Measurement(case.rules, path, system, *read))
    return measured


def _filled_readme(compare: ModuleType) -> str:
    """README.md with every cell that holds no answer yet filled in as ``_published`` reads it."""
    return compare.rewrite_readme(README.read_text(encoding="utf-8"), _published(compare))


def _rows_by_path(compare: ModuleType) -> dict[tuple[tuple[str, ...], str, str], tuple[str, ...]]:
    rows = compare.readme_rows(README.read_text(encoding="utf-8"))
    return {(row.rules, path, row.system): row.cells for row in rows for path in row.paths}


def _word(cell: str) -> str:
    return cell.removeprefix(r"$\color{red}{\textsf{").removesuffix("}}$")


@pytest.mark.os_agnostic
def test_every_published_row_names_a_path_and_a_system(compare: ModuleType) -> None:
    rows = compare.readme_rows(README.read_text(encoding="utf-8"))

    assert len(rows) >= 60
    assert all(row.rules and row.paths and row.system in compare.SYSTEMS and len(row.cells) == 5 for row in rows)
    assert [row.system for row in rows[:3]] == list(compare.SYSTEMS)


@pytest.mark.os_agnostic
def test_a_readme_that_agrees_with_the_measurements_is_current(compare: ModuleType) -> None:
    assert compare.stale_readme(_filled_readme(compare), _published(compare)) == []


@pytest.mark.os_agnostic
def test_the_published_cells_are_answers_or_wait_for_their_run(compare: ModuleType) -> None:
    rows = compare.readme_rows(README.read_text(encoding="utf-8"))

    assert {_word(cell) for row in rows for cell in row.cells} <= {answer.value for answer in compare.Answer} | {
        "not measured"
    }


@pytest.mark.os_agnostic
def test_a_cell_that_waits_for_another_system_s_run_is_reported(compare: ModuleType) -> None:
    text = _filled_readme(compare)
    lines = text.split("\n")
    index = next(i for i, line in enumerate(lines) if line.startswith("| `.venv`")) + 1  # its Windows row
    lines[index] = lines[index].replace(
        "| ignored                             | $", "| not measured                        | $"
    )

    findings = compare.stale_readme("\n".join(lines), _published(compare, ("Linux",)))

    assert findings == [
        ".venv on .venv/Lib/site-packages/m.py (Windows): pathspec master holds 'not measured', not an answer"
    ]


@pytest.mark.os_agnostic
def test_one_system_s_run_checks_only_its_own_rows(compare: ModuleType) -> None:
    text = _filled_readme(compare)
    windows_rows_wrong = [
        compare.Measurement(m.rules, m.path, m.system, *(compare.Answer.ERROR,) * len(compare.HEADER[3:]))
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
        (
            "[`2652cc4`](https://github.com/cpburnz/python-pathspec/commit/2652cc449c08370a395764594b46a78d5b4ad139)",
            "[`0000000`](https://github.com/cpburnz/python-pathspec/commit/0000000000000000000000000000000000000000)",
            "the text does not name pathspec master's commit 2652cc4",
        ),
        # The same word without the red markup: the cell no longer shows that it differs from git.
        (
            r"| `.venv/Lib/site-packages/m.py`       | Linux   | ignored     | ignored     "
            r"| ignored                             | ignored                             "
            r"| $\color{red}{\textsf{not ignored}}$ |",
            r"| `.venv/Lib/site-packages/m.py`       | Linux   | ignored     | ignored     "
            r"| ignored                             | ignored                             | not ignored |",
            ".venv on .venv/Lib/site-packages/m.py (Linux): measured ignored, ignored, ignored, ignored, not ignored",
        ),
    ],
    ids=["count", "row-without-case", "master-commit", "cell-not-red"],
)
def test_a_readme_that_disagrees_is_reported(compare: ModuleType, published: str, edited: str, finding: str) -> None:
    text = _filled_readme(compare)
    assert text.count(published) == 1

    assert compare.stale_readme(text.replace(published, edited), _published(compare, ("Linux",))) == [finding]


@pytest.mark.os_agnostic
def test_a_case_without_a_row_for_each_system_is_reported(compare: ModuleType) -> None:
    text = _filled_readme(compare)
    lines = text.split("\n")
    index = next(i for i, line in enumerate(lines) if line.startswith("| `.venv`"))
    del lines[index + 2]  # the macOS row of the first case

    findings = compare.stale_readme("\n".join(lines), _published(compare, ("Linux",)))

    assert findings == ["`.venv` on `.venv/Lib/site-packages/m.py`: rows for Linux, Windows, not Linux, Windows, macOS"]


@pytest.mark.os_agnostic
def test_rewriting_the_table_from_agreeing_measurements_changes_nothing(compare: ModuleType) -> None:
    published, filled = README.read_text(encoding="utf-8").split("\n"), _filled_readme(compare)

    assert compare.rewrite_readme(filled, _published(compare)) == filled
    # Only a line with a cell that waits for its run may change when the table is filled.
    assert len(filled.split("\n")) == len(published)
    assert [old for old, new in zip(published, filled.split("\n"), strict=True) if old != new] == [
        line for line in published if "| not measured " in line
    ]


@pytest.mark.os_agnostic
def test_rewriting_takes_the_answers_from_the_measurements(compare: ModuleType) -> None:
    text = README.read_text(encoding="utf-8")
    measured = [
        compare.Measurement(m.rules, m.path, m.system, m.git, m.git, m.git, m.git, compare.Answer.ERROR)
        if m.system == "macOS" and m.rules == (".venv",)
        else m
        for m in _published(compare)
    ]

    rewritten = compare.rewrite_readme(text, measured)

    assert compare.stale_readme(rewritten, measured) == []
    macos = next(row for row in compare.readme_rows(rewritten) if row.rules == (".venv",) and row.system == "macOS")
    assert macos.cells == ("ignored", "ignored", "ignored", "ignored", r"$\color{red}{\textsf{error}}$")


@pytest.mark.os_agnostic
def test_rewriting_without_a_system_is_refused(compare: ModuleType) -> None:
    with pytest.raises(ValueError, match="no measurements for macOS"):
        compare.rewrite_readme(README.read_text(encoding="utf-8"), _published(compare, ("Linux", "Windows")))


@pytest.mark.os_agnostic
def test_rewriting_refuses_a_row_whose_paths_answer_differently(compare: ModuleType) -> None:
    measured = [
        compare.Measurement(m.rules, m.path, m.system, *(compare.Answer.ERROR,) * len(compare.HEADER[3:]))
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


@pytest.mark.os_agnostic
def test_the_scripts_install_what_the_column_titles_name(compare: ModuleType) -> None:
    script, worker = SCRIPT.read_text(encoding="utf-8"), WORKER.read_text(encoding="utf-8")

    assert f'"pathspec=={compare.PATHSPEC_RELEASE}"' in script
    assert f'"gitignore_parser=={compare.GITIGNORE_PARSER_RELEASE}"' in script
    assert f"python-pathspec@{compare.PATHSPEC_MASTER}" in worker


def _run_worker_here(request: bytes) -> bytes:
    """Run the worker with this interpreter and the pathspec release installed beside it."""
    return subprocess.run([sys.executable, "-I", str(WORKER)], input=request, capture_output=True, check=True).stdout


def _pathspec_here(rules: list[str], path: str) -> str:
    """What the pathspec installed beside this interpreter answers, asked directly."""
    pathspec: Any = importlib.import_module("pathspec")
    try:
        return "ignored" if pathspec.GitIgnoreSpec.from_lines(rules).match_file(path) else "not ignored"
    except Exception:
        return "error"


needs_pathspec = pytest.mark.skipif(
    importlib.util.find_spec("pathspec") is None, reason="the worker imports pathspec, which the dev tools install"
)


@pytest.mark.os_agnostic
@needs_pathspec
def test_the_worker_answers_as_the_pathspec_it_imports(compare: ModuleType) -> None:
    pairs = [
        (["x/***/y"], "x/y"),
        (["[-c-a]"], "c"),
        (["build/"], "build/"),
        ([chr(0xC4) + ".txt"], chr(0xE4) + ".txt"),
    ]

    reply = compare.WorkerReply.from_json(_run_worker_here(json.dumps(pairs).encode("ascii")))

    assert [answer.value for answer in reply.answers] == [_pathspec_here(rules, path) for rules, path in pairs]
    assert reply.commit is None  # a release from an index, not a git checkout


@pytest.mark.os_agnostic
@needs_pathspec
def test_answers_from_another_pathspec_than_master_are_refused(compare: ModuleType) -> None:
    with pytest.raises(RuntimeError, match=f"from a release, not commit {compare.PATHSPEC_MASTER}"):
        compare.ask_pathspec_master([(("x/***/y",), "x/y")], run=_run_worker_here)


@pytest.mark.os_agnostic
def test_a_reply_that_leaves_pairs_unanswered_is_refused(compare: ModuleType) -> None:
    def one_answer(_request: bytes) -> bytes:
        return json.dumps({"commit": compare.PATHSPEC_MASTER, "version": "1.1.1", "answers": ["ignored"]}).encode()

    with pytest.raises(ValueError, match="answered 1 of 2 pairs"):
        compare.ask_pathspec_master([(("a",), "a"), (("b",), "b")], run=one_answer)


@pytest.mark.os_agnostic
def test_the_worker_refuses_a_request_that_is_not_pairs() -> None:
    result = subprocess.run(
        [sys.executable, "-I", str(WORKER)], input=b'[["a", "b"]]', capture_output=True, check=False
    )

    assert result.returncode == 2
    assert b"not a [rules, path] pair" in result.stderr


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


@pytest.mark.local_only
@pytest.mark.integration
@pytest.mark.skipif(shutil.which("uv") is None, reason="uv installs pathspec master for the worker")
def test_pathspec_master_answers_through_the_worker(compare: ModuleType) -> None:
    # x/***/y matches x/y in git; pathspec 1.1.1 says it does not, master says it does.
    assert compare.ask_pathspec_master([(("x/***/y",), "x/y")]) == {(("x/***/y",), "x/y"): compare.Answer.IGNORED}
