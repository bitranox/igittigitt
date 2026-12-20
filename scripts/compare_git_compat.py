# /// script
# requires-python = ">=3.10"
# dependencies = ["igittigitt", "pathspec==1.1.1", "gitignore_parser==0.1.13"]
#
# [tool.uv.sources]
# igittigitt = { path = "..", editable = true }
# ///
"""Measure the "Git compatibility" table of README.md against the real ``git check-ignore``.

Run it with ``uv run scripts/compare_git_compat.py``: uv installs this checkout of igittigitt and
the two other libraries at the versions the README names into an environment of their own. Every
case of ``CASES`` is laid out on disk, each path is put to git and to the three libraries, and the
answers are compared with the rows README.md publishes for the operating system the run is on.

The table has one row per case and operating system (Linux, Windows, macOS), and one run measures
only its own. ``--json`` writes a run's measurements; ``--write-readme`` takes the JSON of one run
on each operating system and rewrites the table's answers from them, keeping its cases.

git is run as ``git init`` leaves it on each system, so it ignores case on Windows and macOS: the
table shows what a user of that system gets.

Exit codes: 0 igittigitt answers like git and the README is current, 1 it does not or the README
is stale, 2 the comparison could not run.
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import re
import subprocess
import sys
import tempfile
from dataclasses import asdict, dataclass
from enum import Enum
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

import igittigitt

if TYPE_CHECKING:
    from collections.abc import Callable, Iterator, Sequence

README = Path(__file__).resolve().parent.parent / "README.md"
LIBRARIES = ("igittigitt", "pathspec", "gitignore_parser")
#: The operating systems of the table, in the order of its rows.
SYSTEMS = ("Linux", "Windows", "macOS")
_SYSTEM_OF_PLATFORM = {"linux": "Linux", "win32": "Windows", "darwin": "macOS"}
HEADER = ("Rules", "Path", "OS", "git", *LIBRARIES)
#: The header row and the separator row below it.
_HEADER_LINES = 2
EXIT_OK, EXIT_DIFFERS, EXIT_CANNOT_RUN = 0, 1, 2


class Answer(str, Enum):
    """What one tool says about one path, in the words of the README table."""

    IGNORED = "ignored"
    NOT_IGNORED = "not ignored"
    ERROR = "error"


@dataclass(frozen=True)
class Case:
    """One ``.gitignore``, the tree it applies to, and the paths asked about.

    Attributes:
        rules: The lines of the ``.gitignore``.
        files: Files to create; their parent directories are created too.
        asked: Paths to ask about when they are not simply ``files``.
        links: Symlinks to directories, as ``(name, target)``.
    """

    rules: tuple[str, ...]
    files: tuple[str, ...] = ()
    asked: tuple[str, ...] = ()
    links: tuple[tuple[str, str], ...] = ()

    @property
    def paths(self) -> tuple[str, ...]:
        return self.asked or self.files


@dataclass(frozen=True)
class Measurement:
    """The four answers for one path under one ``.gitignore`` on one operating system."""

    rules: tuple[str, ...]
    path: str
    system: str
    git: Answer
    igittigitt: Answer
    pathspec: Answer
    gitignore_parser: Answer

    @property
    def cells(self) -> tuple[Answer, ...]:
        """The answers in the order of the table's columns."""
        return (self.git, self.igittigitt, self.pathspec, self.gitignore_parser)

    @classmethod
    def from_json(cls, record: dict[str, object]) -> Measurement:
        """A measurement as ``--json`` wrote it.

        Raises:
            ValueError: The record is not one, or names an unknown system or answer.
        """
        rules, path, system = record.get("rules"), record.get("path"), record.get("system")
        if not isinstance(rules, list) or not isinstance(path, str) or system not in SYSTEMS:
            raise ValueError(f"not a measurement: {record!r}")
        answers = [Answer(str(record.get(name))) for name in ("git", *LIBRARIES)]
        return cls(tuple(str(rule) for rule in cast("list[object]", rules)), path, str(system), *answers)


@dataclass(frozen=True)
class ReadmeRow:
    """One row of the published table, with each cell as the README writes it.

    A row that leaves Rules and Path empty continues the case of the row above it.
    """

    rules: tuple[str, ...]
    paths: tuple[str, ...]
    system: str
    cells: tuple[str, ...]
    rules_cell: str
    path_cell: str


