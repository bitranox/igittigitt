"""Differential tests: igittigitt must agree with real ``git`` on every path.

For each scenario we build a throwaway git repository, write the ``.gitignore``
file(s), create the real files/directories, then ask ``git check-ignore`` (the
oracle) about every path and compare with :class:`igittigitt.IgnoreParser`.

The git invocation is made deterministic by neutralising the user/global/system
git configuration (no ``core.excludesFile``, no ``~/.gitconfig``) and by setting
``core.ignorecase``, which ``git init`` otherwise takes from the file system, so the
result depends only on the in-repo ``.gitignore`` files. Every comparison runs with case
compared and with case ignored, so Linux also checks what macOS and Windows do.

The whole module is skipped when ``git`` is not on PATH.
"""

from __future__ import annotations

import ast
import random
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

import igittigitt

if TYPE_CHECKING:
    from collections.abc import Callable

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git not installed")

_GIT = shutil.which("git") or "git"

#: Whether igittigitt ignores case here. It goes by the operating system, git by core.ignorecase.
_IGNORES_CASE = sys.platform in ("win32", "darwin")


@dataclass(frozen=True)
class _Round:
    """One comparison with git: how git treats case, our parser for it, and how the rules are written."""

    name: str
    ignore_case: bool
    parser: Callable[[], igittigitt.IgnoreParser]
    swap_case: bool = False


#: The names the scenarios and the fuzz tests use are mostly lower case, so one round swaps the case
#: of the rules: without it, ignoring case would hardly ever decide anything.
_ROUNDS = (
    _Round("case compared", ignore_case=False, parser=lambda: igittigitt.IgnoreParser(fold_case=False)),
    _Round("case ignored", ignore_case=True, parser=lambda: igittigitt.IgnoreParser(fold_case=True)),
    _Round("case ignored, rules in the other case", True, lambda: igittigitt.IgnoreParser(fold_case=True), True),
)
#: ``[:alpha:]`` keeps its case when the rest of a rule is swapped: ``[:ALPHA:]`` is no class.
_CLASS_OR_LETTER = re.compile(r"\[:[a-z]+:\]|[A-Za-z]")


def _swap_case(rules: str) -> str:
    return _CLASS_OR_LETTER.sub(lambda found: found[0] if len(found[0]) > 1 else found[0].swapcase(), rules)


def _git_bool(value: bool) -> str:
    return "true" if value else "false"


def _git_env() -> dict[str, str]:
    import os

    return {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "HOME": "/nonexistent-igittigitt-home",
    }


def _init_repo(root: Path, *, ignore_case: bool = _IGNORES_CASE) -> None:
    subprocess.run([_GIT, "init", "-q", str(root)], check=True, env=_git_env())
    # "git init" sets core.ignorecase to true on a file system that ignores case (macOS, Windows).
    # git then folds case inside bracket ranges as well: "[+-[]" matches "b" through "B".
    settings = {"core.excludesFile": "/dev/null", "core.ignorecase": _git_bool(ignore_case)}
    for key, value in settings.items():
        subprocess.run([_GIT, "-C", str(root), "config", key, value], check=True, env=_git_env())


def _git_ignored(root: Path, rel_paths: list[str]) -> set[str]:
    """Return the subset of *rel_paths* that git reports as ignored (the oracle)."""
    payload = "\0".join(rel_paths)
    result = subprocess.run(
        [_GIT, "-C", str(root), "check-ignore", "--stdin", "-z", "--no-index"],
        input=_to_bytes(payload),
        capture_output=True,
        env=_git_env(),
        check=False,
    )
    # exit 0: some matched, 1: none matched, >1: error
    assert result.returncode in (0, 1), result.stderr
    return {token for token in _from_bytes(result.stdout).split("\0") if token}


def _to_bytes(text: str) -> bytes:
    return text.encode("utf-8", "surrogateescape")


def _from_bytes(data: bytes) -> str:
    # Bytes, never text=True: text mode reads with universal newlines and turns a "\r" in a
    # path or pattern into "\n", so a name holding "\r" would never compare equal.
    return data.decode("utf-8", "surrogateescape")


def _materialise(root: Path, files: list[str], gitignores: dict[str, str]) -> None:
    for rel, content in gitignores.items():
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
    for rel in files:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        if not target.exists():
            target.touch()


def _all_relpaths(root: Path) -> list[str]:
    """Every file and directory under root (relative, posix), excluding .git."""
    out: list[str] = []
    for path in sorted(root.rglob("*")):
        if ".git" in path.relative_to(root).parts:
            continue
        out.append(path.relative_to(root).as_posix())
    return out


def _assert_matches_git(tmp_path: Path, gitignores: dict[str, str], files: list[str]) -> None:
    _materialise(tmp_path, files, gitignores)
    mismatches = [line for case_round in _ROUNDS for line in _mismatches(tmp_path, gitignores, case_round)]
    assert not mismatches, "disagreement with git:\n" + "\n".join(mismatches)


