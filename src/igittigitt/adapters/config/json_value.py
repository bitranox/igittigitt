"""Read one JSON value with pydantic-core, under the rules igittigitt reads ``--set`` values by.

pydantic-core parses in Rust and ships free-threaded wheels, so every interpreter, 3.14t and 3.15t
included, reads with it. The rules are the answers orjson 3.13 gave, which earlier releases kept:

- ``NaN``, ``Infinity`` and ``-Infinity`` are refused, anywhere in the value.
- A number too large to be finite (``1e400``) is refused.
- Text holding a lone surrogate escape (``"\\ud800"``) is refused.
- An integer outside ``-2**63 .. 2**64-1`` is read as a float.
- A value nesting deeper than 1024 levels is refused.

pydantic-core stops at about 200 levels, so a value nested deeper is read by the stdlib reader under
the same rules. On Python 3.10 and 3.11 that parser stops at Python's recursion limit, about 1000
levels, so there a value 1000 to 1024 levels deep is refused as nested too deep.

Contents:
    * :class:`JsonValueError` - a refused value.
    * :func:`read_json_value` - read one value under the rules.
    * :func:`read_with_pydantic_core` - the reader it uses.
    * :func:`read_with_stdlib` - the reader for values nested past pydantic-core's limit, also
      checked directly by the parity tests.
"""

from __future__ import annotations

import json
import math
from typing import Final, cast

import pydantic_core

__all__ = ["JsonValueError", "read_json_value", "read_with_pydantic_core", "read_with_stdlib"]

#: The integer range read as an int; outside it an integer is read as a float.
_INT_MIN: Final[int] = -(2**63)
_INT_MAX: Final[int] = 2**64 - 1

#: Integer text longer than this is outside the range anyway; keeping it away from int() keeps it
#: away from Python's 4300-digit conversion limit.
_MAX_INT_TEXT: Final[int] = 20

#: A value nesting deeper than this is refused.
_MAX_DEPTH: Final[int] = 1024


class JsonValueError(ValueError):
    """The text is not a JSON value the rules accept."""


def read_with_stdlib(text: str) -> object:
    """Read *text* with stdlib json under the rules above.

    Raises:
        JsonValueError: For text the rules refuse.

    Examples:
        >>> read_with_stdlib('{"a": [1, true, null]}')
        {'a': [1, True, None]}
        >>> read_with_stdlib("18446744073709551616")
        1.8446744073709552e+19
        >>> read_with_stdlib("NaN")
        Traceback (most recent call last):
        ...
        igittigitt.adapters.config.json_value.JsonValueError: NaN is not a JSON value
    """
    try:
        value: object = json.loads(
            text, parse_int=_rule_int, parse_float=_finite_float, parse_constant=_refuse_constant
        )
    except RecursionError as error:
        # Python 3.10/3.11 parse recursively and stop at the recursion limit, about 1000 levels,
        # below the 1024 the rules allow; raising the limit here would change it for the process.
        raise JsonValueError("the value nests too deep") from error
    except ValueError as error:  # json.JSONDecodeError and the refusals of the hooks below
        raise JsonValueError(str(error)) from error
    _refuse_too_deep_or_surrogate(value)
    return value


def _rule_int(text: str) -> int | float:
    """Read an integer literal under the rules: an int inside the 64-bit range, else a float.

    Examples:
        >>> _rule_int("18446744073709551615"), _rule_int("-9223372036854775809")
        (18446744073709551615, -9.223372036854776e+18)
    """
    if len(text) > _MAX_INT_TEXT:
        return _finite_float(text)
    number = int(text)
    return number if _INT_MIN <= number <= _INT_MAX else float(text)


def _finite_float(text: str) -> float:
    """Read a number literal as a float, refusing one too large to be finite."""
    number = float(text)
    if not math.isfinite(number):
        raise ValueError(f"number is infinity when parsed as double: {text[:32]}")
    return number


def _refuse_constant(name: str) -> object:
    """Refuse ``NaN``, ``Infinity`` and ``-Infinity``, which are not JSON."""
    raise ValueError(f"{name} is not a JSON value")