CASES = (
    Case((".venv",), (".venv/Lib/site-packages/m.py", "src/.venv/x.py", "a.py")),
    Case(("a***b",), ("a/x/b", "axxb", "a/b")),
    Case(("x/***/y",), ("x/y", "x/a/y", "x/a/b/y")),
    Case(("build/", "!build/keep.txt"), ("build/keep.txt", "build/o.o")),
    Case(("logs/*", "!logs/keep/", "logs/keep/*.tmp"), ("logs/a.log", "logs/keep/b.log", "logs/keep/c.tmp")),
    Case(("/a/", "!/a/b/"), ("a/b/c.txt", "a/d.txt")),
    Case(("*", "!*/", "!*.py"), ("x.py", "d/y.py", "d/z.txt", "t.txt")),
    Case(("build/",), ("build/o.o",), asked=("build",)),
    Case(("logs/",), ("logs",)),
    Case(("gone/",), asked=("gone",)),
    Case(("link/",), ("real/f",), asked=("link",), links=(("link", "real"),)),
    Case(("[d/]",), ("d/f", "x/d/f")),
    Case(("src/[!/]",), ("src/a", "src/ab")),
    Case(("lib/[a-c/]x",), ("lib/bx", "lib/dx")),
    Case(("[/]",), ("[/]",)),
    Case((r"[!\\]",), ("a",)),
    Case(("[-c-a]",), ("c",)),
    Case(("foo\\/",), ("foo/x",), asked=("foo", "foo/x")),
    Case(("foo//",), ("foo/x",), asked=("foo", "foo/x")),
    Case(("a[b",), ("a[b", "ab")),
    Case(("[c\\]",), ("[c]", "c")),
    Case(("*[f",), ("x[f",)),
    Case(("d/[e",), ("d/[e",)),
    Case(("[a-[",), ("[a-[", "a")),
    Case(("g*", "!g[h"), ("g[h", "gh")),
    Case(("[[:alpha:]]x",), ("ax", "1x")),
    Case(("[[:foo:]]",), ("f]", "[]", "f")),
    Case(("[[:word:]]",), ("a", "w]")),
    Case(("[![:foo:]]",), ("a]", "a")),
    Case((r"[^\[-[:alpha:]",), ("b", "a", "[")),
    Case(("//a",), ("a", "x/a")),
    Case(("a//b",), ("a/b",)),
    Case(("/",), ("a", "d/f"), asked=("a", "d", "d/f")),
    Case((r"**\/b",), ("b", "x/b")),
    # Upper and lower case: git ignores case where `git init` sets core.ignorecase (Windows,
    # macOS), and then folds only the letters A to Z.
    Case(("*.log",), ("A.LOG",)),
    Case(("[A]x",), ("ax",)),
    Case(("[AB]x",), ("bx",)),
    Case(("x[!A]",), ("xa",)),
    Case((r"\Ax",), ("ax",)),
    # Kept ASCII: the letters are A and a with a diaeresis.
    Case((chr(0xC4) + ".txt",), (chr(0xE4) + ".txt",)),
)


class _PathSpec(Protocol):
    def match_file(self, file: str) -> bool: ...


class _GitIgnoreSpec(Protocol):
    def from_lines(self, lines: Sequence[str]) -> _PathSpec: ...


class _ParseGitignore(Protocol):
    def __call__(self, full_path: str, base_dir: str) -> Callable[[str], bool]: ...


@dataclass(frozen=True)
class Competitors:
    """The entry points of the two other libraries.

    They are loaded by name, behind declared types: neither is a dependency of igittigitt, so a
    plain import would fail the type check and every test that loads this file.
    """

    git_ignore_spec: _GitIgnoreSpec
    parse_gitignore: _ParseGitignore


def load_competitors() -> Competitors:
    """Import pathspec and gitignore_parser.

    Raises:
        ModuleNotFoundError: One of them is not installed in this environment.
    """
    return Competitors(
        git_ignore_spec=cast("_GitIgnoreSpec", importlib.import_module("pathspec").GitIgnoreSpec),
        parse_gitignore=cast("_ParseGitignore", importlib.import_module("gitignore_parser").parse_gitignore),
    )


def current_system(platform: str = sys.platform) -> str:
    """The table's name for the operating system *platform* names.

    Raises:
        RuntimeError: The table has no rows for it.

    >>> current_system("linux"), current_system("win32"), current_system("darwin")
    ('Linux', 'Windows', 'macOS')
    """
    system = _SYSTEM_OF_PLATFORM.get(platform)
    if system is None:
        raise RuntimeError(f"the table has no rows for {platform}")
    return system