def _mismatches(root: Path, gitignores: dict[str, str], case_round: _Round) -> list[str]:
    _init_repo(root, ignore_case=case_round.ignore_case)
    rules = {rel: _swap_case(text) if case_round.swap_case else text for rel, text in gitignores.items()}
    _materialise(root, [], rules)
    rel_paths = _all_relpaths(root)
    oracle = _git_ignored(root, rel_paths)
    parser = case_round.parser()
    parser.parse_rule_files(base_dir=root, add_default_patterns=False)
    return [
        f"{rel} ({case_round.name}): igittigitt={mine} git={rel in oracle}"
        for rel in rel_paths
        if (mine := parser.match(root / rel)) != (rel in oracle)
    ]


@pytest.mark.parametrize("found", [False, True])
def test_git_compares_case_as_igittigitt_does_whatever_git_init_found(
    found: bool, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # A template that sets core.ignorecase stands in for the file system "git init" probes, so this
    # checks on Linux what happens on macOS. With case folded, "+-[" spans "A" to "Z" and takes "b"
    # too: the kind of pattern the bracket fuzz below writes.
    template = tmp_path / "template"
    template.mkdir()
    (template / "config").write_text(f"[core]\n\tignorecase = {_git_bool(found)}\n", encoding="utf-8")
    monkeypatch.setenv("GIT_TEMPLATE_DIR", str(template))
    repo = tmp_path / "repo"
    repo.mkdir()
    _assert_matches_git(repo, {".gitignore": "*.log\n[+-[]\n"}, ["a.log", "A.LOG", "b", "0"])


# --- ignoring case ---------------------------------------------------------------


def test_the_default_parser_ignores_case_where_git_init_turns_that_on(tmp_path: Path) -> None:
    # core.ignorecase stays what "git init" found in the file system here: this is what a user of
    # this OS gets from git and from igittigitt without setting anything.
    subprocess.run([_GIT, "init", "-q", str(tmp_path)], check=True, env=_git_env())
    files = ["A.LOG", "build/x", "Other.txt"]
    _materialise(tmp_path, files, {".gitignore": "*.log\nBuild/\n"})

    parser = igittigitt.IgnoreParser()
    parser.parse_rule_files(base_dir=tmp_path, add_default_patterns=False)

    ours = {name for name in files if parser.match(tmp_path / name)}
    assert ours == _git_ignored(tmp_path, files)
    assert ours == ({"A.LOG", "build/x"} if _IGNORES_CASE else set())


_UMLAUT_UPPER, _UMLAUT_LOWER = chr(0xC4), chr(0xE4)


@pytest.mark.parametrize(
    ("rules", "name"),
    [
        ("[A]x", "ax"),
        ("[AB]x", "bx"),
        ("x[!A]", "xa"),
        ("\\Ax", "ax"),
        (f"{_UMLAUT_UPPER}.txt", f"{_UMLAUT_LOWER}.txt"),
    ],
)
def test_the_default_parser_folds_case_in_the_details_as_git_init_set_it_up(
    rules: str, name: str, tmp_path: Path
) -> None:
    # On Windows git folds only A to Z, and not a single letter in a bracket or behind a backslash;
    # wcmatch, left to ignore case there by itself, folded all of them.
    subprocess.run([_GIT, "init", "-q", str(tmp_path)], check=True, env=_git_env())
    _materialise(tmp_path, [name], {".gitignore": f"{rules}\n"})

    parser = igittigitt.IgnoreParser()
    parser.parse_rule_files(base_dir=tmp_path, add_default_patterns=False)

    assert parser.match(tmp_path / name) is (name in _git_ignored(tmp_path, [name]))


@pytest.mark.parametrize(
    ("rules", "name", "ignored"),
    [
        ("*.log", "A.LOG", True),
        ("*.LOG", "a.log", True),
        ("Build/", "build/x", True),
        ("/Src/*.PY", "src/a.py", True),
        ("**/Cache/T*", "a/cache/tmp", True),
        ("*.log\n!KEEP.log", "keep.LOG", False),
        ("*.log\n!KEEP.log", "other.LOG", True),
        ("[A-C]x", "bX", True),
        ("[a-c]x", "BX", True),
        ("[+-[]", "b", True),  # the range spans "A" to "Z"
        ("[[:upper:]]x", "ax", True),
        ("[[:lower:]]x", "Ax", True),
        ("[![:upper:]]x", "ax", False),
        ("[![:upper:]]x", "1x", True),
        # git lowers the letters of the path and of a range, not a single one in a bracket or one
        # behind a backslash: an upper-case letter there matches no path, not even itself
        ("[A]x", "Ax", False),
        ("[A]x", "ax", False),
        ("[!A]x", "Ax", True),
        ("[Aa]x", "Ax", True),
        ("\\Ax", "Ax", False),
        ("\\ax", "Ax", True),
        # only A to Z have another case for git
        (f"{_UMLAUT_UPPER}.txt", f"{_UMLAUT_UPPER}.TXT", True),
        (f"{_UMLAUT_UPPER}.txt", f"{_UMLAUT_LOWER}.txt", False),
        (f"*{_UMLAUT_UPPER}", f"X{_UMLAUT_LOWER}", False),
        ("kelvin", chr(0x212A) + "elvin", False),
        ("*s", "x" + chr(0x17F), False),
    ],
)
def test_ignoring_case_matches_like_git(rules: str, name: str, ignored: bool, tmp_path: Path) -> None:
    _init_repo(tmp_path, ignore_case=True)
    _materialise(tmp_path, [name], {".gitignore": f"{rules}\n"})
    parser = igittigitt.IgnoreParser(fold_case=True)
    parser.parse_rule_files(base_dir=tmp_path, add_default_patterns=False)

    assert (name in _git_ignored(tmp_path, [name])) is ignored, "the expectation is not what git does"
    assert parser.match(tmp_path / name) is ignored


@pytest.mark.parametrize("ignore_case", [False, True])
def test_the_directory_of_a_rule_file_is_compared_as_git_compares_the_work_tree(
    ignore_case: bool, tmp_path: Path
) -> None:
    root = tmp_path / "Repo"
    root.mkdir()
    _init_repo(root, ignore_case=ignore_case)
    _materialise(root, ["a.log"], {".gitignore": "*.log\n"})
    parser = igittigitt.IgnoreParser(fold_case=ignore_case)
    parser.parse_rule_files(base_dir=root, add_default_patterns=False)
    other_spelling = f"{tmp_path}/rEPO/a.log"

    # Windows finds the folder in either case, and git for Windows then applies the work tree's
    # rules whatever core.ignorecase says. Elsewhere, with case compared, rEPO is another folder:
    # git refuses a path outside the work tree (exit 128).
    found = ignore_case or sys.platform == "win32"
    git = subprocess.run(
        [_GIT, "-C", str(root), "check-ignore", "-q", "--no-index", other_spelling],
        capture_output=True,
        env=_git_env(),
        check=False,
    )

    assert git.returncode == (0 if found else 128), git.stderr
    assert parser.match(other_spelling) is found


@pytest.mark.os_windows
@pytest.mark.parametrize("ignore_case", [False, True])
def test_folders_spelled_in_another_case_are_compared_as_git_for_windows_compares_them(
    ignore_case: bool, tmp_path: Path
) -> None:
    root = tmp_path / "Repo"
    root.mkdir()
    _init_repo(root, ignore_case=ignore_case)
    rule_files = {".gitignore": "sub/y.log\n", "sub/.gitignore": "/x.log\n"}
    _materialise(root, ["sub/x.log", "sub/y.log"], rule_files)
    parser = igittigitt.IgnoreParser(fold_case=ignore_case)
    parser.parse_rule_files(base_dir=root, add_default_patterns=False)
    # sub/.gitignore's own folder is found in either case; the root rule names sub in its text,
    # which compares case only as core.ignorecase says
    paths = [f"{tmp_path}/rEPO/SUB/x.log", f"{tmp_path}/rEPO/SUB/y.log", f"{tmp_path}/rEPO/sub/y.log"]

    for path in paths:
        git = subprocess.run(
            [_GIT, "-C", str(root), "check-ignore", "-q", "--no-index", path],
            capture_output=True,
            env=_git_env(),
            check=False,
        )
        assert git.returncode in (0, 1), git.stderr
        assert parser.match(path) is (git.returncode == 0), path


# Each scenario: (gitignore-files, list-of-paths-to-create)
SCENARIOS: dict[str, tuple[dict[str, str], list[str]]] = {
    "basic_globs": (
        {".gitignore": "*.log\n*.tmp\nbuild/\n"},
        ["a.log", "a.txt", "x.tmp", "build/out.o", "build/sub/deep.o", "src/main.py", "src/main.log"],
    ),
    "negation_simple": (
        {".gitignore": "*.log\n!keep.log\n"},
        ["a.log", "keep.log", "sub/keep.log", "sub/a.log"],
    ),
    "negation_under_excluded_dir": (
        {".gitignore": "build/\n!build/keep.txt\n"},
        ["build/keep.txt", "build/other.txt", "build/sub/x.txt"],
    ),
    "reinclude_dir_chain": (
        {".gitignore": "/*\n!/foo\n/foo/*\n!/foo/bar\n"},
        ["foo/bar/file.txt", "foo/other/file.txt", "top.txt", "foo/keep"],
    ),
    "anchored_vs_floating": (
        {".gitignore": "/root_only.txt\nfloating.txt\ndir/anchored.txt\n"},
        [
            "root_only.txt",
            "sub/root_only.txt",
            "floating.txt",
            "sub/floating.txt",
            "dir/anchored.txt",
            "other/dir/anchored.txt",
        ],
    ),
    "double_star": (
        {".gitignore": "**/logs\na/**/b\nc/**\n"},
        ["logs/x", "deep/logs/y", "a/b", "a/x/y/b", "c/anything", "c/deep/file", "keep/c"],
    ),
    "char_class": (
        {".gitignore": "*.py[cod]\nfile[0-9].txt\n"},
        ["m.pyc", "m.pyo", "m.pyd", "m.py", "file1.txt", "fileA.txt"],
    ),
    # a bracket expression never matches "/", so "[d/]" matches "d"; the "/" still anchors it
    "slash_in_char_class": (
        {".gitignore": "[d/]\nsrc/[!/]\nlib/[a-c/]x\n[/]\n"},
        ["d/f", "x/d/f", "src/a", "src/ab", "src/c/f", "lib/bx", "lib/dx", "[/]", "[", "]"],
    ),
    "slash_in_negated_char_class": (
        {"sub/.gitignore": "[!a/]\n![!/]/keep\n[+-/]\n"},
        ["sub/a", "sub/c", "sub/b/keep", "sub/b/f", "sub/+", "sub/-", "sub/ab"],
    ),
    # an escaped backslash in a bracket is a literal backslash, and the text after the bracket
    # stays part of it
    "backslash_in_char_class": (
        {"one/.gitignore": "[!\\\\]\n", "two/.gitignore": "[\\\\b]x\n"},
        ["one/a", "one/\\", "one/ab", "two/bx", "two/\\x", "two/cx"],
    ),
    # a reversed range matches nothing, but its first character was already listed on its own
    "reversed_range_in_char_class": (
        {".gitignore": "[-c-a]\nx[z-a]y\n"},
        ["-", "c", "b", "a", "xzy", "xay", "xy"],
    ),
    # git drops one trailing "/"; a line that then still ends in "/" or in a lone backslash
    # matches nothing, while an escaped backslash before the "/" names a directory "f\"
    "trailing_slash_after_slash_or_backslash": (
        {
            ".gitignore": "d//\ne\\/\nf\\\\/\n",
            "s/.gitignore": "*//\n",
            "t/.gitignore": "**//\n",
            "u/.gitignore": "a/**//\n",
        },
        ["d/x", "e/y", "f\\/z", "f/q", "s/g/h", "t/g/h", "u/a/b/c"],
    ),
    "glob_characters_in_directory_names": (
        {"a[1]/.gitignore": "*.log\n", "b?c/.gitignore": "x\n"},
        ["a[1]/a.log", "a[1]/b.txt", "a1/a.log", "b?c/x", "bzc/x"],
    ),
    "trailing_slash_dir_only": (
        {".gitignore": "cache/\n"},
        ["cache/x", "cache/sub/y", "sub/cache/z"],
    ),
    # "d/**/" keeps its trailing slash: it matches the directories inside d, never a file
    # directly in d
    "trailing_slash_after_double_star": (
        {".gitignore": "d/**/\n"},
        ["d/f", "d/sub/f", "d/sub/deep/g", "e/d/f"],
    ),
    # ... so a negation like "!*/**/" re-includes directories, not the files "x/**" ignores
    "negated_trailing_slash_after_double_star": (
        {".gitignore": "x/**\n!*/**/\n"},
        ["x/f", "x/sub/f", "y/f"],
    ),
    "nested_gitignore_precedence": (
        {
            ".gitignore": "*.txt\n",
            "sub/.gitignore": "!important.txt\n",
        },
        ["a.txt", "sub/a.txt", "sub/important.txt", "sub/deep/important.txt"],
    ),
    # git reads a .gitignore whose own name is ignored, as long as its directory is not excluded
    "nested_gitignore_matched_by_parent_rule": (
        {
            ".gitignore": "*\n!*/\n",
            "sub/.gitignore": "!keep.txt\n",
        },
        ["a.txt", "sub/a.txt", "sub/keep.txt", "sub/deep/keep.txt"],
    ),
    "nested_gitignore_matched_by_parent_glob": (
        {
            ".gitignore": "sub/*\n",
            "sub/.gitignore": "!deep\n!a.txt\n",
        },
        ["sub/a.txt", "sub/b.txt", "sub/deep/f", "sub/other/f"],
    ),
    "asterisk_runs": (
        {".gitignore": "***/ab\na/***/b\nq/****\n"},
        [
            "ab",
            "x/ab",
            "x/y/ab",
            "xab",
            "x/xab",
            "a/b",
            "a/x/b",
            "a/x/y/b",
            "a/c",
            "q/r",
            "q/s/t",
            "r/q",
        ],
    ),
    "hidden_directories": (
        {
            ".config/.gitignore": "*.log\n",
            ".config/tool/.gitignore": "!keep.log\n",
            # git never reads ignore files inside .git
            ".git/.gitignore": "*\n",
        },
        [".config/a.log", ".config/a.txt", ".config/tool/keep.log", ".config/tool/b.log", "a.log", ".hidden"],
    ),
    "utf8_byte_order_mark": (
        # git skips a UTF-8 BOM at the start of an ignore file (e.g. one saved by Windows Notepad)
        {".gitignore": "\ufeff*.log\nbuild/\n", "sub/.gitignore": "\ufeffcafé\n"},
        ["a.log", "build/x", "b.txt", "sub/café", "sub/cafe"],
    ),
    "comments_and_blanks": (
        {".gitignore": "# a comment\n\n*.bak\n  \n!special.bak\n"},
        ["x.bak", "special.bak", "dir/special.bak"],
    ),
    # The six lines of git's t0008 "correct handling of backslashes" (issue #53): a backslash
    # escapes the next character, and only a final run of UNESCAPED spaces is cut.
    "backslash_and_trailing_spaces": (
        {
            ".gitignore": "\n".join(
                [
                    "trailing 1 \\    ",
                    "trailing 2 " + "\\" * 4,
                    "trailing 3 " + "\\" * 4 + " ",
                    "trailing 4   " + "\\" * 3 + "    ",
                    "trailing 5 " + "\\" * 2 + " " + "\\" * 3 + "   ",
                    "trailing 6 \\\\a\\\\",
                    "a  \\ b",
                    "tab\t",
                    "lone\\",
                    "   ",
                ]
            )
            + "\n"
        },
        [
            "trailing 1  ",
            "trailing 2 " + "\\" * 2,
            "trailing 3 " + "\\" * 2,
            "trailing 4   \\ ",
            "trailing 5 \\ \\ ",
            "trailing 6 \\a\\",
            "a   b",
            "a b",
            "tab\t",
            "tab",
            "lone\\",
            "lone",
            "   ",
            "untracked",
        ],
    ),
    # git ends a line only at "\n" and drops one "\r" before it; a lone "\r" stays in the pattern
    "carriage_returns": (
        {".gitignore": "a\rb\nfoo\r\r\nlast\r"},
        ["a\rb", "a", "b", "foo\r", "foo", "last", "last\r"],
    ),
    # git trims nothing at the start of a line, and only '#' in the first column starts a comment
    "leading_whitespace": (
        {".gitignore": "  *.log\n  # note\n !keep\n"},
        ["x.log", "  x.log", "  # note", "# note", "keep", " !keep"],
    ),
}


@pytest.mark.os_posix
@pytest.mark.parametrize("name", sorted(SCENARIOS))
def test_matches_git(name: str, tmp_path: Path) -> None:
    gitignores, files = SCENARIOS[name]
    _assert_matches_git(tmp_path, gitignores, files)


# --- randomized fuzz against git (fixed seed -> deterministic) ----------------

_SEGMENTS = ["a", "b", "c", "src", "build", "logs", "node_modules", "x", "y"]
_LEAVES = ["main.py", "a.log", "x.tmp", "keep.txt", "data.bin", "m.pyc", "file1.txt", "readme"]


def _random_pattern(rng: random.Random) -> str:
    body_choices = [
        "*.log",
        "*.tmp",
        "*.py[cod]",
        "build/",
        "logs/",
        "**/logs",
        "node_modules/",
        "/src",
        "src/*.py",
        "a/**/b",
        "c/**",
        "file?.txt",
        rng.choice(_SEGMENTS),
        f"{rng.choice(_SEGMENTS)}/{rng.choice(_SEGMENTS)}",
        f"{rng.choice(_SEGMENTS)}/",
    ]
    pattern = rng.choice(body_choices)
    if rng.random() < 0.25:
        pattern = "!" + pattern
    return pattern


def _random_relpath(rng: random.Random) -> str:
    depth = rng.randint(0, 3)
    parts = [rng.choice(_SEGMENTS) for _ in range(depth)]
    parts.append(rng.choice(_LEAVES))
    return "/".join(parts)


@pytest.mark.os_posix
@pytest.mark.parametrize("seed", range(40))
def test_matches_git_fuzz(seed: int, tmp_path: Path) -> None:
    rng = random.Random(seed)
    n_rules = rng.randint(1, 8)
    gitignore = "\n".join(_random_pattern(rng) for _ in range(n_rules)) + "\n"
    files = sorted({_random_relpath(rng) for _ in range(rng.randint(3, 12))})
    _assert_matches_git(tmp_path, {".gitignore": gitignore}, files)


# --- bracket expressions, fuzzed against git -----------------------------------

# Pieces git's wildmatch reads specially inside a bracket: a leading "]" or "-", escapes, ranges
# (reversed ones and ones spanning "/" too), "[:class:]", and "/" itself, which a bracket never
# matches. Each pattern gets its own directory, so one git call checks all of them.
_BRACKET_TOKENS = [
    "a", "d", "x", "-", "+", ".", "0", "]", "[", "!", "^", ":", "/", "/", "\\/",
    "\\a", "\\]", "\\-", "\\[", "\\\\", "a-c", "+-/", ".-0", "/-a", "c-a", "--/", "\\/-a",
    "[:alpha:]", "[:digit:]", "[:alpha]", "[:foo:]", "[:word:]", "[:", "\\[-[",
]  # fmt: skip
_BRACKET_NAMES = ["a", "b", "c", "d", "X", "-", "+", ".", "0", "]", "[", "!", "^", ":", "\\"]


def _random_bracket_pattern(rng: random.Random) -> str:
    body = "".join(rng.choice(_BRACKET_TOKENS) for _ in range(rng.randint(1, 4)))
    # One in five is left open: git gives up on such a pattern.
    bracket = "[" + rng.choice(["", "", "!", "^"]) + body + rng.choice(["]", "]", "]", "]", ""])
    return rng.choice(["", "", "d/", "/", "*", "**/"]) + bracket + rng.choice(["", "", "/f", "*", "x", "/"])


@pytest.mark.os_posix
@pytest.mark.parametrize("seed", range(8))
def test_bracket_expressions_match_git_fuzz(seed: int, tmp_path: Path) -> None:
    rng = random.Random(seed)
    gitignores: dict[str, str] = {}
    files: list[str] = []
    for index in range(30):
        gitignores[f"t{index}/.gitignore"] = _random_bracket_pattern(rng) + "\n"
        for name in _BRACKET_NAMES:
            files += [f"t{index}/{name}", f"t{index}/p/{name}/f", f"t{index}/d/{name}", f"t{index}/{name}x"]
    _assert_matches_git(tmp_path, gitignores, files)


def test_an_escaped_backslash_matches_like_git_on_every_os(tmp_path: Path) -> None:
    # git, git for Windows included, reads "\\" as a literal backslash; wcmatch on Windows reads
    # it as a path separator. The names here are legal on every OS, so this runs on Windows too.
    gitignore = "[!\\\\]\na\\\\b\n[c\\\\]x\n"
    _assert_matches_git(tmp_path, {".gitignore": gitignore}, ["x", "yy", "a/b", "cx", "dx"])


def test_a_bracket_that_is_never_closed_matches_nothing_like_git(tmp_path: Path) -> None:
    # git's wildmatch gives up on the whole pattern when a "[" is never closed (an escaped "\]"
    # does not close it); wcmatch reads that "[" as a literal character instead.
    gitignore = "a[b\n[c\\]\nd/[e\n*[f\ng*\n!g[h\n"
    files = ["a[b", "ab", "[c]", "c", "d/[e", "d/e", "x[f", "g[h", "gh"]
    _assert_matches_git(tmp_path, {".gitignore": gitignore}, files)


def test_a_bracket_with_an_unknown_character_class_matches_nothing_like_git(tmp_path: Path) -> None:
    # git's wildmatch gives up on the whole pattern at a "[:name:]" it does not know. wcmatch reads
    # an unknown one as literal characters, and knows two that git does not: "ascii" and "word".
    patterns = ["[[:foo:]]", "[[:word:]]", "[[:ascii:]]", "[[:Alpha:]]", "[![:foo:]]", "[[::]]", "[[:[[:alpha:]]"]
    gitignores = {f"t{index}/.gitignore": f"{pattern}\n" for index, pattern in enumerate(patterns)}
    names = ["a", "A", "1", "_", "[", "]", "[]", "a]", "f]"]
    _assert_matches_git(tmp_path, gitignores, [f"t{index}/{name}" for index in range(len(patterns)) for name in names])


@pytest.mark.parametrize(
    "name",
    [
        *["alnum", "alpha", "blank", "cntrl", "digit", "graph", "lower", "print", "punct", "space", "upper"],
        "xdigit",
    ],
)
def test_every_character_class_git_knows_matches_like_git(name: str, tmp_path: Path) -> None:
    files = [f"{char}f" for char in "aZ0_-. ~"] + ["f"]
    _assert_matches_git(tmp_path, {".gitignore": f"[[:{name}:]]f\n"}, files)


@pytest.mark.parametrize("pattern", ["[^\\[-[:alpha:]", "[--[:alpha:][:alpha:]]"])
def test_a_range_that_ends_in_front_of_a_class_like_text_matches_like_git(pattern: str, tmp_path: Path) -> None:
    # The "[" ends the range ("[-[", "--["), so the ":alpha:" after it is plain characters. wcmatch
    # reads the class "[:alpha:]" there, and built an invalid regex from the second pattern.
    files = ["a", "l", "b", "[", "!", "a]", "x]", "-"]
    _assert_matches_git(tmp_path, {".gitignore": f"{pattern}\n"}, files)


# --- empty path segments --------------------------------------------------------

_SEGMENT_TOKENS = ["/", "/", "//", "\\/", "a", "b", "*", "**", "[b/]", "?"]


@pytest.mark.parametrize("pattern", ["/", "//a", "a//b", "**//b", "a/**//b", "a\\//b", "a/\\/b", "\\/a", "//*", "a//"])
def test_an_empty_path_segment_matches_nothing_like_git(pattern: str, tmp_path: Path) -> None:
    # No path holds "//", so git never matches such a line; only one leading and one trailing "/"
    # are taken off.
    _assert_matches_git(tmp_path, {".gitignore": f"{pattern}\n"}, ["a/b", "b", "c/a/b", "d/e/b/f"])


@pytest.mark.parametrize("pattern", ["**\\/b", "a/**\\/b", "a\\/b", "***\\/b"])
def test_an_escaped_slash_matches_like_git(pattern: str, tmp_path: Path) -> None:
    # "**/b" matches b at the top, "**\\/b" only below a directory.
    _assert_matches_git(tmp_path, {".gitignore": f"{pattern}\n"}, ["b", "c/b", "c/d/b", "a/b", "a/c/b"])


@pytest.mark.os_posix
@pytest.mark.parametrize("seed", range(6))
def test_slashes_match_git_fuzz(seed: int, tmp_path: Path) -> None:
    rng = random.Random(seed)
    gitignores: dict[str, str] = {}
    files: list[str] = []
    for index in range(40):
        pattern = "".join(rng.choice(_SEGMENT_TOKENS) for _ in range(rng.randint(1, 5)))
        gitignores[f"t{index}/.gitignore"] = f"{pattern}\n"
        files += [f"t{index}/{name}" for name in ("a/b/a", "b", "ab", "c/a/ab", "c/b/d", "e/f/g/b")]
    _assert_matches_git(tmp_path, gitignores, files)


# --- nested .gitignore files in hidden and glob-named directories -------------

# Directory names a single root .gitignore never exercises: hidden ones (rule-file
# discovery must descend into them) and ones holding glob characters (the
# directory of a .gitignore must match literally, never as a pattern).
_NESTED_DIRS = ["a", "b", ".config", ".hid", "a[1]", "a1", "b?c", "bzc", "s*t", "st"]
_NESTED_LEAVES = ["a.log", "b.txt", "keep.log", "x", ".dot"]
_NESTED_LINES = ["*.log", "!keep.log", "x", "b.txt", "/x", "a1/", "!a.log", ".hid/", "**/x", "!x", ".dot", "b*"]


def _random_nested_tree(rng: random.Random) -> tuple[dict[str, str], list[str]]:
    dirs = sorted({"/".join(rng.choice(_NESTED_DIRS) for _ in range(rng.randint(0, 3))) for _ in range(6)} | {""})
    files = sorted({f"{d}/{leaf}".lstrip("/") for d in dirs for leaf in rng.sample(_NESTED_LEAVES, 2)})
    gitignores = {
        f"{d}/.gitignore".lstrip("/"): "\n".join(rng.sample(_NESTED_LINES, rng.randint(1, 4))) + "\n"
        for d in rng.sample(dirs, rng.randint(1, min(4, len(dirs))))
    }
    return gitignores, files


@pytest.mark.os_posix
@pytest.mark.parametrize("base_name", ["repo", "re[1]po"])
@pytest.mark.parametrize("seed", range(20))
def test_matches_git_fuzz_nested(seed: int, base_name: str, tmp_path: Path) -> None:
    root = tmp_path / base_name
    root.mkdir()
    gitignores, files = _random_nested_tree(random.Random(seed))
    _assert_matches_git(root, gitignores, files)


@pytest.mark.os_posix
def test_rule_files_inside_dot_git_are_not_read(tmp_path: Path) -> None:
    # The scenarios never ask about paths inside .git, so only the rule sources
    # show whether discovery stayed out of it.
    _init_repo(tmp_path)
    _materialise(tmp_path, ["a.log"], {".gitignore": "*.log\n", ".git/.gitignore": "*\n", ".git/sub/.gitignore": "*\n"})

    parser = igittigitt.IgnoreParser()
    parser.parse_rule_files(base_dir=tmp_path, add_default_patterns=False)

    sources = {rule.source_file for rule in parser.rules}
    assert sources == {tmp_path / ".gitignore"}


@pytest.mark.os_posix
def test_rule_file_bytes_that_are_not_utf8_match_like_git(tmp_path: Path) -> None:
    # git compares raw bytes, so a pattern that is not valid UTF-8 still matches the file name
    # with the same bytes. The paths are only asked about, never created: macOS refuses file
    # names that are not valid UTF-8.
    import os

    _init_repo(tmp_path)
    (tmp_path / ".gitignore").write_bytes(b"\xff\xfebad\ncaf\xe9\n")
    names = [b"\xff\xfebad", b"caf\xe9", b"cafe", b"good"]

    oracle = subprocess.run(
        [_GIT, "-C", str(tmp_path), "check-ignore", "--stdin", "-z", "--no-index"],
        input=b"\0".join(names),
        capture_output=True,
        env=_git_env(),
        check=False,
    )
    assert oracle.returncode in (0, 1), oracle.stderr
    git_ignored = {token for token in oracle.stdout.split(b"\0") if token}

    parser = igittigitt.IgnoreParser()
    parser.parse_rule_files(base_dir=tmp_path, add_default_patterns=False)
    ours = {name for name in names if parser.match(tmp_path / os.fsdecode(name))}

    assert git_ignored == {b"\xff\xfebad", b"caf\xe9"}
    assert ours == git_ignored


# --- check -v reports what git check-ignore -v reports -------------------------

_VERBOSE_TREE: dict[str, str] = {
    ".gitignore": "*.log\n!keep.log\nbuild/\n!build/keep\n",
    "sub/.gitignore": "*.tmp\n!ok.tmp\n",
}
_VERBOSE_FILES = [
    "a.log",
    "B.LOG",
    "keep.log",
    "sub/x.tmp",
    "sub/ok.tmp",
    "build/keep",
    "build/x",
    "sub/deep/y.log",
    "src.py",
]


def _run_both(root: Path, git_args: list[str], our_args: list[str], payload: str | None) -> tuple[object, object]:
    stdin = None if payload is None else _to_bytes(payload)
    git = subprocess.run(
        [_GIT, "-C", str(root), "check-ignore", "--no-index", *git_args],
        input=stdin,
        capture_output=True,
        env=_git_env(),
        check=False,
    )
    ours = subprocess.run(
        [sys.executable, "-m", "igittigitt", "check", "-C", str(root), *our_args],
        input=stdin,
        capture_output=True,
        check=False,
    )
    return (git.returncode, _from_bytes(git.stdout)), (ours.returncode, _from_bytes(ours.stdout))


@pytest.mark.os_posix
@pytest.mark.parametrize(
    "paths",
    [
        pytest.param(_VERBOSE_FILES, id="every-path"),
        pytest.param(["keep.log"], id="only-a-negated-path"),
        pytest.param(["src.py"], id="no-rule-matches"),
    ],
)
def test_check_verbose_prints_what_git_prints(paths: list[str], tmp_path: Path) -> None:
    # git -v also reports a path whose deciding rule is a negation, counts it for the exit code,
    # and names the rule file relative to the repository root.
    _init_repo(tmp_path)
    _materialise(tmp_path, _VERBOSE_FILES, _VERBOSE_TREE)

    git, ours = _run_both(tmp_path, ["-v", *paths], ["-v", *paths], None)

    assert ours == git


@pytest.mark.os_posix
@pytest.mark.parametrize("name", ["backslash_and_trailing_spaces", "leading_whitespace", "carriage_returns"])
def test_check_verbose_prints_the_pattern_git_prints_for_spaces_and_escapes(name: str, tmp_path: Path) -> None:
    # -v shows the pattern the way git stored it: trailing spaces cut, leading spaces kept.
    gitignores, files = SCENARIOS[name]
    _init_repo(tmp_path)
    _materialise(tmp_path, files, gitignores)
    payload = "\0".join(files) + "\0"

    git, ours = _run_both(tmp_path, ["-v", "-z", "--stdin"], ["-v", "-z", "--stdin"], payload)

    assert ours == git


@pytest.mark.os_posix
def test_check_verbose_zero_separates_every_field_like_git(tmp_path: Path) -> None:
    # git -v -z writes <source> NUL <line> NUL <pattern> NUL <path> NUL, not the colon/tab form.
    _init_repo(tmp_path)
    _materialise(tmp_path, _VERBOSE_FILES, _VERBOSE_TREE)
    payload = "\0".join(_VERBOSE_FILES) + "\0"

    git, ours = _run_both(tmp_path, ["-v", "-z", "--stdin"], ["-v", "-z", "--stdin"], payload)

    assert ours == git


# --- the README's rule-line example is true for igittigitt and for git ---------

_README = Path(__file__).resolve().parents[1] / "README.md"
_README_HEADING = "### Spaces, backslashes and comments in rule lines"


@dataclass(frozen=True)
class _ReadmeExample:
    """The rule lines, base path and ``match`` claims of the README's rule-line example."""

    rule_lines: list[str]
    base_path: str
    claims: list[tuple[str, bool]]  # (name relative to base_path, claimed match result)


def _literal_str(node: ast.expr) -> str:
    value = ast.literal_eval(node)
    assert isinstance(value, str), f"expected a string literal, got {value!r}"
    return value


def _readme_example() -> _ReadmeExample:
    section = _README.read_text(encoding="utf-8").split(_README_HEADING, 1)[1]
    found = re.search(r"```python\n(.*?)```", section, flags=re.DOTALL)
    assert found is not None, "the README section has no python block"
    block = found.group(1)
    tree = ast.parse(block)
    loop = next(node for node in tree.body if isinstance(node, ast.For))
    assert isinstance(loop.iter, ast.List)
    add_rule = loop.body[0]
    assert isinstance(add_rule, ast.Expr) and isinstance(add_rule.value, ast.Call)
    base_path = _literal_str(add_rule.value.keywords[0].value)
    source_lines = block.splitlines()
    claims: list[tuple[str, bool]] = []
    for node in tree.body:
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            path = _literal_str(node.value.args[0])
            verdict = source_lines[node.lineno - 1].rsplit("# ", 1)[1].split()[0]
            claims.append((path.removeprefix(base_path + "/"), verdict == "True"))
    return _ReadmeExample([_literal_str(element) for element in loop.iter.elts], base_path, claims)


@pytest.mark.os_posix
def test_readme_rule_line_example_claims_what_igittigitt_returns() -> None:
    example = _readme_example()
    parser = igittigitt.IgnoreParser()
    for line in example.rule_lines:
        parser.add_rule(line, base_path=example.base_path)

    wrong = [name for name, claim in example.claims if parser.match(f"{example.base_path}/{name}") is not claim]

    assert len(example.claims) >= 10, "the README example lost its match lines"
    assert not wrong, f"the README claims the wrong result for {wrong}"


@pytest.mark.os_posix
def test_readme_rule_line_example_matches_git(tmp_path: Path) -> None:
    example = _readme_example()
    names = [name for name, _claim in example.claims]

    _assert_matches_git(tmp_path, {".gitignore": "\n".join(example.rule_lines) + "\n"}, names)
