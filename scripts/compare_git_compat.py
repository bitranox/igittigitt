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
case of ``CASES`` is laid out on disk, each path is put to git and to the libraries, and the
answers are compared with the rows README.md publishes for the operating system the run is on.

The table also has a column for pathspec at an unreleased commit of its master branch. One
environment holds one pathspec, so ``pathspec_master_worker.py`` answers for that column in a
second process: uv installs the commit its header pins, which needs network access on the first
run. The worker reports the commit it imported, and the run stops unless it is ``PATHSPEC_MASTER``.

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
import shutil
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
    from collections.abc import Callable, Iterator, Mapping, Sequence

SCRIPTS = Path(__file__).resolve().parent
README = SCRIPTS.parent / "README.md"
#: The releases this script's header pins; the README's column titles name them.
PATHSPEC_RELEASE, GITIGNORE_PARSER_RELEASE = "1.1.1", "0.1.13"
#: The pathspec commit the header of ``pathspec_master_worker.py`` pins.
PATHSPEC_MASTER = "2652cc449c08370a395764594b46a78d5b4ad139"
#: Seconds the worker may take; its first run clones and builds pathspec.
WORKER_TIMEOUT = 600
#: The libraries as fields of ``Measurement``, in the order of the table's columns.
LIBRARIES = ("igittigitt", "pathspec", "pathspec_master", "gitignore_parser")
#: The titles of the libraries' columns.
TITLES = (
    "igittigitt",
    f"pathspec {PATHSPEC_RELEASE}",
    "pathspec master",
    f"gitignore_parser {GITIGNORE_PARSER_RELEASE}",
)
#: The operating systems of the table, in the order of its rows.
SYSTEMS = ("Linux", "Windows", "macOS")
_SYSTEM_OF_PLATFORM = {"linux": "Linux", "win32": "Windows", "darwin": "macOS"}
HEADER = ("Rules", "Path", "OS", "git", *TITLES)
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


#: One path under one ``.gitignore``: the rules and the path.
Pair = tuple[tuple[str, ...], str]


@dataclass(frozen=True)
class Measurement:
    """The answers of git and each library for one path under one ``.gitignore`` on one system."""

    rules: tuple[str, ...]
    path: str
    system: str
    git: Answer
    igittigitt: Answer
    pathspec: Answer
    pathspec_master: Answer
    gitignore_parser: Answer

    @property
    def cells(self) -> tuple[Answer, ...]:
        """The answers in the order of the table's columns."""
        return (self.git, self.igittigitt, self.pathspec, self.pathspec_master, self.gitignore_parser)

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
        RuntimeError: One of them is not the release the table's column title names.
    """
    for name, pinned in (("pathspec", PATHSPEC_RELEASE), ("gitignore_parser", GITIGNORE_PARSER_RELEASE)):
        if version(name) != pinned:
            raise RuntimeError(f"{name} {version(name)} is installed, the table names {pinned}")
    return Competitors(
        git_ignore_spec=cast("_GitIgnoreSpec", importlib.import_module("pathspec").GitIgnoreSpec),
        parse_gitignore=cast("_ParseGitignore", importlib.import_module("gitignore_parser").parse_gitignore),
    )


@dataclass(frozen=True)
class WorkerReply:
    """What ``pathspec_master_worker.py`` printed.

    Attributes:
        commit: The git commit of the pathspec it imported, None for a release from an index.
        version: pathspec's own version string, which master shares with the release before it.
        answers: One answer per pair of the request, in its order.
    """

    commit: str | None
    version: str
    answers: tuple[Answer, ...]

    @classmethod
    def from_json(cls, raw: bytes) -> WorkerReply:
        """The reply as the worker printed it.

        Raises:
            ValueError: It is not the worker's JSON object, or names an unknown answer.
        """
        loaded: object = json.loads(raw)
        reply = cast("dict[str, object]", loaded) if isinstance(loaded, dict) else {}
        commit, worker_version, answers = reply.get("commit"), reply.get("version"), reply.get("answers")
        if (
            not isinstance(answers, list)
            or not isinstance(worker_version, str)
            or not isinstance(commit, (str, type(None)))
        ):
            raise ValueError(f"not the reply of pathspec_master_worker.py: {raw[:200]!r}")
        return cls(commit, worker_version, tuple(Answer(str(word)) for word in cast("list[object]", answers)))


def run_worker_in_uv(request: bytes) -> bytes:
    """Run ``pathspec_master_worker.py`` with uv, which installs the pathspec commit its header pins.

    Raises:
        RuntimeError: uv is not on PATH, or the worker failed or did not finish in time.
    """
    if shutil.which("uv") is None:
        raise RuntimeError("uv is not on PATH: it installs pathspec master for the table's column")
    # VIRTUAL_ENV names the environment of this script's own run: the worker must get its own.
    env = {key: value for key, value in os.environ.items() if key != "VIRTUAL_ENV"}
    try:
        result = subprocess.run(
            ["uv", "run", "--no-config", "--script", "pathspec_master_worker.py"],  # noqa: S607 - uv is found on PATH: no absolute path names it on every OS
            cwd=SCRIPTS,
            env=env,
            input=request,
            capture_output=True,
            timeout=WORKER_TIMEOUT,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"pathspec master did not answer within {WORKER_TIMEOUT} seconds") from exc
    if result.returncode != 0:
        raise RuntimeError(f"pathspec master did not answer: {result.stderr.decode(errors='replace').strip()}")
    return result.stdout


def ask_pathspec_master(
    pairs: Sequence[Pair], *, run: Callable[[bytes], bytes] = run_worker_in_uv
) -> dict[Pair, Answer]:
    """pathspec master's answer for each pair, from one run of the worker.

    Args:
        pairs: The rules and paths to ask about.
        run: Hands the request to the worker and returns what it printed.

    Raises:
        RuntimeError: The worker did not run ``PATHSPEC_MASTER``, or *run* failed.
        ValueError: The reply is not the worker's, or does not answer every pair.
    """
    request = json.dumps([[list(rules), path] for rules, path in pairs]).encode("ascii")
    reply = WorkerReply.from_json(run(request))
    if reply.commit != PATHSPEC_MASTER:
        ran = f"commit {reply.commit}" if reply.commit else "a release"
        raise RuntimeError(f"the worker ran pathspec {reply.version} from {ran}, not commit {PATHSPEC_MASTER}")
    if len(reply.answers) != len(pairs):
        raise ValueError(f"the worker answered {len(reply.answers)} of {len(pairs)} pairs")
    return dict(zip(pairs, reply.answers, strict=True))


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


def measure(
    case: Case, competitors: Competitors, system: str, *, master: Mapping[Pair, Answer]
) -> Iterator[Measurement]:
    """Lay the case out in a temporary repository and ask git and each library about each path.

    pathspec master was asked in another process; *master* holds its answers.
    """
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
                pathspec_master=master[case.rules, path],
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


def _red(word: str) -> str:
    return rf"$\color{{red}}{{\textsf{{{word}}}}}$"


#: Every cell the table can hold: an answer, plain or in red.
_ANSWER_CELLS = frozenset(word for answer in Answer for word in (answer.value, _red(answer.value)))


def expected_cells(measured: Measurement) -> tuple[str, ...]:
    """The measurement as README cells: an answer that differs from git's is written in red."""
    return tuple(cell.value if cell is measured.git else _red(cell.value) for cell in measured.cells)