def _git_env() -> dict[str, str]:
    """The environment for git, without any setting of the user or the machine."""
    inherited = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    return inherited | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def _git_answer(root: Path, path: str) -> Answer:
    # One path per call: git check-ignore exits 1 when it ignores none of the paths it read.
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", "--stdin", "-z"],  # noqa: S607 - git is found on PATH: no absolute path names it on every OS
        cwd=root,
        env=_git_env(),
        input=path.encode(),
        capture_output=True,
        check=False,
    )
    if result.returncode not in (0, 1):
        raise RuntimeError(f"git check-ignore failed: {result.stderr.decode(errors='replace').strip()}")
    return Answer.IGNORED if result.stdout else Answer.NOT_IGNORED


def _answer(ask: Callable[[], bool]) -> Answer:
    # A library that raises on a rule or a path is a result of the comparison, whatever it raises.
    try:
        return Answer.IGNORED if ask() else Answer.NOT_IGNORED
    except Exception:
        return Answer.ERROR


def _lay_out(case: Case, root: Path) -> None:
    subprocess.run(
        ["git", "init", "-q"],  # noqa: S607 - git is found on PATH: no absolute path names it on every OS
        cwd=root,
        env=_git_env(),
        check=True,
    )
    (root / ".gitignore").write_text("\n".join(case.rules) + "\n", encoding="utf-8")
    for name in case.files:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("x", encoding="utf-8")
    for name, target in case.links:
        (root / name).symlink_to(target, target_is_directory=True)


def measure(case: Case, competitors: Competitors, system: str) -> Iterator[Measurement]:
    """Lay the case out in a temporary repository and ask all four tools about each path."""
    with tempfile.TemporaryDirectory() as tmp:
        # Resolved: the temporary directory sits behind a symlink on macOS (/var) and may be
        # written in short 8.3 form on Windows; a library must not be judged on that spelling.
        root = Path(tmp).resolve()
        _lay_out(case, root)
        rule_file = root / ".gitignore"

        def ask_igittigitt(path: str) -> bool:
            parser = igittigitt.IgnoreParser()
            parser.parse_rule_file(rule_file, base_dir=root)
            return parser.match(root / path)

        def ask_pathspec(path: str) -> bool:
            return competitors.git_ignore_spec.from_lines(case.rules).match_file(path)

        def ask_gitignore_parser(path: str) -> bool:
            return competitors.parse_gitignore(str(rule_file), base_dir=str(root))(str(root / path))

        for path in case.paths:
            yield Measurement(
                rules=case.rules,
                path=path,
                system=system,
                git=_git_answer(root, path),
                igittigitt=_answer(lambda path=path: ask_igittigitt(path)),
                pathspec=_answer(lambda path=path: ask_pathspec(path)),
                gitignore_parser=_answer(lambda path=path: ask_gitignore_parser(path)),
            )


def _table_lines(text: str) -> tuple[str, str, list[str]]:
    """The text before the table, after it, and the table's lines.

    Raises:
        ValueError: The section or its table is not there.
    """
    head, found, rest = text.partition("### Git compatibility\n")
    section, sep, tail = rest.partition("\n### ")
    lines = section.split("\n")
    start = next((index for index, line in enumerate(lines) if line.startswith("|")), None)
    if not found or start is None:
        raise ValueError("README.md has no 'Git compatibility' table")
    end = start
    while end < len(lines) and lines[end].startswith("|"):
        end += 1
    before = head + found + "\n".join(lines[:start]) + "\n"
    after = "\n" + "\n".join(lines[end:]) + sep + tail
    return before, after, lines[start:end]


def _split_row(line: str) -> list[str]:
    return [cell.strip() for cell in line.strip().strip("|").split("|")]


