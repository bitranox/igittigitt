"""The pydantic-core and stdlib readers give the same answers, so ``--set`` values coerce alike."""

from __future__ import annotations

import importlib
import math
import sys
import sysconfig
from typing import TYPE_CHECKING

import pytest

from igittigitt.adapters.config.json_value import JsonValueError, read_with_pydantic_core, read_with_stdlib
from igittigitt.adapters.config.overrides import coerce_value

if TYPE_CHECKING:
    from collections.abc import Callable

# Every input where stdlib json, pydantic-core and orjson differ by default, plus ordinary values and syntax
# errors as controls. Built as plain strings so the corpus is the same on every interpreter.
_CORPUS: tuple[str, ...] = (
    "true",
    "false",
    "null",
    "42",
    "-0",
    "-0.0",
    "3.14",
    "1e5",
    "1E-7",
    '"text"',
    '"caf\\u00e9"',
    '"a\\ud83d\\ude00b"',
    '"a' + chr(0xDCFF) + 'b"',
    '{"k' + chr(0xDCFF) + '": 1}',
    '{"a": [1, {"b": null}]}',
    '{"a": 1, "a": 2}',
    " \t[1]\n",
    "NaN",
    "Infinity",
    "-Infinity",
    '{"a": NaN}',
    "[1, Infinity]",
    "1e400",
    "-1e400",
    "[1e400]",
    '"\\ud800"',
    '"a\\udcffb"',
    '{"\\udc80": 1}',
    str(2**64 - 1),
    str(2**64),
    str(-(2**63)),
    str(-(2**63) - 1),
    "1" * 25,
    "1" * 5000,
    "[" * 1024 + "]" * 1024,
    "[" * 1025 + "]" * 1025,
    '{"a":' * 1024 + "1" + "}" * 1024,
    '{"a":' * 1025 + "1" + "}" * 1025,
    "[" * 1500 + "]" * 1500,
    "01",
    "1.",
    ".5",
    "+1",
    "0x10",
    "1_000",
    "tru",
    "[1,]",
    "",
    "DEBUG",
)


def _outcome(read: Callable[[str], object], text: str) -> tuple[str, object]:
    """Return what a reader makes of *text*: the value, or that it refused."""
    try:
        value = read(text)
    except JsonValueError:
        return ("refused", None)
    return ("value", value)


def _describe(outcome: tuple[str, object]) -> str:
    """Name an outcome without its repr, which a value nested past the recursion limit cannot give."""
    kind, value = outcome
    return kind if kind == "refused" else f"{kind} of type {type(value).__name__}"


def _nests_past_the_recursion_limit(text: str) -> bool:
    """Tell whether stdlib json on Python 3.10/3.11 would stop at the recursion limit on *text*."""
    return sys.version_info < (3, 12) and text.count("[") + text.count("{") > sys.getrecursionlimit() - 100


def _same(left: tuple[str, object], right: tuple[str, object]) -> bool:
    """Compare two outcomes by kind, type and value."""
    if left[0] != right[0]:
        return False
    a, b = left[1], right[1]
    if isinstance(a, float) and isinstance(b, float):
        return a == b or (math.isnan(a) and math.isnan(b))
    return type(a) is type(b) and a == b


@pytest.mark.os_agnostic
@pytest.mark.parametrize("text", _CORPUS, ids=lambda text: text if len(text) <= 24 else f"{text[:12]}..len{len(text)}")
def test_the_pydantic_core_reader_answers_as_the_stdlib_reader_does(text: str) -> None:
    if _nests_past_the_recursion_limit(text):
        # Python 3.10/3.11 parse JSON recursively and stop near 1000 levels, below the 1024 the
        # rules allow, so there the stdlib reader refuses these as nested too deep.
        pytest.skip("stdlib json on Python 3.10/3.11 stops at the recursion limit")
    expected = _outcome(read_with_stdlib, text)
    actual = _outcome(read_with_pydantic_core, text)
    assert _same(actual, expected), f"pydantic-core {_describe(actual)} != stdlib {_describe(expected)}"


@pytest.mark.os_agnostic
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("NaN", "NaN"),
        ("Infinity", "Infinity"),
        ("1e400", "1e400"),
        ('"\\ud800"', '"\\ud800"'),
        (str(2**64), float(2**64)),
        ("[" * 1025 + "]" * 1025, "[" * 1025 + "]" * 1025),
        ("42", 42),
        ("DEBUG", "DEBUG"),
        ("a" + chr(0xDCFF) + "b", "a" + chr(0xDCFF) + "b"),
    ],
    ids=["nan", "infinity", "1e400", "lone-surrogate", "big-int", "too-deep", "int", "word", "raw-surrogate"],
)
def test_coerce_value_keeps_the_released_answers(text: str, expected: object) -> None:
    # The answers earlier releases gave with orjson, which the rules keep.
    assert coerce_value(text) == expected


@pytest.mark.os_agnostic
@pytest.mark.skipif(not sysconfig.get_config_var("Py_GIL_DISABLED"), reason="a free-threaded build only")
def test_the_gil_stays_off_after_igittigitt_and_its_cli_load() -> None:
    # A dependency without free-threading support turns the GIL back on when imported. Run this
    # WITHOUT PYTHON_GIL=0 or -X gil=0: forcing the GIL off makes the check assert nothing.
    if sys.version_info < (3, 13):
        # Free-threaded builds start at 3.13, as does sys._is_gil_enabled; the guard also lets
        # the type checker accept the call when it checks against an older Python.
        pytest.skip("no free-threaded build before Python 3.13")
    importlib.import_module("igittigitt.adapters.cli.main")

    assert sys._is_gil_enabled() is False
