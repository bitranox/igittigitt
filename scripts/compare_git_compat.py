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
answers are compared with the table README.md publishes.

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
    """The four answers for one path under one ``.gitignore``."""

    rules: tuple[str, ...]
    path: str
    git: Answer
    igittigitt: Answer
    pathspec: Answer
    gitignore_parser: Answer

    @property
    def cells(self) -> tuple[Answer, ...]:
        """The answers in the order of the table's columns."""
        return (self.git, self.igittigitt, self.pathspec, self.gitignore_parser)


@dataclass(frozen=True)
class ReadmeRow:
    """One row of the published table, with each cell as the README writes it."""

    rules: tuple[str, ...]
    paths: tuple[str, ...]
    cells: tuple[str, ...]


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


def _git_env() -> dict[str, str]:
    """The environment for git, without any setting of the user or the machine."""
    inherited = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
    return inherited | {"GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_NOSYSTEM": "1"}


def _git_answer(root: Path, path: str) -> Answer:
    # One path per call: git check-ignore exits 1 when it ignores none of the paths it read.
    result = subprocess.run(
        ["/usr/bin/env", "git", "check-ignore", "--no-index", "--stdin", "-z"],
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
    subprocess.run(["/usr/bin/env", "git", "init", "-q"], cwd=root, env=_git_env(), check=True)
    (root / ".gitignore").write_text("\n".join(case.rules) + "\n", encoding="utf-8")
    for name in case.files:
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text("x", encoding="utf-8")
    for name, target in case.links:
        (root / name).symlink_to(target, target_is_directory=True)


def measure(case: Case, competitors: Competitors) -> Iterator[Measurement]:
    """Lay the case out in a temporary repository and ask all four tools about each path."""
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        _lay_out(case, root)
        rule_file = root / ".gitignore"

        def ask_igittigitt(path: str) -> bool:
            parser = igittigitt.IgnoreParser()
            parser.parse_rule_file(rule_file, base_dir=root)
            return parser.match(root / path)

        def ask_pathspec(path: str) -> bool:
            return competitors.git_ignore_spec.from_lines(case.rules).match_file(path)

        def ask_gitignore_parser(path: str) -> bool:
            return competitors.parse_gitignore(str(rule_file), base_dir=tmp)(str(root / path))

        for path in case.paths:
            yield Measurement(
                rules=case.rules,
                path=path,
                git=_git_answer(root, path),
                igittigitt=_answer(lambda path=path: ask_igittigitt(path)),
                pathspec=_answer(lambda path=path: ask_pathspec(path)),
                gitignore_parser=_answer(lambda path=path: ask_gitignore_parser(path)),
            )


def readme_rows(text: str) -> list[ReadmeRow]:
    """Read the rows of the "Git compatibility" table.

    Raises:
        ValueError: The section or its table is not there.
    """
    _, found, rest = text.partition("### Git compatibility\n")
    lines = [line for line in rest.partition("\n### ")[0].splitlines() if line.startswith("| `")]
    if not found or not lines:
        raise ValueError("README.md has no 'Git compatibility' table")
    return [_readme_row(line) for line in lines]


def _readme_row(line: str) -> ReadmeRow:
    rules, paths, *cells = (cell.strip() for cell in line.strip().strip("|").split("|"))
    # The path cell may go on with a remark ("`build`, a directory on disk"), which can itself hold
    # code spans, so only the leading run of code spans names paths.
    named = re.match(r"`[^`]+`(?:, `[^`]+`)*", paths)
    return ReadmeRow(
        rules=tuple(re.findall(r"`([^`]+)`", rules)),
        paths=tuple(re.findall(r"`([^`]+)`", named.group() if named else "")),
        cells=tuple(cells),
    )


def expected_cells(measured: Measurement) -> tuple[str, ...]:
    """The measurement as README cells: an answer that differs from git's is written in red."""
    return tuple(
        cell.value if cell is measured.git else rf"$\color{{red}}{{\textsf{{{cell.value}}}}}$"
        for cell in measured.cells
    )


def stale_readme(text: str, measurements: Sequence[Measurement]) -> list[str]:
    """Say where the published section disagrees with the measurements, one line per finding."""
    by_key = {(m.rules, m.path): m for m in measurements}
    findings: list[str] = []
    counts = f"on {len({m.rules for m in measurements})} cases ({len(measurements)} paths)"
    if counts not in text:
        findings.append(f"the text does not say '{counts}'")
    for row in readme_rows(text):
        for path in row.paths:
            name = f"{' then '.join(row.rules)} on {path}"
            measured = by_key.get((row.rules, path))
            if measured is None:
                findings.append(f"{name}: no case measures this row")
            elif row.cells != expected_cells(measured):
                findings.append(f"{name}: measured {', '.join(cell.value for cell in measured.cells)}")
    return findings


def _report(measurements: Sequence[Measurement], stale: Sequence[str]) -> str:
    lines = [f"{'rules':34} {'path':30} {'git':12} " + " ".join(f"{name:16}" for name in LIBRARIES)]
    lines += [
        f"{' | '.join(m.rules):34} {m.path:30} {m.git.value:12} "
        + " ".join(f"{cell.value + ('' if cell is m.git else ' *'):16}" for cell in m.cells[1:])
        for m in measurements
    ]
    differs = sum(m.igittigitt is not m.git for m in measurements)
    lines += [
        "",
        "* differs from git",
        " ".join(f"{name} {version(name)}" for name in LIBRARIES),
        f"{len(CASES)} cases, {len(measurements)} paths, igittigitt differs from git on {differs}",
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


def _require_posix() -> None:
    # A function of its own: a type checker run for Windows would otherwise take the rest of main
    # for unreachable and report what it calls as unused.
    if os.name != "posix":
        raise RuntimeError("the cases need file names and symlinks that only a POSIX system allows")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the comparison and print it."""
    parser = argparse.ArgumentParser(description="Measure the README's git compatibility table against git.")
    parser.add_argument("--json", action="store_true", help="print one JSON object instead of the table")
    as_json = cast("bool", parser.parse_args(argv).json)
    try:
        _require_posix()
        competitors = load_competitors()
        measurements = [m for case in CASES for m in measure(case, competitors)]
        stale = stale_readme(README.read_text(encoding="utf-8"), measurements)
    except (ImportError, OSError, RuntimeError, ValueError, subprocess.CalledProcessError) as exc:
        sys.stderr.write(f"cannot compare: {exc}\n")
        if as_json:
            sys.stdout.write(_envelope([], [], str(exc)))
        return EXIT_CANNOT_RUN
    sys.stdout.write(_envelope(measurements, stale, None) if as_json else _report(measurements, stale))
    return EXIT_DIFFERS if stale or any(m.igittigitt is not m.git for m in measurements) else EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