def readme_rows(text: str) -> list[ReadmeRow]:
    """Read the rows of the "Git compatibility" table.

    Raises:
        ValueError: The section or its table is not there, its header is not the expected one, or a
            row continues no case.
    """
    _, _, lines = _table_lines(text)
    if len(lines) <= _HEADER_LINES or tuple(_split_row(lines[0])) != HEADER:
        raise ValueError("README.md has no 'Git compatibility' table with the columns " + ", ".join(HEADER))
    rows: list[ReadmeRow] = []
    for line in lines[_HEADER_LINES:]:
        rules_cell, path_cell, system, *cells = _split_row(line)
        if not rules_cell:
            if not rows:
                raise ValueError(f"the first row of the table names no rules: {line}")
            rules_cell, path_cell = rows[-1].rules_cell, rows[-1].path_cell
        # The path cell may go on with a remark ("`build`, a directory on disk"), which can itself
        # hold code spans, so only the leading run of code spans names paths.
        named = re.match(r"`[^`]+`(?:, `[^`]+`)*", path_cell)
        rows.append(
            ReadmeRow(
                rules=tuple(re.findall(r"`([^`]+)`", rules_cell)),
                paths=tuple(re.findall(r"`([^`]+)`", named.group() if named else "")),
                system=system,
                cells=tuple(cells),
                rules_cell=rules_cell,
                path_cell=path_cell,
            )
        )
    return rows


def expected_cells(measured: Measurement) -> tuple[str, ...]:
    """The measurement as README cells: an answer that differs from git's is written in red."""
    return tuple(
        cell.value if cell is measured.git else rf"$\color{{red}}{{\textsf{{{cell.value}}}}}$"
        for cell in measured.cells
    )


def _counts(measurements: Sequence[Measurement]) -> str:
    """The cases and paths of one system's run, as the README's text states them."""
    one_system = [m for m in measurements if m.system == measurements[0].system] if measurements else []
    return f"on {len({m.rules for m in one_system})} cases ({len(one_system)} paths)"


def stale_readme(text: str, measurements: Sequence[Measurement]) -> list[str]:
    """Say where the published section disagrees with the measurements, one line per finding.

    Only the rows of the systems measured are compared; every case must have one row per system.
    """
    by_key = {(m.rules, m.path, m.system): m for m in measurements}
    measured_systems = {m.system for m in measurements}
    findings: list[str] = []
    counts = _counts(measurements)
    if counts not in text:
        findings.append(f"the text does not say '{counts}'")
    rows = readme_rows(text)
    for rules_cell, path_cell in dict.fromkeys((row.rules_cell, row.path_cell) for row in rows):
        systems = tuple(row.system for row in rows if (row.rules_cell, row.path_cell) == (rules_cell, path_cell))
        if systems != SYSTEMS:
            findings.append(f"{rules_cell} on {path_cell}: rows for {', '.join(systems)}, not {', '.join(SYSTEMS)}")
    for row in rows:
        if row.system not in measured_systems:
            continue
        for path in row.paths:
            name = f"{' then '.join(row.rules)} on {path} ({row.system})"
            measured = by_key.get((row.rules, path, row.system))
            if measured is None:
                findings.append(f"{name}: no case measures this row")
            elif row.cells != expected_cells(measured):
                findings.append(f"{name}: measured {', '.join(cell.value for cell in measured.cells)}")
    return findings


def _format_table(rows: Sequence[Sequence[str]]) -> list[str]:
    widths = [max(len(row[column]) for row in rows) for column in range(len(rows[0]))]
    lines = [
        "| " + " | ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True)) + " |" for row in rows
    ]
    lines.insert(1, "|" + "|".join("-" * (width + 2) for width in widths) + "|")
    return lines


def rewrite_readme(text: str, measurements: Sequence[Measurement]) -> str:
    """The README with the table's answers taken from *measurements*, one row per case and system.

    The cases stay those the README shows; the measurements must cover every system.

    Raises:
        ValueError: A system has no measurements, a row's case was not measured, or the paths of one
            row differ in their answers on one system.
    """
    missing = [system for system in SYSTEMS if system not in {m.system for m in measurements}]
    if missing:
        raise ValueError(f"no measurements for {', '.join(missing)}")
    by_key = {(m.rules, m.path, m.system): m for m in measurements}
    before, after, _ = _table_lines(text)
    table: list[tuple[str, ...]] = [HEADER]
    for case in dict.fromkeys((row.rules, row.paths, row.rules_cell, row.path_cell) for row in readme_rows(text)):
        rules, paths, rules_cell, path_cell = case
        for system in SYSTEMS:
            found = [by_key.get((rules, path, system)) for path in paths]
            if None in found:
                raise ValueError(f"{rules_cell} on {path_cell}: not measured on {system}")
            cells = {expected_cells(cast("Measurement", m)) for m in found}
            if len(cells) != 1:
                raise ValueError(f"{rules_cell} on {path_cell}: the paths differ on {system}")
            first = system == SYSTEMS[0]
            table.append((rules_cell if first else "", path_cell if first else "", system, *cells.pop()))
    return before + "\n".join(_format_table(table)) + after


