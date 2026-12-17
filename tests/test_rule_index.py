"""The rule index and the pruned rule-file discovery give the answers of a plain reverse scan.

``_RuleIndex`` looks most rules up by the path's last segment instead of testing every rule, and
discovery no longer walks into excluded directories. Both are speed changes only: the reference
here is the scan the parsers used before, the last rule whose glob matches the path, and every
answer must equal it. On Windows the globs ignore case, so the same tests cover that branch there.
"""

from __future__ import annotations

import os
import random
import re
import sys
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
import wcmatch.glob  # type: ignore

import igittigitt
from igittigitt.igittigitt import (
    _WCMATCH_FLAGS,
    IgnoreRule,
    _folds_case_like_git,
    _globmatch,
    _haystack,
    _lower_ascii,
    _required_literal,
    _scan_needle,
)

if TYPE_CHECKING:
    from collections.abc import Generator

_SEGMENT_PATTERNS = [
    "a", "ab", "x.py", "*.py", "*.PY", "*", "?b", "a*", "*b", "[ab]", "[!a]*", "\\*x", "**", "x[1]",
    "node_modules", "Build", ".hidden", "*.tar.gz", "tar.gz", "kelvin", "k*", "*elvin", "\\!x", "a\\ ",
    chr(0xC4), chr(0xE4) + "*",
]  # fmt: skip
_NAMES = [
    "a", "b", "ab", "x.py", "y.PY", "node_modules", "build", "Build", ".hidden", "*x", "!x", "x[1]",
    "c.tar.gz", "tar.gz", "abc", "kelvin", "KELVIN", chr(0x212A) + "elvin", chr(0xC4), chr(0xE4) + "b", "a ",
]  # fmt: skip


def _reference_last_rule(rules: list[IgnoreRule], path: str, *, is_file: bool, fold_case: bool) -> IgnoreRule | None:
    compared = _lower_ascii(path) if fold_case else path
    for rule in reversed(rules):
        if (rule.match_file or not is_file) and _globmatch(compared, rule.pattern_glob):
            return rule
    return None


def _random_pattern(rnd: random.Random) -> str:
    pattern = "/".join(rnd.choice(_SEGMENT_PATTERNS) for _ in range(rnd.choice((1, 1, 1, 2, 3))))
    if rnd.random() < 0.15:
        pattern = "/" + pattern
    if rnd.random() < 0.2:
        pattern += "/"
    if rnd.random() < 0.15:
        pattern = "!" + pattern
    return pattern


def _random_parser(rnd: random.Random, base: Path, *, fold_case: bool) -> igittigitt.IgnoreParser:
    parser = igittigitt.IgnoreParser(fold_case=fold_case)
    for _ in range(rnd.randint(1, 14)):
        parser.add_rule(_random_pattern(rnd), base / rnd.choice(("", "", "a", "a/b")))
    return parser


def _random_path(rnd: random.Random, base: Path) -> str:
    return (base.joinpath(*(rnd.choice(_NAMES) for _ in range(rnd.randint(1, 4))))).as_posix()


@pytest.mark.parametrize(("platform", "folds"), [("darwin", True), ("linux", False), ("win32", False)])
def test_case_is_folded_like_git_on_macos_only(platform: str, folds: bool) -> None:
    # on Windows wcmatch ignores case itself
    assert _folds_case_like_git(platform) is folds


def test_only_ascii_letters_are_lowered() -> None:
    assert _lower_ascii("A/Bc.TXT") == "a/bc.txt"
    others = chr(0xC4) + chr(0x212A) + chr(0x130)
    assert _lower_ascii("X" + others) == "x" + others


@pytest.mark.parametrize("fold_case", [False, True])
def test_the_index_finds_the_rule_a_reverse_scan_finds(tmp_path: Path, fold_case: bool) -> None:
    rnd = random.Random(20261130)
    compared = 0
    for _ in range(400):
        parser = _random_parser(rnd, tmp_path, fold_case=fold_case)
        for _ in range(25):
            path = _random_path(rnd, tmp_path)
            for is_file in (True, False):
                expected = _reference_last_rule(parser.rules, path, is_file=is_file, fold_case=fold_case)
                assert parser._last_matching_rule(path, is_file=is_file) is expected, (path, is_file)
                compared += 1
    assert compared == 400 * 25 * 2


