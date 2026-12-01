"""The string paths on the match hot path must spell every path and parent exactly as pathlib does.

Matching keys rules and caches by ``Path.as_posix()``. The hot path builds the same text with
string operations instead, so these tests use ``pathlib`` as the oracle, for both flavours on
every OS: ``PureWindowsPath`` and ``PurePosixPath`` need no real file system.
"""

from __future__ import annotations

import pathlib

import pytest

import igittigitt
from igittigitt.igittigitt import _absolute_native, _BaseParser, _posix_form, _posix_parent

# Normalised absolute paths, as os.path.abspath returns them on each OS.
_WINDOWS_ABSOLUTE = [
    "C:\\", "C:\\a", "C:\\a\\b", "c:\\a\\b c\\d.txt", "D:\\a b\\.hidden", "1:\\a", "C:\\a\\b. ",
    "\\\\server\\share", "\\\\server\\share\\", "\\\\server\\share\\x", "\\\\server\\share\\x\\y",
    "\\\\?\\C:\\x\\y", "\\\\?\\UNC\\server\\share\\x", "\\\\.\\pipe\\name",
]  # fmt: skip
_POSIX_ABSOLUTE = ["/", "/a", "/a/b", "/a b/.c", "//", "//a", "//a/b/c", "/a\\b/c"]


def _chain(posix: str, *, windows: bool) -> list[str]:
    chain = [posix]
    while (parent := _posix_parent(chain[-1], windows=windows)) != chain[-1]:
        chain.append(parent)
        assert len(chain) < 64, chain
    return chain


def _oracle_chain(path: pathlib.PurePath) -> list[str]:
    return [path.as_posix(), *(parent.as_posix() for parent in path.parents)]


@pytest.mark.parametrize("absolute", _WINDOWS_ABSOLUTE)
def test_windows_paths_and_parents_are_spelled_as_pathlib_spells_them(absolute: str) -> None:
    oracle = pathlib.PureWindowsPath(absolute)
    posix = _posix_form(absolute, windows=True)
    assert posix == oracle.as_posix()
    assert _chain(posix, windows=True) == _oracle_chain(oracle)


@pytest.mark.parametrize("absolute", _POSIX_ABSOLUTE)
def test_posix_paths_and_parents_are_spelled_as_pathlib_spells_them(absolute: str) -> None:
    oracle = pathlib.PurePosixPath(absolute)
    posix = _posix_form(absolute, windows=False)
    assert posix == oracle.as_posix()
    assert _chain(posix, windows=False) == _oracle_chain(oracle)


@pytest.mark.parametrize("given", ["x", "x/y/", "~", "a/./b/../c", "."])
def test_the_native_path_is_what_pathlib_resolved_before(given: str) -> None:
    expected = _BaseParser._expand_base_path(given)  # the Path the hot path used to build
    assert _absolute_native(given) == str(expected)
    assert _absolute_native(pathlib.PurePath(given)) == str(expected)


def test_bytes_are_refused_with_the_error_pathlib_gave() -> None:
    with pytest.raises(TypeError) as before:
        _BaseParser._expand_base_path(b"x")  # type: ignore[arg-type]
    with pytest.raises(TypeError) as now:
        igittigitt.IgnoreParser().match(b"x")  # type: ignore[arg-type]
    assert str(now.value) == str(before.value)
    with pytest.raises(TypeError) as include:
        igittigitt.IncludeParser().match(b"x")  # type: ignore[arg-type]
    assert str(include.value) == str(before.value)