def _refuse_too_deep_or_surrogate(value: object) -> None:
    """Refuse a parsed value nesting deeper than the rules allow, or holding a lone surrogate.

    Walks with an explicit stack, since the value may nest past Python's recursion limit.

    Raises:
        JsonValueError: For either reason.
    """
    pending: list[tuple[object, int]] = [(value, 0)]
    while pending:
        node, depth = pending.pop()
        if isinstance(node, str):
            _refuse_lone_surrogate(node)
            continue
        if not isinstance(node, (dict, list)):
            continue
        if depth + 1 > _MAX_DEPTH:
            raise JsonValueError(f"the value nests deeper than {_MAX_DEPTH} levels")
        if isinstance(node, dict):
            mapping = cast("dict[str, object]", node)
            pending.extend((key, depth + 1) for key in mapping)
            pending.extend((item, depth + 1) for item in mapping.values())
        else:
            pending.extend((item, depth + 1) for item in cast("list[object]", node))


def _refuse_lone_surrogate(text: str) -> None:
    """Refuse text holding an unpaired surrogate, which no UTF-8 text can carry."""
    if text.isascii():
        return
    try:
        text.encode("utf-8")
    except UnicodeEncodeError as error:
        raise JsonValueError("the value holds a lone surrogate escape") from error


#: How a pydantic-core parse error that stopped at its own nesting limit (about 200 levels) begins.
_PYDANTIC_CORE_TOO_DEEP: Final[str] = "recursion limit exceeded"


def read_with_pydantic_core(text: str) -> object:
    """Read *text* with pydantic-core under the rules above, handing deep values to the stdlib reader.

    pydantic-core refuses ``NaN``, ``Infinity`` and a lone surrogate escape itself
    (``allow_inf_nan=False``) but reads ``1e400`` as infinity and an integer of any size exactly,
    so the parsed value is walked for both afterwards. It stops at about 200 levels, below the
    1024 the rules allow, so a value nested deeper is read by :func:`read_with_stdlib`.

    Raises:
        JsonValueError: For text the rules refuse.

    Examples:
        >>> read_with_pydantic_core("18446744073709551616")
        1.8446744073709552e+19
        >>> read_with_pydantic_core("[1e400]")
        Traceback (most recent call last):
        ...
        igittigitt.adapters.config.json_value.JsonValueError: number is infinity when parsed as double
    """
    try:
        # Encoded first: a lone surrogate (an argv or environment byte that is not UTF-8, decoded
        # with surrogateescape) then raises UnicodeEncodeError, a ValueError, and is refused as the
        # stdlib reader refuses it; pydantic-core given the str raises TypeError.
        value: object = pydantic_core.from_json(text.encode("utf-8"), allow_inf_nan=False)
    except ValueError as error:
        if str(error).startswith(_PYDANTIC_CORE_TOO_DEEP):
            return read_with_stdlib(text)
        raise JsonValueError(str(error)) from error
    return _apply_number_rules(value)


def _apply_number_rules(value: object) -> object:
    """Return *value* with an out-of-range integer as a float, refusing an infinite number.

    Containers are changed in place and walked with an explicit stack.

    Raises:
        JsonValueError: For an infinite number.
    """
    if not _is_container(value):
        return _number_rule(value)
    pending: list[object] = [value]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            mapping = cast("dict[str, object]", node)
            for key, item in list(mapping.items()):
                mapping[key] = _visit(item, pending)
        elif isinstance(node, list):
            items = cast("list[object]", node)
            for index, item in enumerate(items):
                items[index] = _visit(item, pending)
    return value


def _is_container(value: object) -> bool:
    # A predicate rather than an inline isinstance: narrowing an object to dict | list leaves their
    # item types unknown, and the callers only route the value.
    return isinstance(value, (dict, list))


def _visit(item: object, pending: list[object]) -> object:
    """Queue a container on *pending*, or return a scalar as :func:`_number_rule` reads it."""
    if _is_container(item):
        pending.append(item)
        return item
    return _number_rule(item)


def _number_rule(value: object) -> object:
    """Read one parsed scalar as the rules do.

    Raises:
        JsonValueError: For an infinite number.
    """
    if isinstance(value, float) and math.isinf(value):
        raise JsonValueError("number is infinity when parsed as double")
    if isinstance(value, int) and not isinstance(value, bool) and not _INT_MIN <= value <= _INT_MAX:
        return float(value)
    return value


def read_json_value(text: str) -> object:
    """Read one JSON value with this interpreter's reader.

    Raises:
        JsonValueError: For text the rules refuse.

    Examples:
        >>> read_json_value("[1, 2.5]")
        [1, 2.5]
    """
    return read_with_pydantic_core(text)