@pytest.mark.parametrize("fold_case", [False, True])
def test_an_include_parser_keeps_what_a_reverse_scan_keeps(tmp_path: Path, fold_case: bool) -> None:
    rnd = random.Random(7)
    for _ in range(200):
        patterns = [(_random_pattern(rnd), tmp_path / rnd.choice(("", "a"))) for _ in range(rnd.randint(1, 10))]
        parser = igittigitt.IncludeParser(fold_case=fold_case)
        for pattern, base in patterns:
            parser.add_rule(pattern, base)
        for _ in range(20):
            path = _random_path(rnd, tmp_path)
            expected = _reference_last_rule(parser.rules, path, is_file=True, fold_case=fold_case)
            found = parser._highest_match(path, is_file=True)
            assert (found[1] if found else None) is expected, path


@pytest.mark.parametrize(
    ("glob", "literal"),
    [
        ("/base/**/node_modules", "node_modules"),
        ("/base/.yarn/*", ".yarn"),
        ("/base/**/*.py[codz]", ".py"),
        ("/base/[Dd]ebug/x64", "x64"),
        ("/base/**/[Dd]ebug", "ebug"),
        ("/base/**/[Ww][Ii][Nn]32", "32"),
        ("/base/**/x[1]", "x"),
        ("/base/**/[!a]*", "base"),  # a set that is not plain letters or digits hides the rest of its segment
        ("/base/**/[a-z]b", "base"),
        ("/base/**/a\\*b", "a*b"),  # an escaped star is a literal star
        ("/base/**/*", "base"),
        ("*", ""),
        ("x\\", "x"),  # a lone trailing backslash adds nothing to the run before it
        ("\\", ""),
        ("/base/a\\\\b", "b"),  # an escaped backslash ends the run: a separator on Windows
    ],
)
def test_the_required_literal_is_the_last_plain_run_of_one_segment(glob: str, literal: str) -> None:
    assert _required_literal(glob) == literal


_PROPERTY_SEGMENTS = [
    "[Bb]in", "[Dd]ebug", "*.py[cod]", "[ab]c", "x[!y]z", "[]a]b", "a\\*b", "k*", "*elvin", "x64", "**",
    "*.HxT", ".yarn", "*", "?b", chr(0xC4), "s*",
]  # fmt: skip
_PROPERTY_NAMES = [
    "Bin", "bin", "BIN", "debug", "DEBUG", "x.pyc", "x.PYC", "bc", "Ac", "xaz", "]b", "a*b", "kelvin", "KELVIN",
    chr(0x212A) + "elvin", "x64", "X64", "y.hxt", ".yarn", ".YARN", "ab", chr(0xE4), chr(0x17F) + "x",
]  # fmt: skip


@pytest.mark.parametrize("case_insensitive", [False, True])
def test_a_path_the_regex_matches_holds_the_required_literal(case_insensitive: bool) -> None:
    """The scan skips a rule's regex when the path lacks its literal; that may never skip a real match."""
    # the base holds no letter a needle can be: under "/base/" a needle "s" is always found
    # name the case mode in both arms: wcmatch ignores case by default on Windows, so a bare
    # "no IGNORECASE" there still builds a case-insensitive regex
    flags = _WCMATCH_FLAGS | (wcmatch.glob.IGNORECASE if case_insensitive else wcmatch.glob.CASE)
    rnd = random.Random(1130)
    matched = 0
    for _ in range(6000):
        glob = "/q/" + "/".join(rnd.choice(_PROPERTY_SEGMENTS) for _ in range(rnd.randint(1, 3)))
        path = "/q/" + "/".join(rnd.choice(_PROPERTY_NAMES) for _ in range(rnd.randint(1, 3)))
        if re.compile(wcmatch.glob.translate([glob], flags=flags)[0][0]).match(path) is None:
            continue
        matched += 1
        needle = _scan_needle(glob, case_insensitive)
        haystack = _haystack(path, case_insensitive)
        assert not needle or haystack is None or needle in haystack, (glob, path)
    assert matched > 150


def test_a_rule_added_after_a_match_is_seen(tmp_path: Path) -> None:
    parser = igittigitt.IgnoreParser()
    parser.add_rule("*.log", tmp_path)
    assert parser.match(tmp_path / "app.log")
    parser.add_rule("!app.log", tmp_path)
    assert not parser.match(tmp_path / "app.log")


def test_rules_changed_directly_are_seen(tmp_path: Path) -> None:
    """``rules`` is a public list: a replaced list or a replaced last rule must not answer from the old index."""
    parser = igittigitt.IgnoreParser()
    parser.add_rule("*.log", tmp_path)
    parser.add_rule("*.tmp", tmp_path)
    assert parser.match(tmp_path / "x.log")

    replacement = igittigitt.IgnoreParser()
    replacement.add_rule("!x.log", tmp_path)
    parser.rules[-1] = replacement.rules[0]
    assert not parser.match(tmp_path / "x.log")

    other = igittigitt.IgnoreParser()
    other.add_rule("*.txt", tmp_path)
    parser.rules = [other.rules[0], *parser.rules[1:]]  # a new list, same length, same last rule
    assert parser.match(tmp_path / "x.txt")

    parser.rules = []
    assert not parser.match(tmp_path / "x.tmp")


