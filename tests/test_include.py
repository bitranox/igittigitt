"""Tests for the directory-aware include/whitelist mode."""

from __future__ import annotations

import shutil
from typing import TYPE_CHECKING

import pytest

import igittigitt

if TYPE_CHECKING:
    from pathlib import Path


def _build_tree(root: Path) -> None:
    (root / "src" / "pkg").mkdir(parents=True)
    (root / "docs").mkdir()
    (root / "src" / "main.py").write_text("x", encoding="utf-8")
    (root / "src" / "pkg" / "deep.py").write_text("x", encoding="utf-8")
    (root / "src" / "notes.txt").write_text("x", encoding="utf-8")
    (root / "docs" / "guide.md").write_text("x", encoding="utf-8")
    (root / "readme.md").write_text("x", encoding="utf-8")


@pytest.mark.os_agnostic
def test_include_copytree_keeps_only_deep_matches(tmp_path: Path) -> None:
    src = tmp_path / "src_tree"
    src.mkdir()
    _build_tree(src)

    inc = igittigitt.IncludeParser()
    inc.add_rule("*.py", src)

    dst = tmp_path / "dst_tree"
    shutil.copytree(src, dst, ignore=inc.shutil_include)

    copied = sorted(p.relative_to(dst).as_posix() for p in dst.rglob("*") if p.is_file())
    assert copied == ["src/main.py", "src/pkg/deep.py"]
    # parent directories were descended into and exist
    assert (dst / "src" / "pkg").is_dir()


@pytest.mark.os_agnostic
def test_include_directory_pattern_keeps_subtree(tmp_path: Path) -> None:
    src = tmp_path / "src_tree"
    src.mkdir()
    _build_tree(src)

    inc = igittigitt.IncludeParser()
    inc.add_rule("docs/", src)

    dst = tmp_path / "dst_tree"
    shutil.copytree(src, dst, ignore=inc.shutil_include)

    copied = sorted(p.relative_to(dst).as_posix() for p in dst.rglob("*") if p.is_file())
    assert copied == ["docs/guide.md"]


@pytest.mark.os_agnostic
def test_include_negation_reexcludes_within_tree(tmp_path: Path) -> None:
    src = tmp_path / "src_tree"
    src.mkdir()
    _build_tree(src)

    inc = igittigitt.IncludeParser()
    inc.add_rule("src/", src)
    inc.add_rule("!*.txt", src)

    dst = tmp_path / "dst_tree"
    shutil.copytree(src, dst, ignore=inc.shutil_include)

    copied = sorted(p.relative_to(dst).as_posix() for p in dst.rglob("*") if p.is_file())
    assert copied == ["src/main.py", "src/pkg/deep.py"]  # notes.txt re-excluded


@pytest.mark.os_agnostic
def test_include_keep_set_invariants(tmp_path: Path) -> None:
    """Completeness + soundness for files: exactly the matching files are kept.

    (Directories may be descended into conservatively for unanchored patterns,
    so a kept directory is not required to contain a matching descendant.)
    """
    src = tmp_path / "src_tree"
    src.mkdir()
    _build_tree(src)

    inc = igittigitt.IncludeParser()
    inc.add_rule("*.py", src)

    kept_files = {p.relative_to(src).as_posix() for p in src.rglob("*") if p.is_file() and inc.match(p)}
    all_py = {p.relative_to(src).as_posix() for p in src.rglob("*.py")}
    assert kept_files == all_py  # every .py kept, nothing else


@pytest.mark.os_posix
@pytest.mark.parametrize("fold_case", [False, True])
@pytest.mark.parametrize("rule", ["SRC/Pkg/*.PY", "/Src/PKG/Deep.py", "Src/**/D*.PY"])
def test_include_ignores_case_for_the_directories_on_the_way_too(tmp_path: Path, rule: str, fold_case: bool) -> None:
    """The directories above a match are decided by other globs than the match itself."""
    src = tmp_path / "Src_Tree"
    src.mkdir()
    _build_tree(src)
    inc = igittigitt.IncludeParser(fold_case=fold_case)
    inc.add_rule(rule, src)

    dst = tmp_path / "dst_tree"
    shutil.copytree(src, dst, ignore=inc.shutil_include)

    copied = [p.relative_to(dst).as_posix() for p in dst.rglob("*") if p.is_file()]
    assert copied == (["src/pkg/deep.py"] if fold_case else [])
    assert inc.match(src / "src" / "pkg") is fold_case


@pytest.mark.os_posix
@pytest.mark.parametrize("fold_case", [False, True])
def test_copytree_leaves_out_what_the_ignore_rules_match_in_another_case(tmp_path: Path, fold_case: bool) -> None:
    src = tmp_path / "Src_Tree"
    src.mkdir()
    _build_tree(src)
    parser = igittigitt.IgnoreParser(fold_case=fold_case)
    parser.add_rule("DOCS/", src)
    parser.add_rule("*.PY", src)

    dst = tmp_path / "dst_tree"
    shutil.copytree(src, dst, ignore=parser.shutil_ignore)

    copied = {p.relative_to(dst).as_posix() for p in dst.rglob("*") if p.is_file()}
    ignored = {"docs/guide.md", "src/main.py", "src/pkg/deep.py"}
    assert copied == {"src/notes.txt", "readme.md"} | (set() if fold_case else ignored)
