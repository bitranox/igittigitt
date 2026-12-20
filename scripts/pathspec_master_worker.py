# /// script
# requires-python = ">=3.10"
# dependencies = ["pathspec @ git+https://github.com/cpburnz/python-pathspec@2652cc449c08370a395764594b46a78d5b4ad139"]
# ///
"""Answer for pathspec at the commit this header pins, for ``compare_git_compat.py``.

pip installs one pathspec per environment, so ``compare_git_compat.py`` measures its "pathspec
master" column through this script, which ``uv run --script`` runs in an environment of its own.
pathspec matches strings and never looks at the disk, so the rules and the paths are all it needs.

It reads a JSON list of ``[rules, path]`` pairs on stdin and writes one JSON object to stdout:
``commit``, the git commit of the pathspec it imported (``null`` for a release from an index),
``version``, pathspec's own version string, and ``answers``, one of ``"ignored"``,
``"not ignored"`` or ``"error"`` per pair.

Exit codes: 0 answered, 2 the input is not a list of pairs.
"""

from __future__ import annotations

import importlib
import json
import sys
from importlib.metadata import distributions
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

if TYPE_CHECKING:
    from collections.abc import Sequence

EXIT_OK, EXIT_BAD_INPUT = 0, 2


class _PathSpec(Protocol):
    def match_file(self, file: str) -> bool: ...


class _GitIgnoreSpec(Protocol):
    def from_lines(self, lines: Sequence[str]) -> _PathSpec: ...


def installed_commit(module_file: str) -> str | None:
    """The git commit of the pathspec distribution that holds *module_file*.

    The version string cannot tell master from the release before it, so the commit comes from the
    ``direct_url.json`` the installer wrote. Only the distribution beside the imported module is
    read: another pathspec elsewhere on ``sys.path`` is not the one that answered.
    """
    site = Path(module_file).resolve().parent.parent
    for dist in distributions(path=[str(site)]):
        if dist.metadata["Name"].lower() != "pathspec":
            continue
        loaded: object = json.loads(dist.read_text("direct_url.json") or "{}")
        record = cast("dict[str, object]", loaded) if isinstance(loaded, dict) else {}
        vcs = record.get("vcs_info")
        commit = cast("dict[str, object]", vcs).get("commit_id") if isinstance(vcs, dict) else None
        return commit if isinstance(commit, str) else None
    return None


def answer(spec: _GitIgnoreSpec, rules: Sequence[str], path: str) -> str:
    """pathspec's answer for *path* under *rules*, in the words of the README table."""
    # A library that raises on a rule or a path is a result of the comparison, whatever it raises.
    try:
        return "ignored" if spec.from_lines(rules).match_file(path) else "not ignored"
    except Exception:
        return "error"


def _pair(item: object) -> tuple[list[str], str]:
    fields = cast("list[object]", item) if isinstance(item, list) else []
    match fields:
        case [rules_field, str() as path] if isinstance(rules_field, list):
            rules = cast("list[object]", rules_field)
            if all(isinstance(rule, str) for rule in rules):
                return [str(rule) for rule in rules], path
        case _:
            pass
    raise ValueError(f"not a [rules, path] pair: {item!r}")


def read_pairs(raw: bytes) -> list[tuple[list[str], str]]:
    """The ``[rules, path]`` pairs of the request.

    Raises:
        ValueError: The request is not a JSON list of such pairs.
    """
    loaded: object = json.loads(raw)
    if not isinstance(loaded, list):
        raise ValueError("the request is not a JSON list")
    return [_pair(item) for item in cast("list[object]", loaded)]


def main() -> int:
    """Answer the pairs on stdin and print the reply."""
    try:
        pairs = read_pairs(sys.stdin.buffer.read())
    except ValueError as exc:
        sys.stderr.write(f"pathspec worker: {exc}\n")
        return EXIT_BAD_INPUT
    pathspec = importlib.import_module("pathspec")
    spec = cast("_GitIgnoreSpec", pathspec.GitIgnoreSpec)
    reply = {
        "commit": installed_commit(str(pathspec.__file__)),
        "version": str(pathspec.__version__),
        "answers": [answer(spec, rules, path) for rules, path in pairs],
    }
    # ASCII JSON: the console encoding of a Windows pipe cannot garble it.
    sys.stdout.buffer.write(json.dumps(reply).encode("ascii") + b"\n")
    return EXIT_OK


if __name__ == "__main__":
    raise SystemExit(main())