class _ScandirRecorder:
    """Collects the directories ``os.scandir`` lists while recording; an audit hook cannot be removed."""

    def __init__(self) -> None:
        self.listed: list[str] | None = None

    def __call__(self, event: str, args: tuple[object, ...]) -> None:
        if event == "os.scandir" and self.listed is not None:
            self.listed.append(os.fsdecode(args[0]))  # type: ignore[arg-type]


_recorder = _ScandirRecorder()
sys.addaudithook(_recorder)


@contextmanager
def _directories_listed() -> Generator[list[str], None, None]:
    _recorder.listed = listed = []
    try:
        yield listed
    finally:
        _recorder.listed = None


def _write(path: Path, text: str = "") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_discovery_does_not_list_an_excluded_directory(tmp_path: Path) -> None:
    _write(tmp_path / ".gitignore", "node_modules/\n")
    for package in range(5):
        _write(tmp_path / "node_modules" / f"pkg{package}" / "lib" / "index.js")
        _write(tmp_path / "node_modules" / f"pkg{package}" / ".gitignore", "*.js\n")
    _write(tmp_path / "src" / ".gitignore", "*.pyc\n")

    parser = igittigitt.IgnoreParser()
    with _directories_listed() as listed:
        parser.parse_rule_files(tmp_path, add_default_patterns=False)

    assert listed, "the audit hook saw no directory listing at all"
    assert not [d for d in listed if "node_modules" in Path(d).parts], listed
    assert {rule.source_file for rule in parser.rules} == {tmp_path / ".gitignore", tmp_path / "src" / ".gitignore"}


def test_discovery_reads_rule_files_shallow_first_then_by_path(tmp_path: Path) -> None:
    """os.walk visits directories in listing order; the rules must still come in git's order."""
    for relative in (
        "a/sub/.gitignore",
        "a-b/.gitignore",
        "a/.gitignore",
        "b/.gitignore",
        ".gitignore",
        "a/sub2/x/.gitignore",
    ):
        _write(tmp_path / relative, f"from-{relative.replace('/', '_')}\n")

    parser = igittigitt.IgnoreParser()
    parser.parse_rule_files(tmp_path, add_default_patterns=False)

    sources = [rule.source_file for rule in parser.rules]
    assert sources == sorted(sources, key=lambda p: (len(p.parts), str(p)))  # type: ignore[union-attr]
    assert len(sources) == 6


def test_discovery_reads_nothing_below_a_base_the_held_rules_exclude(tmp_path: Path) -> None:
    _write(tmp_path / "project" / ".gitignore", "*.tmp\n")
    parser = igittigitt.IgnoreParser()
    parser.add_rule("project/", tmp_path)
    parser.parse_rule_files(tmp_path / "project", add_default_patterns=False)
    assert [rule.pattern_original for rule in parser.rules] == ["project/"]


@pytest.mark.parametrize("pattern", ["*", "sub/*"])
def test_a_rule_matching_a_rule_file_itself_does_not_stop_it_being_read(tmp_path: Path, pattern: str) -> None:
    _write(tmp_path / ".gitignore", f"{pattern}\n!sub/\n")
    _write(tmp_path / "sub" / ".gitignore", "*.log\n")
    parser = igittigitt.IgnoreParser()
    parser.parse_rule_files(tmp_path, add_default_patterns=False)
    assert tmp_path / "sub" / ".gitignore" in {rule.source_file for rule in parser.rules}


def test_rules_reordered_after_discovery_are_not_answered_from_the_walk_order(tmp_path: Path) -> None:
    """The walk reads a, a/sub, b, b/sub; git's order is a, b, a/sub, b/sub, with the same last rule."""
    for directory, pattern in (("a", "fa"), ("a/sub", "fs"), ("b", "fb"), ("b/sub", "ft")):
        _write(tmp_path / directory / ".gitignore", f"{pattern}\n")
        _write(tmp_path / directory / pattern)
    # a directory below the last rule file, so the walk asks the index once more after reading it
    _write(tmp_path / "b" / "sub" / "deeper" / "keep.txt")

    parser = igittigitt.IgnoreParser()
    parser.parse_rule_files(tmp_path, add_default_patterns=False)

    for directory, pattern in (("a", "fa"), ("a/sub", "fs"), ("b", "fb"), ("b/sub", "ft")):
        ignored, rule = parser.match_with_rule(tmp_path / directory / pattern)
        assert ignored
        assert rule is not None and rule.source_file == tmp_path / directory / ".gitignore", (directory, rule)