def load_measurements(files: Sequence[Path]) -> list[Measurement]:
    """The measurements of ``--json`` runs, one file per system.

    Raises:
        ValueError: A file is no successful run, or two files are of the same system.
        OSError: A file cannot be read.
    """
    measurements: list[Measurement] = []
    for file in files:
        loaded: object = json.loads(file.read_text(encoding="utf-8"))
        envelope = cast("dict[str, object]", loaded) if isinstance(loaded, dict) else {}
        data = envelope.get("data")
        if not isinstance(data, dict) or envelope.get("ok") is not True:
            raise ValueError(f"{file}: not the JSON of a successful run")
        records = cast("dict[str, object]", data).get("measurements")
        if not isinstance(records, list):
            raise ValueError(f"{file}: no measurements")
        read = [Measurement.from_json(cast("dict[str, object]", record)) for record in cast("list[object]", records)]
        if any(m.system in {earlier.system for earlier in measurements} for m in read[:1]):
            raise ValueError(f"{file}: a second run on {read[0].system}")
        measurements.extend(read)
    return measurements


def _report(measurements: Sequence[Measurement], stale: Sequence[str]) -> str:
    lines = [f"{'rules':34} {'path':30} {'os':8} {'git':12} " + " ".join(f"{name:16}" for name in LIBRARIES)]
    lines += [
        f"{' | '.join(m.rules):34} {m.path:30} {m.system:8} {m.git.value:12} "
        + " ".join(f"{cell.value + ('' if cell is m.git else ' *'):16}" for cell in m.cells[1:])
        for m in measurements
    ]
    differs = sum(m.igittigitt is not m.git for m in measurements)
    lines += [
        "",
        "* differs from git",
        " ".join(f"{name} {version(name)}" for name in LIBRARIES),
        f"{len(measurements)} answers, igittigitt differs from git on {differs}",
        *(f"README.md is stale: {finding}" for finding in stale),
    ]
    return "\n".join(line.rstrip() for line in lines) + "\n"


def _envelope(measurements: Sequence[Measurement], stale: Sequence[str], error: str | None) -> str:
    data = {
        "versions": {name: version(name) for name in LIBRARIES} if error is None else {},
        "measurements": [asdict(m) for m in measurements],
        "stale_readme": list(stale),
        "error": error,
    }
    return json.dumps({"ok": error is None, "command": "compare", "data": data, "skipped": []}, indent=2) + "\n"


def _run(write_from: Sequence[Path]) -> tuple[list[Measurement], list[str]]:
    if write_from:
        measurements = load_measurements(write_from)
        README.write_text(rewrite_readme(README.read_text(encoding="utf-8"), measurements), encoding="utf-8")
    else:
        competitors = load_competitors()
        system = current_system()
        measurements = [m for case in CASES for m in measure(case, competitors, system)]
    try:
        stale = stale_readme(README.read_text(encoding="utf-8"), measurements)
    except ValueError as exc:
        # The measurements still count: a table that cannot be read is a stale README, and the
        # --json output of this run is what rewrites it.
        stale = [str(exc)]
    return measurements, stale


def main(argv: Sequence[str] | None = None) -> int:
    """Run the comparison, or rewrite the table from runs on each system, and print the result."""
    parser = argparse.ArgumentParser(description="Measure the README's git compatibility table against git.")
    parser.add_argument("--json", action="store_true", help="print one JSON object instead of the table")
    parser.add_argument(
        "--write-readme",
        nargs="+",
        type=Path,
        default=[],
        metavar="RUN_JSON",
        help="rewrite the table's answers from the --json output of one run on each of Linux, Windows and macOS",
    )
    args = parser.parse_args(argv)
    as_json = cast("bool", args.json)
    try:
        measurements, stale = _run(cast("list[Path]", args.write_readme))
    except (ImportError, OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        sys.stderr.write(f"cannot compare: {exc}\n")
        if as_json:
            sys.stdout.write(_envelope([], [], str(exc)))
        return EXIT_CANNOT_RUN
    sys.stdout.write(_envelope(measurements, stale, None) if as_json else _report(measurements, stale))
    return EXIT_DIFFERS if stale or any(m.igittigitt is not m.git for m in measurements) else EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