def _counts(measurements: Sequence[Measurement]) -> str:
    """The cases and paths of one system's run, as the README's text states them."""
    one_system = [m for m in measurements if m.system == measurements[0].system] if measurements else []
    return f"on {len({m.rules for m in one_system})} cases ({len(one_system)} paths)"


def _text_findings(text: str, measurements: Sequence[Measurement]) -> list[str]:
    findings: list[str] = []
    counts = _counts(measurements)
    if counts not in text:
        findings.append(f"the text does not say '{counts}'")
    if PATHSPEC_MASTER[:7] not in text:
        findings.append(f"the text does not name pathspec master's commit {PATHSPEC_MASTER[:7]}")
    return findings


def _missing_systems(rows: Sequence[ReadmeRow]) -> list[str]:
    findings: list[str] = []
    for rules_cell, path_cell in dict.fromkeys((row.rules_cell, row.path_cell) for row in rows):
        systems = tuple(row.system for row in rows if (row.rules_cell, row.path_cell) == (rules_cell, path_cell))
        if systems != SYSTEMS:
            findings.append(f"{rules_cell} on {path_cell}: rows for {', '.join(systems)}, not {', '.join(SYSTEMS)}")
    return findings


def _unanswered_cells(row: ReadmeRow) -> list[str]:
    name = f"{' then '.join(row.rules)} on {', '.join(row.paths)} ({row.system})"
    return [
        f"{name}: {title} holds '{cell}', not an answer"
        for title, cell in zip(("git", *TITLES), row.cells, strict=False)
        if cell not in _ANSWER_CELLS
    ]


def stale_readme(text: str, measurements: Sequence[Measurement]) -> list[str]:
    """Say where the published section disagrees with the measurements, one line per finding.

    The rows of the systems measured are compared with the measurements. The rows of the other
    systems are only checked to hold answers: ``not measured`` in a cell waits for that system's
    run, and a run on any system reports it. Every case must have one row per system.
    """
    by_key = {(m.rules, m.path, m.system): m for m in measurements}
    measured_systems = {m.system for m in measurements}
    rows = readme_rows(text)
    findings = _text_findings(text, measurements) + _missing_systems(rows)
    for row in rows:
        if row.system not in measured_systems:
            findings += _unanswered_cells(row)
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


def _versions() -> dict[str, str]:
    """The version of each library, and the commit of pathspec master."""
    return {
        "igittigitt": version("igittigitt"),
        "pathspec": version("pathspec"),
        "pathspec master": PATHSPEC_MASTER,
        "gitignore_parser": version("gitignore_parser"),
    }


def _report(measurements: Sequence[Measurement], stale: Sequence[str]) -> str:
    widths = [max(len(title), 13) for title in TITLES]
    lines = [
        f"{'rules':34} {'path':30} {'os':8} {'git':12} "
        + " ".join(title.ljust(width) for title, width in zip(TITLES, widths, strict=True))
    ]
    lines += [
        f"{' | '.join(m.rules):34} {m.path:30} {m.system:8} {m.git.value:12} "
        + " ".join(
            (cell.value + ("" if cell is m.git else " *")).ljust(width)
            for cell, width in zip(m.cells[1:], widths, strict=True)
        )
        for m in measurements
    ]
    differs = sum(m.igittigitt is not m.git for m in measurements)
    lines += [
        "",
        "* differs from git",
        ", ".join(f"{name} {found}" for name, found in _versions().items()),
        f"{len(measurements)} answers, igittigitt differs from git on {differs}",
        *(f"README.md is stale: {finding}" for finding in stale),
    ]
    return "\n".join(line.rstrip() for line in lines) + "\n"


def _envelope(measurements: Sequence[Measurement], stale: Sequence[str], error: str | None) -> str:
    data = {
        "versions": _versions() if error is None else {},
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
        master = ask_pathspec_master(list(dict.fromkeys((case.rules, path) for case in CASES for path in case.paths)))
        measurements = [m for case in CASES for m in measure(case, competitors, system, master=master)]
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
