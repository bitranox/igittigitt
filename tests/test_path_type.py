"""Whether a path counts as a directory: git's rule, and the caller-supplied ``is_dir``.

git treats a path as a directory when it ends in ``/`` or when ``lstat`` finds a directory on
disk; anything else, a missing path or a symlink to a directory included, is a file. Rules that
end in ``/`` (``build/``) match directories only, so this decides them. The git cases below are
checked against ``git check-ignore --no-index`` itself.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from typing import TYPE_CHECKING

import pytest

import igittigitt
from igittigitt.adapters.cli import cli
from igittigitt.adapters.cli.exit_codes import ExitCode

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from click.testing import CliRunner

_GIT = shutil.which("git")


def _git_env() -> dict[str, str]:
    return {
        **os.environ,
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_SYSTEM": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
    }


def _git_says_ignored(root: Path, token: str) -> bool:
    assert _GIT is not None
    subprocess.run([_GIT, "init", "-q", str(root)], check=True, env=_git_env())
    result = subprocess.run(
        [_GIT, "-C", str(root), "check-ignore", "-q", "--no-index", token],
        capture_output=True,
        env=_git_env(),
        check=False,
    )
    assert result.returncode in (0, 1), result.stderr
    return result.returncode == 0


def _layout(root: Path) -> None:
    """``build`` is a directory, ``logs`` a file, ``gone`` does not exist; all three rules are dir-only."""
    (root / ".gitignore").write_text("build/\nlogs/\ngone/\n", encoding="utf-8")
    (root / "build").mkdir()
    (root / "logs").write_text("x", encoding="utf-8")


def _parser(root: Path) -> igittigitt.IgnoreParser:
    parser = igittigitt.IgnoreParser()
    parser.parse_rule_file(root / ".gitignore", base_dir=root)
    return parser


# (token as typed, ignored by git) - measured with git check-ignore --no-index
_GIT_CASES = [
    ("build", True),  # an existing directory counts without a slash
    ("build/", True),
    ("logs", False),  # an existing file is not a directory ...
    ("logs/", True),  # ... unless the caller writes the slash
    ("gone", False),  # a missing path is a file
    ("gone/", True),  # ... unless written with a slash
]


@pytest.mark.os_agnostic
@pytest.mark.parametrize(("token", "expected"), _GIT_CASES)
def test_directory_detection_follows_git(tmp_path: Path, token: str, expected: bool) -> None:
    _layout(tmp_path)
    assert _parser(tmp_path).match(f"{tmp_path.as_posix()}/{token}") is expected


@pytest.mark.os_agnostic
@pytest.mark.skipif(_GIT is None, reason="git not installed")
@pytest.mark.parametrize(("token", "expected"), _GIT_CASES)
def test_expected_values_are_what_git_answers(tmp_path: Path, token: str, expected: bool) -> None:
    _layout(tmp_path)
    assert _git_says_ignored(tmp_path, token) is expected


@pytest.mark.os_posix
@pytest.mark.skipif(sys.platform == "win32", reason="symlinks need extra privileges on Windows")
def test_a_symlink_to_a_directory_is_not_a_directory(tmp_path: Path) -> None:
    (tmp_path / ".gitignore").write_text("link/\n", encoding="utf-8")
    (tmp_path / "real").mkdir()
    (tmp_path / "link").symlink_to(tmp_path / "real", target_is_directory=True)
    assert _parser(tmp_path).match(tmp_path / "link") is False
    if _GIT is not None:
        assert _git_says_ignored(tmp_path, "link") is False


@pytest.mark.os_agnostic
@pytest.mark.parametrize(
    ("name", "is_dir", "expected"),
    [
        ("gone", True, True),  # missing on disk, the caller says directory
        ("build", False, False),  # a directory on disk, the caller says file: the caller wins
        ("logs", True, True),
        ("logs", False, False),
    ],
)
def test_a_caller_supplied_is_dir_wins_over_the_disk(tmp_path: Path, name: str, is_dir: bool, expected: bool) -> None:
    _layout(tmp_path)
    parser = _parser(tmp_path)
    assert parser.match(tmp_path / name, is_dir=is_dir) is expected
    ignored, rule = parser.match_with_rule(tmp_path / name, is_dir=is_dir)
    assert ignored is expected
    assert (rule is not None) is expected


@pytest.mark.os_agnostic
def test_include_parser_takes_the_slash_and_is_dir(tmp_path: Path) -> None:
    parser = igittigitt.IncludeParser()
    parser.add_rule("src/**/*.py", tmp_path)
    missing_dir = tmp_path / "src" / "pkg"
    # a missing path is a leaf, so nothing is kept to descend into ...
    assert parser.match(missing_dir) is False
    # ... unless the caller says it is a directory, with the slash or with is_dir
    assert parser.match(f"{missing_dir.as_posix()}/") is True
    assert parser.match(missing_dir, is_dir=True) is True
    (tmp_path / "src" / "pkg").mkdir(parents=True)
    assert parser.match(missing_dir, is_dir=False) is False


@pytest.mark.os_agnostic
def test_check_cli_reads_the_trailing_slash(
    cli_runner: CliRunner, production_factory: Callable[[], object], tmp_path: Path
) -> None:
    _layout(tmp_path)
    result = cli_runner.invoke(cli, ["check", "-C", str(tmp_path), "gone", "gone/", "logs"], obj=production_factory)
    assert result.stdout.split() == ["gone/"]
    assert result.exit_code == ExitCode.SUCCESS


@pytest.mark.os_agnostic
def test_filter_cli_reads_the_trailing_slash(
    cli_runner: CliRunner, production_factory: Callable[[], object], tmp_path: Path
) -> None:
    _layout(tmp_path)
    result = cli_runner.invoke(
        cli,
        ["filter", "-C", str(tmp_path), "-f", str(tmp_path / ".gitignore"), "gone", "gone/", "logs/"],
        obj=production_factory,
    )
    assert result.stdout.split() == ["gone"]
    assert result.exit_code == ExitCode.SUCCESS
