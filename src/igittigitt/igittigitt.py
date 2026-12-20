# STDLIB
import functools
import os
import pathlib
import platform
import re
import stat
import string
import sys
from collections import OrderedDict
from dataclasses import dataclass
from types import TracebackType
from typing import Any, Union

# EXT
import wcmatch.glob  # type: ignore
from pydantic import BaseModel, ConfigDict, field_validator

# CONF
from .conf_igittigitt import conf_igittigitt

PathLikeOrString = Union[str, "os.PathLike[Any]"]
__all__ = ("IgnoreParser", "IncludeParser")

#: Upper bound for the per-instance directory-decision LRU cache. Keeps memory
#: O(this), not O(#directories), while capturing the locality of a top-down tree
#: walk (copytree / sorted find output), where the active ancestor chain repeats.
_DIR_CACHE_MAX = 8192

#: Sentinel for "key absent" - the cache legitimately stores ``None`` (not pruned).
_CACHE_MISS: Any = object()

#: ``CASE``: wcmatch would ignore case on Windows by itself, with a regex that folds more than git
#: does (see :func:`_lower_ascii`); case is folded like git instead, where ``fold_case`` says so.
_WCMATCH_FLAGS = wcmatch.glob.DOTGLOB | wcmatch.glob.GLOBSTAR | wcmatch.glob.CASE


def _folds_case_like_git(platform: str = sys.platform) -> bool:
    """Whether paths and rules are compared as git compares them with ``core.ignorecase=true``.

    ``git init`` turns that setting on where the file system ignores case, as macOS and Windows
    do by default. git's configuration is not read, so the operating system decides.

    >>> _folds_case_like_git("darwin"), _folds_case_like_git("win32"), _folds_case_like_git("linux")
    (True, True, False)
    """
    return platform in ("darwin", "win32")


#: The one decision for this OS. The parsers and the functions that write rules take it as a
#: parameter, so tests can check both ways on any OS.
_FOLD_CASE = _folds_case_like_git()
_ASCII_TO_LOWER = str.maketrans(string.ascii_uppercase, string.ascii_lowercase)


def _lower_ascii(text: str) -> str:
    """*text* with ``A`` to ``Z`` in lower case and every other character as it is.

    git folds bytes, so only ASCII letters have another case for it: ``str.lower`` and a regex that
    ignores case would also make the Kelvin sign a ``k`` and join the two cases of an umlaut.

    >>> _lower_ascii("Src/README.md")
    'src/readme.md'
    """
    return text.lower() if text.isascii() else text.translate(_ASCII_TO_LOWER)


def _as_compared(text: str, *, fold_case: bool) -> str:
    """*text* as it is compared: in lower case when case is folded, unchanged otherwise."""
    return _lower_ascii(text) if fold_case else text


class _UserIgnoreDirs(BaseModel):
    """The environment variables that locate git's user-level ignore file, read once.

    An empty variable counts as unset, as git treats an empty ``XDG_CONFIG_HOME``. ``HOMEDRIVE``
    and ``HOMEPATH`` stay text: git joins them as plain strings before they name a directory.

    >>> _UserIgnoreDirs(xdg_config_home="", home="/home/u").git_home(is_windows=False).as_posix()
    '/home/u'
    """

    model_config = ConfigDict(frozen=True)

    xdg_config_home: pathlib.Path | None = None
    home: pathlib.Path | None = None
    homedrive: str | None = None
    homepath: str | None = None
    userprofile: pathlib.Path | None = None

    @field_validator("*", mode="before")
    @classmethod
    def _empty_is_unset(cls, value: str | None) -> str | None:
        return value or None

    @classmethod
    def from_environ(cls) -> "_UserIgnoreDirs":
        return cls.model_validate(
            {
                "xdg_config_home": os.environ.get("XDG_CONFIG_HOME"),
                "home": os.environ.get("HOME"),
                "homedrive": os.environ.get("HOMEDRIVE"),
                "homepath": os.environ.get("HOMEPATH"),
                "userprofile": os.environ.get("USERPROFILE"),
            }
        )

    def git_home(self, *, is_windows: bool) -> pathlib.Path | None:
        """The directory git treats as home, or None when it has none.

        ``HOME`` everywhere. On Windows, when ``HOME`` is unset, git for Windows sets it at
        startup (``compat/mingw.c``): to ``HOMEDRIVE`` + ``HOMEPATH`` (plain concatenation) if
        that is an existing directory, otherwise to ``USERPROFILE``. Measured against git
        2.56.0.windows.3; tests/test_default_patterns.py pins each branch.

        >>> _UserIgnoreDirs(userprofile="C:/Users/me").git_home(is_windows=True).as_posix()
        'C:/Users/me'
        >>> _UserIgnoreDirs(userprofile="C:/Users/me").git_home(is_windows=False) is None
        True
        """
        if self.home is not None:
            return self.home
        if not is_windows:
            return None
        if self.homedrive is not None and self.homepath is not None:
            drive_home = pathlib.Path(self.homedrive + self.homepath)
            if _is_directory(drive_home):
                return drive_home
        return self.userprofile


class _DirectoryListing:
    """The file types of one directory's entries, from one listing instead of a stat per name.

    ``shutil.copytree`` hands its ignore callback the names of one directory. Asking each name's
    type with ``Path.is_file()`` costs a system call per entry, which is slow on Windows; the
    directory listing already carries the type (``FindNextFile`` there, ``d_type`` on most POSIX
    filesystems). Both follow symlinks. A name the listing did not show, or whose type it cannot
    give, is asked with ``pathlib`` as before, so the answers do not change.
    """

    def __init__(self, directory: pathlib.Path) -> None:
        self._directory = directory
        try:
            with os.scandir(directory) as entries:
                self._entries = {entry.name: entry for entry in entries}
        except OSError:
            self._entries = {}

    def is_file(self, name: str) -> bool:
        entry = self._entries.get(name)
        if entry is not None:
            try:
                return entry.is_file()
            except OSError:
                pass
        return (self._directory / name).is_file()

    def is_dir(self, name: str) -> bool:
        entry = self._entries.get(name)
        if entry is not None:
            try:
                return entry.is_dir()
            except OSError:
                pass
        return (self._directory / name).is_dir()


def _is_directory(path: PathLikeOrString) -> bool:
    """Whether *path* is a directory, following symlinks; one that cannot be examined is not.

    ``os.path.isdir`` answers False for any path it cannot stat, where ``Path.is_dir`` re-raised a
    permission error before Python 3.14, and it needs no ``Path`` for a string.
    """
    return os.path.isdir(path)


def _written_as_directory(path: PathLikeOrString) -> bool:
    """Whether *path* is written with a trailing separator, which git reads as a directory (``build/``).

    Only a string can carry the separator: ``pathlib`` drops it, so a ``Path`` never answers True.
    """
    raw = os.fspath(path)
    text = os.fsdecode(raw) if isinstance(raw, bytes) else raw
    return text.endswith(("/", os.sep))


#: Whether this OS writes paths the Windows way; the string helpers below take it as a parameter so
#: tests can check both spellings on any OS.
_WINDOWS_PATHS = os.sep == "\\"
#: Length of a drive-letter root in posix form, ``C:/``.
_DRIVE_ROOT_LENGTH = len("C:/")
#: The characters every supported Python's ``pathlib`` reads as a drive letter. Python 3.12 and
#: later also take any other character before the colon (``1:``), 3.10 and 3.11 do not, so such a
#: path is left to ``pathlib`` to be spelled as the running version spells it.
_DRIVE_LETTERS = frozenset(string.ascii_letters)


def _starts_with_drive_root(path: str, separator: str) -> bool:
    """Whether *path* begins with a drive-letter root such as ``C:`` plus *separator*."""
    return path[1:3] == ":" + separator and path[0] in _DRIVE_LETTERS


def _absolute_native(path: PathLikeOrString) -> str:
    """*path* with ``~`` expanded, made absolute and normalised, symlinks NOT resolved, as a native string.

    It is the text ``_BaseParser._expand_base_path`` wraps in a ``Path``; matching a path builds
    no ``Path`` (several object constructions per call, the largest cost per path on Windows).
    A ``bytes`` path is refused with the ``TypeError`` ``pathlib`` gives for it.
    """
    raw = os.fspath(path)
    if not isinstance(raw, str):
        pathlib.PurePath(raw)  # raises the TypeError a Path always raised for bytes
    return os.path.abspath(os.path.expanduser(raw))


def _posix_form(absolute: str, *, windows: bool = _WINDOWS_PATHS) -> str:
    """``Path(absolute).as_posix()`` for a path from :func:`_absolute_native`, without building a Path.

    A normalised POSIX path is already its own posix form. On Windows a drive-letter path only
    needs its separators turned; any other form (UNC, ``\\\\?\\``) is left to ``pathlib``, which
    spells its root in ways a separator swap does not (``\\\\server\\share`` -> ``//server/share/``).
    """
    if not windows:
        return absolute
    if _starts_with_drive_root(absolute, "\\"):
        return absolute.replace("\\", "/")
    return pathlib.PureWindowsPath(absolute).as_posix()


def _posix_parent(posix: str, *, windows: bool = _WINDOWS_PATHS) -> str:
    """``PurePath(posix).parent.as_posix()`` for a path from :func:`_posix_form`; a root is its own parent.

    >>> _posix_parent("/a/b", windows=False), _posix_parent("/a", windows=False), _posix_parent("/", windows=False)
    ('/a', '/', '/')
    >>> _posix_parent("C:/a", windows=True), _posix_parent("C:/", windows=True)
    ('C:/', 'C:/')
    """
    cut = posix.rfind("/")
    if windows:
        if _starts_with_drive_root(posix, "/"):
            return posix[:cut] if cut >= _DRIVE_ROOT_LENGTH else posix[:_DRIVE_ROOT_LENGTH]
        return pathlib.PureWindowsPath(posix).parent.as_posix()
    if posix.startswith("//"):
        return pathlib.PurePosixPath(posix).parent.as_posix()  # "//" is a root of its own on POSIX
    return posix[:cut] if cut > 0 else "/"


def _child_prefix(posix_directory: str) -> str:
    """The text to put before an entry name to spell ``(Path(directory) / name).as_posix()``."""
    return posix_directory if posix_directory.endswith("/") else posix_directory + "/"


def _is_directory_like_git(path: PathLikeOrString) -> bool:
    """Whether *path* is a directory on disk, decided as git decides it: by ``lstat``.

    A symlink to a directory is therefore not a directory, and a missing or unreadable path is a
    file: a dir-only rule such as ``build/`` matches neither, exactly as in git. Following the
    link (``Path.is_dir``) or treating "not a file" as a directory would make them match.
    """
    try:
        return stat.S_ISDIR(os.lstat(path).st_mode)
    except OSError:
        return False


@functools.lru_cache(maxsize=4096)
def _compiled_pattern(pattern_glob: str) -> "re.Pattern[str]":
    """
    Translate one glob to a compiled, anchored regex (cached).

    ``wcmatch`` produces the regex via its own faithful translation, so behaviour
    is identical to ``wcmatch.glob.globmatch`` - but matching with a precompiled
    ``re.Pattern`` is roughly 8x faster per call than ``globmatch`` (which carries
    per-call setup overhead). The cache is bounded by ``maxsize`` (so memory
    scales with the number of distinct patterns, never with the number of paths).
    """
    regex = wcmatch.glob.translate([pattern_glob], flags=_WCMATCH_FLAGS)[0][0]
    return re.compile(regex)


def _globmatch(str_file_path: str, pattern_glob: str) -> bool:
    """Match a single (already resolved, forward-slash) path against one glob pattern."""
    return _compiled_pattern(pattern_glob).match(str_file_path) is not None


def set_pattern_cache_size(maxsize: int) -> None:
    """Resize the process-wide compiled-pattern cache (see ``pattern_cache_max``).

    ``maxsize`` of ``0`` disables caching (every match recompiles); ``None`` makes
    it unbounded (bounded in practice by the number of distinct patterns).
    """
    global _compiled_pattern  # noqa: PLW0603 - intentional: resize the process-wide cache
    _compiled_pattern = functools.lru_cache(maxsize=maxsize)(_compiled_pattern.__wrapped__)


@dataclass(slots=True, eq=False)
class IgnoreRule:
    """
    the ignore rule datastructure.

    A slotted dataclass (less memory, faster attribute access) with custom
    ordering/equality so rules compare by their string representation.

    Where case is folded like git (macOS), ``pattern_glob`` is in lower case, its base directory
    included, and is matched against the path in lower case; ``pattern_original`` is the rule line
    as written.
    """

    pattern_glob: str
    pattern_original: str
    is_negation_rule: bool
    match_file: bool  # if that rule should match also on Files - or only on Directories
    source_file: pathlib.Path | None
    source_line_number: int | None

    def __str__(self) -> str:
        """
        >>> # Setup
        >>> ignore_rule_1=IgnoreRule('./test_1/*', 'test_1', False, True, pathlib.Path('.gitignore'), 1)
        >>> ignore_rule_2=IgnoreRule('./test_1/*', 'test_1', True, True, pathlib.Path('.gitignore'), 2)
        >>> ignore_rule_3=IgnoreRule('./test_1/*', 'test_2', False, True, pathlib.Path('.gitignore'), 2)
        >>> ignore_rule_4=IgnoreRule('./test_1/*', 'test_3', True, True, pathlib.Path('.gitignore'), 3)
        >>> # Test str representation
        >>> assert str(ignore_rule_1) == './test_1/*'
        >>> assert str(ignore_rule_2) == '!./test_1/*'

        >>> # Test hash
        >>> assert ignore_rule_1.__hash__()

        >>> # Test equal
        >>> assert ignore_rule_1 == ignore_rule_3

        >>> # Test set
        >>> l_test = [ignore_rule_1, ignore_rule_2, ignore_rule_3, ignore_rule_4]
        >>> assert len(set(l_test)) == 2

        >>> # Test List in
        >>> l_test = [ignore_rule_1, ignore_rule_2]
        >>> assert ignore_rule_2 in l_test

        >>> # Test sorting
        >>> ignore_rule_sort_1=IgnoreRule('./test_sort_4/*', 'test_1', False, True, pathlib.Path('.gitignore'), 1)
        >>> ignore_rule_sort_2=IgnoreRule('./test_sort_3/*', 'test_1', False, True, pathlib.Path('.gitignore'), 2)
        >>> ignore_rule_sort_3=IgnoreRule('./test_sort_2/*', 'test_2', False, True, pathlib.Path('.gitignore'), 2)
        >>> ignore_rule_sort_4=IgnoreRule('./test_sort_1/*', 'test_3', False, True, pathlib.Path('.gitignore'), 3)
        >>> l_test_sort = [ignore_rule_sort_1, ignore_rule_sort_2, ignore_rule_sort_3, ignore_rule_sort_4]
        >>> assert str(sorted(l_test_sort)[0]) == './test_sort_1/*'

        >>> # Test __lt__, __gt__
        >>> assert ignore_rule_sort_1.__gt__(ignore_rule_sort_2)
        >>> assert ignore_rule_sort_2.__lt__(ignore_rule_sort_1)


        """
        l_str_pattern_glob: list[str] = list()
        if self.is_negation_rule:
            l_str_pattern_glob.append("!")
        l_str_pattern_glob.append(self.pattern_glob)
        if not self.match_file:
            l_str_pattern_glob.append("/")
        str_pattern_glob = "".join(l_str_pattern_glob)
        return str_pattern_glob

    def __eq__(self, other: object) -> bool:
        return self.__str__() == other.__str__()

    def __lt__(self, other: object) -> bool:
        return self.__str__() < other.__str__()

    def __gt__(self, other: object) -> bool:
        return self.__str__() > other.__str__()

    def __hash__(self) -> int:
        int_hash = hash((self.pattern_glob, self.is_negation_rule))
        return int_hash


#: Characters that make a glob segment more than a literal name.
_GLOB_CHARS = frozenset("*?[\\")
#: A rule glob that is "<base>/**/<one segment>": git's pattern without a slash.
_GLOBSTAR_TAIL = re.compile(r"^(?P<base>.*?)/\*\*/(?P<tail>[^/]*)$", re.S)
_ESCAPED_CHAR = re.compile(r"\\(.)", re.S)
#: wcmatch writes its flags inline at the start, e.g. ``^(?si:...)`` on Windows.
_LEADING_FLAGS = re.compile(r"\^?\(\?([a-zA-Z]+)[:)]")


def _is_case_insensitive(pattern: "re.Pattern[str]") -> bool:
    """Whether *pattern* ignores case.

    wcmatch ignores case on Windows by writing the flag inline (``^(?si:...)``),
    which ``pattern.flags`` does not report, so the pattern text is read too.

    >>> _is_case_insensitive(re.compile(r"^(?si:abc)$")), _is_case_insensitive(re.compile(r"^(?s:abc)$"))
    (True, False)
    """
    if pattern.flags & re.IGNORECASE:
        return True
    leading = _LEADING_FLAGS.match(pattern.pattern)
    return bool(leading and "i" in leading.group(1))


@functools.lru_cache(maxsize=8)
def _globs_ignore_case(flags: int) -> bool:
    """Whether wcmatch matches case-insensitively with *flags* on this platform.

    It is the same for every pattern, so it is read once from a trivial glob rather than from
    each rule's regex: compiling every rule up front would cost more than a short match run saves.
    """
    return _is_case_insensitive(re.compile(wcmatch.glob.translate(["x"], flags=flags)[0][0]))


@dataclass(frozen=True, slots=True)
class _RuleShape:
    """How the index files one glob: by full path, by literal name, by ``*suffix``, or by name regex."""

    kind: str  # "path" | "literal" | "suffix" | "name"
    base: str = ""
    key: str = ""


@functools.lru_cache(maxsize=4096)
def _rule_shape(pattern_glob: str, case_insensitive: bool) -> _RuleShape:
    """Classify *pattern_glob* for the index; pure, so callers building many small indexes share it.

    Only a ``<literal base>/**/<one segment>`` glob is decided by the path's last segment;
    anything else is matched on the full path.
    """
    split = _GLOBSTAR_TAIL.match(pattern_glob)
    if split is None:
        return _RuleShape("path")
    base = _ESCAPED_CHAR.sub(r"\1", split["base"])
    tail = split["tail"]
    if _GLOB_CHARS & set(_ESCAPED_CHAR.sub("", split["base"])) or not tail or not base or base.endswith("/"):
        return _RuleShape("path")
    if case_insensitive and not tail.isascii():
        return _RuleShape("name", base, tail)
    if not _GLOB_CHARS & set(tail):
        return _RuleShape("literal", base, tail.lower() if case_insensitive else tail)
    if tail[0] == "*" and not _GLOB_CHARS & set(tail[1:]):
        return _RuleShape("suffix", base, tail[1:].lower() if case_insensitive else tail[1:])
    return _RuleShape("name", base, tail)


#: A bracket set of plain ASCII letters and digits (``[Dd]``): it stands for one character and
#: the text after its ``]`` is literal again. Any other set (``[!a]``, ``[a-z]``, ``[]a]``) is not
#: parsed further; the rest of its segment yields no literal.
_PLAIN_SET = re.compile(r"\[[A-Za-z0-9]+\]")


def _required_literal(pattern_glob: str) -> str:
    """The last run of literal characters in *pattern_glob* that lies within one path segment.

    Every path the glob matches contains that run, so a path without it is no match and its
    regex need not run. The run never spans a ``/``: wcmatch matches a separator as ``[/]+``.
    Returns ``""`` when the glob has no such run.

    >>> _required_literal("/base/**/*.py[codz]"), _required_literal("/base/[Dd]ebug/x64")
    ('.py', 'x64')
    >>> _required_literal("*")
    ''
    >>> # an escaped backslash inside a set that is not parsed is part of that set
    >>> _required_literal("/base/**/[!\\\\\\\\]"), _required_literal("/base/**/x[a\\\\\\\\]yz")
    ('base', 'x')
    """
    last = ""
    run: list[str] = []
    hidden = False  # the rest of this segment follows a set that is not parsed
    position = 0
    while position < len(pattern_glob):
        char = pattern_glob[position]
        escaped = char == "\\" and position + 1 < len(pattern_glob)
        if char == "/" or (escaped and pattern_glob[position + 1] == "/"):
            last, run, hidden = "".join(run) or last, [], False
            position += 2 if escaped else 1
        elif escaped and pattern_glob[position + 1] == "\\":
            # A separator to wcmatch on Windows, a literal backslash elsewhere: it ends the run on
            # both. It does not end a set that is not parsed, where it is one of the set's members
            # on POSIX; staying hidden only gives up a literal, which never costs a match.
            last, run = "".join(run) or last, []
            position += 2
        elif hidden:
            position += 1
        elif escaped:
            run.append(pattern_glob[position + 1])
            position += 2
        elif char in "*?\\[":
            last, run = "".join(run) or last, []
            plain_set = _PLAIN_SET.match(pattern_glob, position) if char == "[" else None
            hidden = char == "[" and plain_set is None
            position = plain_set.end() if plain_set else position + 1
        else:
            run.append(char)
            position += 1
    return "".join(run) or last


def _scan_needle(pattern_glob: str, case_insensitive: bool) -> str:
    """The literal a path must contain for *pattern_glob* to match it, as ``_haystack`` spells it.

    Under a case-insensitive glob it is lower-cased, and only an ASCII literal is kept: the regex
    engine's case folding of other characters (the Kelvin sign, the long s) is not ``str.lower``.
    """
    literal = _required_literal(pattern_glob)
    if not case_insensitive:
        return literal
    return literal.lower() if literal.isascii() else ""


def _haystack(text: str, case_insensitive: bool) -> str | None:
    """*text* in the form a ``_scan_needle`` is looked for in, or ``None`` when no needle may rule it out.

    A case-insensitive regex folds some non-ASCII characters onto ASCII ones (the long s matches
    ``s``) in ways ``str.lower`` does not, so non-ASCII text is never ruled out by a needle.
    """
    if not case_insensitive:
        return text
    return text.lower() if text.isascii() else None


@dataclass(frozen=True, slots=True)
class _NameEntry:
    """A rule that git decides by the path's last segment alone, below one base directory."""

    index: int
    base_id: int
    match_file: bool


@dataclass(frozen=True, slots=True)
class _ScanEntry:
    """A rule matched by regex: on the last segment (``on_name``) or on the full path.

    ``needle`` is a literal the matched text must contain (``""`` for none): testing it is much
    cheaper than the regex, and most paths lack it.
    """

    index: int
    rule: IgnoreRule
    base_id: int
    pattern: "re.Pattern[str]"
    on_name: bool
    needle: str


class _RuleIndex:
    """
    Answers "which is the LAST rule matching this path" without testing every rule.

    git (dir.c) never runs a full-path wildmatch for a pattern without a slash: it
    compares the path's last segment, by plain string compare for a literal and by
    ``endswith`` for ``*suffix``. A ``.gitignore`` is mostly such patterns, so they
    are looked up in dicts here; other one-segment globs are matched on the last
    segment only, and everything else on the full path as before. The highest
    matching rule index wins, which is exactly what the reverse scan over all rules
    returned. Memory is bounded by the number of rules, never by the paths asked.

    A path whose last segment is not ASCII, under a rule that ignores case (Windows),
    falls back to the full scan: the regex engine's case folding (``K`` and the
    Kelvin sign, say) is not ``str.lower``.
    """

    def __init__(self, rules: "list[IgnoreRule]") -> None:
        self._rules = rules
        self._indexed = 0
        self._base_patterns: list[re.Pattern[str]] = []
        self._base_ids: dict[str, int] = {}
        self._literal: dict[str, list[_NameEntry]] = {}
        self._suffix: dict[str, list[_NameEntry]] = {}
        self._scan: list[_ScanEntry] = []
        self._case_insensitive = _globs_ignore_case(_WCMATCH_FLAGS)
        self._max_suffix = 0
        self._last_indexed: IgnoreRule | None = None
        self._extend()

    def follows(self, rules: "list[IgnoreRule]") -> bool:
        """Catch up with *rules* when they only grew at the end; False when the index must be rebuilt.

        The parsers only ever append rules, and discovery appends one rule file at a time while
        it still asks questions, so appending keeps the index instead of rebuilding it per file.
        Any other change (another list, fewer rules, a different rule where the indexed part
        ended) needs a new index.
        """
        indexed = self._indexed
        if rules is not self._rules or len(rules) < indexed:
            return False
        if indexed and rules[indexed - 1] is not self._last_indexed:
            return False
        if len(rules) > indexed:
            self._extend()
        return True

    def _extend(self) -> None:
        start = self._indexed
        new_scan_start = len(self._scan)
        for index in range(start, len(self._rules)):
            self._add(index, self._rules[index])
        added = self._scan[new_scan_start:]
        added.reverse()  # appended in rising index order; the scan list runs highest first
        self._scan[new_scan_start:] = []
        self._scan[:0] = added
        self._indexed = len(self._rules)
        self._last_indexed = self._rules[-1] if self._rules else None
        self._max_suffix = max((len(suffix) for suffix in self._suffix), default=0)

    def _add(self, index: int, rule: IgnoreRule) -> None:
        shape = _rule_shape(rule.pattern_glob, self._case_insensitive)
        case_insensitive = self._case_insensitive
        if shape.kind == "path":
            needle = _scan_needle(rule.pattern_glob, case_insensitive)
            pattern = _compiled_pattern(rule.pattern_glob)
            self._scan.append(
                _ScanEntry(index=index, rule=rule, base_id=-1, pattern=pattern, on_name=False, needle=needle)
            )
            return
        base_id = self._base_id(shape.base)
        if shape.kind == "name":
            needle = _scan_needle(shape.key, case_insensitive)
            pattern = _compiled_pattern(shape.key)
            self._scan.append(
                _ScanEntry(index=index, rule=rule, base_id=base_id, pattern=pattern, on_name=True, needle=needle)
            )
            return
        table = self._literal if shape.kind == "literal" else self._suffix
        table.setdefault(shape.key, []).append(_NameEntry(index, base_id, rule.match_file))

    def _base_id(self, base: str) -> int:
        base_id = self._base_ids.get(base)
        if base_id is None:
            base_id = self._base_ids[base] = len(self._base_patterns)
            flags = re.IGNORECASE if self._case_insensitive else 0
            self._base_patterns.append(re.compile(re.escape(base) + "/", flags))
        return base_id

    def highest_match(self, str_path: str, is_file: bool) -> int:
        """Index of the last rule matching *str_path*, or -1; dir-only rules skip files."""
        name = str_path[str_path.rfind("/") + 1 :]
        if self._case_insensitive and not name.isascii():
            return self._scan_all(str_path, is_file)
        key = name.lower() if self._case_insensitive else name
        below: dict[int, bool] = {}
        best = self._best_by_name(self._literal.get(key, ()), str_path, is_file, best=-1, below=below)
        for start in range(max(0, len(key) - self._max_suffix), len(key) + 1) if self._suffix else ():
            entries = self._suffix.get(key[start:], ())
            best = self._best_by_name(entries, str_path, is_file, best=best, below=below)
        return self._best_by_scan(str_path, name, is_file, best=best, below=below)

    def _is_below(self, str_path: str, base_id: int, below: dict[int, bool]) -> bool:
        known = below.get(base_id)
        if known is None:
            known = below[base_id] = self._base_patterns[base_id].match(str_path) is not None
        return known

    def _best_by_name(
        self,
        entries: "list[_NameEntry] | tuple[()]",
        str_path: str,
        is_file: bool,
        *,
        best: int,
        below: dict[int, bool],
    ) -> int:
        for entry in entries:
            if (
                entry.index > best
                and (entry.match_file or not is_file)
                and self._is_below(str_path, entry.base_id, below)
            ):
                best = entry.index
        return best

    def _best_by_scan(self, str_path: str, name: str, is_file: bool, *, best: int, below: dict[int, bool]) -> int:
        path_haystack = _haystack(str_path, self._case_insensitive)
        name_haystack = _haystack(name, self._case_insensitive)
        for entry in self._scan:  # highest index first, so the first hit is the answer
            if entry.index <= best:
                break
            if is_file and not entry.rule.match_file:
                continue
            haystack = name_haystack if entry.on_name else path_haystack
            if entry.needle and haystack is not None and entry.needle not in haystack:
                continue
            if not entry.on_name:
                hit = entry.pattern.match(str_path) is not None
            else:
                hit = entry.pattern.match(name) is not None and self._is_below(str_path, entry.base_id, below)
            if hit:
                return entry.index
        return best

    def _scan_all(self, str_path: str, is_file: bool) -> int:
        for index in range(len(self._rules) - 1, -1, -1):
            rule = self._rules[index]
            if (rule.match_file or not is_file) and _globmatch(str_path, rule.pattern_glob):
                return index
        return -1


class _BaseParser:
    """
    Shared rule storage and parsing for the ignore and include parsers.

    Rules are kept in a **single ordered list** in the exact order they were
    read (per-directory by depth, then by line number). This preserves git's
    semantics where the *last* matching pattern decides the outcome - unlike the
    historical implementation which sorted and de-duplicated the rules and so
    could not reproduce git behaviour for negations and nested precedence.

    Memory note: the parser only ever holds the compiled rules (bounded by the
    number of patterns across the rule files), never a collection that grows
    with the number of matched paths.

    ``fold_case`` compares paths and rules as git does with ``core.ignorecase=true``: rules are
    written in lower case and a path is put into lower case before it is looked up. It is on by
    default on macOS and Windows, off elsewhere; off, case counts on every OS.
    """

    def __init__(self, dir_cache_max: int = _DIR_CACHE_MAX, *, fold_case: bool = _FOLD_CASE) -> None:
        #: cap of the directory-decision LRU (0 disables it); see config knob
        #: ``performance.dir_cache_max``.
        self._dir_cache_max = dir_cache_max
        self._fold_case = fold_case
        self.rules: list[IgnoreRule] = list()
        # bounded LRU of directory -> pruning rule (or None). Lets the ancestor
        # walk reuse decisions for sibling paths that share a parent directory.
        self._dir_cache: OrderedDict[str, IgnoreRule | None] = OrderedDict()
        # lookup structure over ``rules``; built on the first match, extended when rules are
        # appended, rebuilt when ``rules`` changed any other way (see _RuleIndex.follows)
        self._rule_index: _RuleIndex | None = None

    def _invalidate_caches(self) -> None:
        """Drop cached decisions after the rule set changes."""
        self._dir_cache.clear()

    def _highest_rule_index(self, str_path: str, is_file: bool) -> int:
        """Position in ``rules`` of the last rule matching *str_path*, or -1."""
        if self._fold_case:
            str_path = _lower_ascii(str_path)
        rule_index = self._rule_index
        if rule_index is None or not rule_index.follows(self.rules):
            rule_index = self._rule_index = _RuleIndex(self.rules)
        return rule_index.highest_match(str_path, is_file)

    def __enter__(self) -> "_BaseParser":
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        pass

    @staticmethod
    def _expand_base_path(base_path: PathLikeOrString) -> pathlib.Path:
        """
        expand the user directory and make absolute, but dont resolve symlinks
        """
        base_path_str = os.fspath(base_path)
        path_base_dir = pathlib.Path(os.path.abspath(os.path.expanduser(base_path_str)))
        return path_base_dir

    def parse_rule_files(
        self,
        base_dir: PathLikeOrString,
        filename: str = ".gitignore",
        add_default_patterns: bool | None = None,
    ) -> None:
        """
        get all the rule files (default = '.gitignore') from the base_dir
        all subdirectories will be searched for <filename> and the rules will be appended.

        The rule files are processed shallow-first (by directory depth) so that
        rules from deeper ``.gitignore`` files are appended *after* shallower
        ones and therefore win under last-match-wins - exactly git's per-directory
        precedence. ``.gitignore`` files inside already-ignored directories are
        skipped, mirroring git (it never descends into excluded directories).

        Parameter
        ---------
        base_dir
            the base directory - all subdirectories will be searched for <filename>
        filename
            the rule filename, default = '.gitignore'
        add_default_patterns
            whether to also add git's user-level ignore file (see :meth:`_add_default_patterns`);
            None reads ``conf_igittigitt.add_default_patterns`` when the call runs.

        Examples
        --------

        >>> # test empty rule file
        >>> path_test_dir = pathlib.Path(__file__).resolve().parents[2] / 'tests'

        >>> # parse existing file with rules
        >>> ignore_parser=IgnoreParser()
        >>> ignore_parser.parse_rule_files(path_test_dir, '.test_gitignore')

        >>> # parse existing file without rules
        >>> ignore_parser=IgnoreParser()
        >>> ignore_parser.parse_rule_files(path_test_dir, '.test_gitignore_empty')

        >>> # parse none existing file
        >>> ignore_parser=IgnoreParser()
        >>> ignore_parser.parse_rule_files(path_test_dir, '.test_not_existing')

        """
        path_base_dir = self._expand_base_path(base_path=base_dir)

        if add_default_patterns is None:
            add_default_patterns = conf_igittigitt.add_default_patterns
        if add_default_patterns:
            self._add_default_patterns(path_base_dir=path_base_dir)

        self._discover_rule_files(path_base_dir, filename.strip())

    def _discover_rule_files(self, path_base_dir: pathlib.Path, filename: str) -> None:
        """
        Read every *filename* below *path_base_dir*, hidden directories included, in git's order.

        Like git, this does not look inside ``.git``, does not follow symlinks to directories, and
        does not descend into a directory the rules read so far exclude (see
        :meth:`_skips_directory`), so a large ignored tree such as ``node_modules`` is never
        listed. ``glob`` does not fit: its ``**`` skips hidden directories such as ``.config``,
        and it reads glob characters in *path_base_dir* as a pattern.

        The walk reads a rule file when it meets it, because the rules of a directory decide
        which of its subdirectories are walked. Afterwards the rules are put into git's order:
        shallow files first, so deeper rules come last and win; files of equal depth by path.
        Only the rules of a directory's ancestors can match it, and those are read before the
        directory in either order, so reading in walk order decides nothing differently.
        """
        if self._skips_directory(path_base_dir):
            return  # rules already held exclude the base directory itself
        first_new_rule = len(self.rules)
        segments: list[tuple[tuple[int, str], int, int]] = []
        for dirpath, dirnames, filenames in os.walk(path_base_dir):
            if filename in filenames:
                rule_file = pathlib.Path(dirpath) / filename
                start = len(self.rules)
                self.parse_rule_file(rule_file)
                segments.append(((len(rule_file.parts), str(rule_file)), start, len(self.rules)))
            # sorted, so the walk order (and with it the order rules are read in) is the same on every
            # filesystem; the reorder below makes the final order independent of it anyway
            dirnames[:] = sorted(
                dirname
                for dirname in dirnames
                if dirname != ".git" and not self._skips_directory(pathlib.Path(dirpath) / dirname)
            )
        segments.sort(key=lambda segment: segment[0])
        read_rules = self.rules[first_new_rule:]
        self.rules[first_new_rule:] = [
            rule for _key, start, end in segments for rule in read_rules[start - first_new_rule : end - first_new_rule]
        ]
        # the reorder keeps the length, so the index would take the moved rules for the old ones
        self._rule_index = None
        self._invalidate_caches()

    def _skips_directory(self, directory: pathlib.Path) -> bool:
        """Whether rule-file discovery leaves *directory* unwalked."""
        # default: walk everything (overridden by IgnoreParser to honour ignore state)
        return False

    def parse_rule_file(self, rule_file: PathLikeOrString, base_dir: PathLikeOrString | None = None) -> None:
        """
        parse a git ignore file, create rules from a gitignore file.

        Rules are appended in file order (no sorting, no de-duplication) so that
        last-match-wins reproduces git semantics.

        Parameter
        ---------
        rule_file
            the full path to the ignore file
        base_dir
            since gitignore patterns are relative to a base directory, that can
            be provided here. If not provided, the location of the ignore file
            is used (needed to import default ignore files from the user home
            directory, see :meth:`_add_default_patterns`).
        """
        path_rule_file = self._expand_base_path(base_path=rule_file)

        if not base_dir:
            path_base_dir = path_rule_file.parent
        else:
            path_base_dir = self._expand_base_path(base_path=base_dir)

        # Like git: skip a UTF-8 byte order mark at the start and read the patterns as UTF-8 whatever
        # the locale's encoding is (other bytes are kept as surrogates, as os.fsdecode() does).
        # git ends a line only at "\n" and drops ONE "\r" before it (dir.c), so a lone "\r" stays in
        # the pattern: newline="\n" turns off universal newlines, which would split the line there
        # and shift every later line number.
        with open(path_rule_file, encoding="utf-8-sig", errors="surrogateescape", newline="\n") as ignore_file:
            counter = 0
            for line in ignore_file:
                counter += 1
                line = line.removesuffix("\n").removesuffix("\r")
                rules = get_rules_from_git_pattern(
                    git_pattern=line,
                    path_base_dir=path_base_dir,
                    path_source_file=path_rule_file,
                    source_line_number=counter,
                    fold_case=self._fold_case,
                )
                self.rules.extend(rules)
        self._invalidate_caches()

    def load_default_patterns(self, base_dir: PathLikeOrString) -> None:
        """Load git's default ignore patterns from the user home directory.

        Convenience wrapper so callers do not need to reach for the internal
        ``_add_default_patterns`` helper. See :meth:`parse_rule_files` for where
        those default patterns live.
        """
        self._add_default_patterns(path_base_dir=self._expand_base_path(base_path=base_dir))

    def add_rule(self, pattern: str, base_path: PathLikeOrString) -> None:
        """
        add a rule as a string. The rule is appended in order (last-match-wins).

        ``pattern`` is ONE rule line without its line ending, read exactly as git reads a line of
        a ``.gitignore``: only the final run of unescaped spaces is cut, leading spaces and tabs
        stay, and only a ``#`` in the first column makes it a comment. Do not ``.strip()`` it; a
        ``\\r`` or byte order mark left on it becomes part of the pattern.

        Parameter
        ---------
        pattern
            the rule line
        base_path
            since gitignore patterns are relative to a base directory, that
            needs to be provided here
        """
        path_base_dir = self._expand_base_path(base_path=base_path)
        rules = get_rules_from_git_pattern(git_pattern=pattern, path_base_dir=path_base_dir, fold_case=self._fold_case)
        self.rules.extend(rules)
        self._invalidate_caches()

    def _last_matching_rule(self, str_file_path: str, is_file: bool) -> IgnoreRule | None:
        """
        Return the *last* rule (in insertion order) that matches the path, or
        ``None`` (see :class:`_RuleIndex` for how it avoids testing every rule).

        is_file:
            the passed path is a file (and not a directory); rules that only
            match directories (``match_file == False``) are skipped for files.
        """
        position = self._highest_rule_index(str_file_path, is_file)
        return self.rules[position] if position >= 0 else None

    def _add_default_patterns(self, path_base_dir: pathlib.Path, is_windows: bool | None = None) -> None:
        """
        Add the rules of git's user-level ignore file, the one git reads when ``core.excludesFile``
        is not set:

        * ``$XDG_CONFIG_HOME/git/ignore`` when ``XDG_CONFIG_HOME`` is set and not empty;
        * otherwise ``.config/git/ignore`` in git's home directory (:meth:`_UserIgnoreDirs.git_home`:
          ``HOME``, and on Windows without ``HOME`` the ``HOMEDRIVE`` + ``HOMEPATH`` directory
          or ``USERPROFILE``).

        The variables are read through :class:`_UserIgnoreDirs`; tests/test_default_patterns.py
        covers each branch with the environment set per test.
        """
        user_dirs = _UserIgnoreDirs.from_environ()
        if is_windows is None:
            is_windows = platform.system() == "Windows"

        git_home = user_dirs.git_home(is_windows=is_windows)
        if user_dirs.xdg_config_home is not None:
            path_default_patterns = user_dirs.xdg_config_home / "git/ignore"
        elif git_home is not None:
            path_default_patterns = git_home / ".config/git/ignore"
        else:
            return

        if path_default_patterns.is_file():
            self.parse_rule_file(rule_file=path_default_patterns, base_dir=path_base_dir)


# IgnoreParser{{{
class IgnoreParser(_BaseParser):
    """
    A spec-compliant ``.gitignore`` parser.

    Add rules from ``.gitignore`` files (``parse_rule_files`` /
    ``parse_rule_file``) or as strings (``add_rule``), then query a path with
    ``match`` or use ``shutil_ignore`` directly as the ``ignore=`` callback of
    ``shutil.copytree``.

    Matching follows git exactly: a single ordered pass, last matching pattern
    wins, and a file cannot be re-included by a negation if one of its parent
    directories is excluded (git never descends into an excluded directory).
    """

    # IgnoreParser}}}

    def __enter__(self) -> "IgnoreParser":
        return self

    def _skips_directory(self, directory: pathlib.Path) -> bool:
        # git does not enter an excluded directory, so it reads no rule file inside it; a pattern
        # matching a rule file itself (``*``, ``sub/*``) does not stop git reading that file
        return self._ancestor_pruning_rule(directory.as_posix()) is not None

    # match{{{
    def match(self, file_path: PathLikeOrString, *, is_dir: bool | None = None) -> bool:
        """
        returns True if the path is ignored by the rules - exactly as git would
        decide it, including correct handling of negations and the rule that a
        file cannot be re-included if a parent directory is excluded.

        *is_dir* says whether the path is a directory, when the caller knows; it skips the
        system call. Left out, it is decided as git does (see :meth:`match_with_rule`).

        >>> # Setup
        >>> base_path = pathlib.Path(__file__).resolve().parents[2] / 'tests/example_negation'

        >>> # Test: re-include of foo/bar wins, foo/bar/file.txt is NOT ignored
        >>> gitignore = IgnoreParser()
        >>> gitignore.add_rule("/*", base_path)
        >>> gitignore.add_rule("!/foo", base_path)
        >>> gitignore.add_rule("/foo/*", base_path)
        >>> gitignore.add_rule("!/foo/bar", base_path)
        >>> gitignore.match(base_path / "foo/bar/file.txt")
        False
        >>> # everything else under foo IS ignored (foo/* excludes it)
        >>> gitignore.match(base_path / "foo/other/file.txt")
        True

        """
        # match}}}
        ignored, _rule = self.match_with_rule(file_path, is_dir=is_dir)
        return ignored

    def match_with_rule(
        self, file_path: PathLikeOrString, *, is_dir: bool | None = None
    ) -> "tuple[bool, IgnoreRule | None]":
        """
        Like :meth:`match`, but also return the rule that decided the outcome
        (or ``None`` if no rule matched). Useful for ``git check-ignore -v``
        style reporting.

        Args:
            file_path: the path to decide.
            is_dir: whether the path is a directory, when the caller already knows (a
                ``find -type f`` stream, a ``scandir`` entry); then no system call is made.
                ``None`` decides it as git does: a directory when *file_path* is a string
                ending in a separator, or when ``lstat`` finds a directory on disk; a file
                otherwise, which includes a missing path and a symlink to a directory.

        Returns:
            ``(ignored, rule)``, where *rule* is the deciding rule or ``None``.
        """
        absolute = _absolute_native(file_path)
        if is_dir is None:
            is_dir = _written_as_directory(file_path) or _is_directory_like_git(absolute)
        return self._ignore_decision(_posix_form(absolute), not is_dir)

    def _ignore_decision(self, posix_path: str, is_file: bool) -> "tuple[bool, IgnoreRule | None]":
        """
        If any *ancestor directory* is excluded (and not re-included at its own
        level) the path is ignored and nothing below can re-include it. Otherwise
        the path's own last matching rule decides. The ancestor decision is
        memoized per directory (bounded LRU), so sibling paths sharing a parent
        do not recompute it. O(depth x #rules) on a cache miss, O(1) on a hit.
        """
        pruning_rule = self._ancestor_pruning_rule(_posix_parent(posix_path))
        if pruning_rule is not None:
            return True, pruning_rule

        # the path itself
        rule = self._last_matching_rule(posix_path, is_file=is_file)
        if rule is None:
            return False, None
        return (not rule.is_negation_rule), rule

    def _ancestor_pruning_rule(self, key: str) -> IgnoreRule | None:
        """
        Return the rule that excludes *directory* or one of its ancestors (so its
        whole subtree is pruned), or ``None`` if none does. Memoized per directory
        in a bounded LRU; recurses into the parent so the shallowest excluding
        rule wins, matching git's top-down evaluation.
        """
        cache = self._dir_cache
        cached = cache.get(key, _CACHE_MISS)
        if cached is not _CACHE_MISS:
            cache.move_to_end(key)
            return cached  # type: ignore[return-value]

        parent = _posix_parent(key)
        result: IgnoreRule | None = None
        if parent != key:
            result = self._ancestor_pruning_rule(parent)
        if result is None:
            rule = self._last_matching_rule(key, is_file=False)
            if rule is not None and not rule.is_negation_rule:
                result = rule

        if self._dir_cache_max > 0:
            cache[key] = result
            cache.move_to_end(key)
            if len(cache) > self._dir_cache_max:
                cache.popitem(last=False)
        return result

    # shutil_ignore{{{
    def shutil_ignore(self, base_dir: str, file_names: list[str]) -> set[str]:
        """
        Ignore callback for ``shutil.copytree`` - returns the names to ignore.

        Streams per directory (copytree calls this once per directory), so it
        never builds a structure that grows with the total number of files.
        """
        # shutil_ignore}}}
        # copytree passes bare names from os.listdir (never '..' or a leading '~'), so joining
        # them onto the expanded base is already the absolute path; going through the public
        # match() would re-normalise every entry, a large share of the per-entry cost when the
        # .gitignore has few rules.
        path_base_dir = self._expand_base_path(base_path=base_dir)
        listing = _DirectoryListing(path_base_dir)
        prefix = _child_prefix(path_base_dir.as_posix())
        ignore_files: set[str] = set()
        for file in file_names:
            ignored, _rule = self._ignore_decision(prefix + file, is_file=listing.is_file(file))
            if ignored:
                ignore_files.add(file)
        return ignore_files


class IncludeParser(_BaseParser):
    """
    The inverse of :class:`IgnoreParser`: patterns describe what to **keep**
    (an allow-list / whitelist), everything else is dropped.

    The mode is directory-aware (rsync-like): a directory is kept if any
    descendant could match a keep pattern, so it works correctly as a
    ``shutil.copytree`` filter for deeply nested includes. Whether to descend
    into a directory is decided by static analysis of the patterns
    (O(#patterns)), never by enumerating the directory's descendants - so
    memory stays bounded even for trees with millions of entries.

    A negated pattern (``!pattern``) drops matches that an earlier include
    pattern would otherwise keep.
    """

    def __init__(self, dir_cache_max: int = _DIR_CACHE_MAX, *, fold_case: bool = _FOLD_CASE) -> None:
        super().__init__(dir_cache_max=dir_cache_max, fold_case=fold_case)
        # memo of directory -> highest (insertion-index, rule) matching that
        # directory or any of its ancestors; bounded LRU, like the ignore cache.
        self._keep_cache: OrderedDict[str, tuple[int, IgnoreRule] | None] = OrderedDict()
        # cached descend-prefix globs (recomputed only when the rules change).
        self._descend_cache: list[str] | None = None

    def __enter__(self) -> "IncludeParser":
        return self

    def _invalidate_caches(self) -> None:
        super()._invalidate_caches()
        self._keep_cache.clear()
        self._descend_cache = None

    def _highest_match(self, str_path: str, is_file: bool) -> tuple[int, IgnoreRule] | None:
        """Highest-insertion-index rule matching *str_path*, or ``None``."""
        position = self._highest_rule_index(str_path, is_file)
        return (position, self.rules[position]) if position >= 0 else None

    def _ancestor_keep(self, key: str) -> tuple[int, IgnoreRule] | None:
        """
        Highest (index, rule) matching *directory* or any ancestor (as dirs).
        Memoized per directory in a bounded LRU so siblings reuse it.
        """
        cache = self._keep_cache
        cached = cache.get(key, _CACHE_MISS)
        if cached is not _CACHE_MISS:
            cache.move_to_end(key)
            return cached  # type: ignore[return-value]

        parent = _posix_parent(key)
        best = self._ancestor_keep(parent) if parent != key else None
        here = self._highest_match(key, is_file=False)
        if here is not None and (best is None or here[0] > best[0]):
            best = here

        if self._dir_cache_max > 0:
            cache[key] = best
            cache.move_to_end(key)
            if len(cache) > self._dir_cache_max:
                cache.popitem(last=False)
        return best

    def _keep_decision(self, posix_path: str, is_dir: bool) -> bool:
        """
        True if the path is whitelisted. A directory include cascades to its
        contents: the path is kept if the *last* (insertion order) rule matching
        the path itself or any ancestor directory is a (non-negation) include.
        A later negation re-excludes within an included tree (rsync-like).
        """
        best = self._highest_match(posix_path, is_file=not is_dir)
        ancestor = self._ancestor_keep(_posix_parent(posix_path))
        if ancestor is not None and (best is None or ancestor[0] > best[0]):
            best = ancestor
        return best is not None and not best[1].is_negation_rule

    def _descend_globs(self) -> list[str]:
        """
        Directory globs that must be descended into to reach any keep match.

        For each include (non-negation) rule we generate the cumulative path
        prefixes of its glob - e.g. ``/base/**/test`` yields ``/base``,
        ``/base/**`` and ``/base/**/test``. A directory is descended into if it
        matches one of these prefixes. Bounded by #rules x path depth; computed
        once and cached until the rules change.
        """
        if self._descend_cache is not None:
            return self._descend_cache
        seen: set[str] = set()
        globs: list[str] = list()
        for rule in self.rules:
            if rule.is_negation_rule:
                continue
            parts = rule.pattern_glob.split("/")
            prefix = ""
            for index, part in enumerate(parts):
                prefix = part if index == 0 else f"{prefix}/{part}"
                if prefix and prefix not in seen:
                    seen.add(prefix)
                    globs.append(prefix)
        self._descend_cache = globs
        return globs

    def _leads_to_a_match(self, posix_directory: str) -> bool:
        """Whether a path below *posix_directory* could match an include rule."""
        compared = _as_compared(posix_directory, fold_case=self._fold_case)
        return any(_globmatch(compared, descend_glob) for descend_glob in self._descend_globs())

    def match(self, file_path: PathLikeOrString, *, is_dir: bool | None = None) -> bool:
        """
        returns True if the path is kept by the include rules.

        A file is kept if it matches an include pattern (and is not negated).
        A directory is kept if it is itself whitelisted *or* if any descendant
        could match - so that copytree descends into it.

        *is_dir* says whether the path is a directory, when the caller knows; it skips the
        system call. Left out, a path is a directory when it is a string ending in a
        separator or a directory on disk (a symlink to one included, as copytree follows it).

        >>> base = pathlib.Path(__file__).resolve().parents[2] / 'tests/example'
        >>> inc = IncludeParser()
        >>> inc.add_rule("*.txt", base)
        >>> # a deep .txt file is kept ...
        >>> inc.match(base / "test__pycache__/some_file.txt")
        True
        >>> # ... and its parent directory is kept so copytree descends into it
        >>> inc.match(base / "test__pycache__")
        True
        >>> # a non-matching leaf is dropped
        >>> inc.match(base / "test__pycache__/test")
        False
        """
        absolute = _absolute_native(file_path)
        # A missing path is a leaf (a stdin filter passes paths that may not exist on disk) unless
        # the caller says otherwise; a symlink to a directory is descended into, as copytree does.
        if is_dir is None:
            is_dir = _written_as_directory(file_path) or _is_directory(absolute)
        posix = _posix_form(absolute)
        if self._keep_decision(posix, is_dir=is_dir):
            return True
        return is_dir and self._leads_to_a_match(posix)

    def shutil_include(self, base_dir: str, file_names: list[str]) -> set[str]:
        """
        Ignore callback for ``shutil.copytree`` for include mode - returns the
        names to ignore, i.e. everything that is **not** kept. Pass it directly
        as ``shutil.copytree(src, dst, ignore=parser.shutil_include)``.

        Streams per directory; no structure that grows with the file count.
        """
        path_base_dir = self._expand_base_path(base_path=base_dir)
        listing = _DirectoryListing(path_base_dir)
        prefix = _child_prefix(path_base_dir.as_posix())
        ignore_files: set[str] = set()
        for file in file_names:
            full = prefix + file
            is_dir = listing.is_dir(file)
            if self._keep_decision(full, is_dir=is_dir):
                continue
            if is_dir and self._leads_to_a_match(full):
                continue
            ignore_files.add(file)
        return ignore_files


def get_rules_from_git_pattern(
    git_pattern: str,
    path_base_dir: pathlib.Path,
    path_source_file: pathlib.Path | None = None,
    source_line_number: int | None = None,
    *,
    fold_case: bool = _FOLD_CASE,
) -> list[IgnoreRule]:
    """
    converts a git pattern to glob patterns; with *fold_case* they match a path in lower case

    >>> some_base_dir = pathlib.Path(__file__).parent.resolve()

    >>> # A blank line matches no files, so it can
    >>> # serve as a separator for readability.
    >>> assert get_rules_from_git_pattern('', some_base_dir) == []
    >>> assert get_rules_from_git_pattern(' ', some_base_dir) == []

    >>> # A line starting with # serves as a comment.
    >>> # Put a backslash ("\") in front of the first
    >>> # hash for patterns that begin with a hash.
    >>> assert get_rules_from_git_pattern('# some comment', some_base_dir) == []
    >>> get_rules_from_git_pattern(r'\\#some_file', some_base_dir)
    [IgnoreRule(pattern_glob='.../**/\\\\#some_file', ...)]

    >>> # Only a '#' in the first column starts a comment, and leading spaces
    >>> # belong to the pattern, as in git.
    >>> get_rules_from_git_pattern('  # some_file', some_base_dir)
    [IgnoreRule(pattern_glob='.../**/  # some_file', ...)]

    >>> # Trailing spaces are ignored unless they are quoted with backslash
    >>> # ("\"); the spaces before a quoted one stay.
    >>> get_rules_from_git_pattern(r'something \\ ', some_base_dir)
    [IgnoreRule(pattern_glob='.../**/something \\\\ ', ...)]

    >>> # A line ending in a backslash that escapes nothing matches no path.
    >>> assert get_rules_from_git_pattern('lone\\\\', some_base_dir) == []

    >>> # If there is a separator at the beginning or middle (or both)
    >>> # of the pattern, then the pattern is relative to the directory
    >>> # level of the particular .gitignore file itself.
    >>> # Otherwise the pattern may also match at any level
    >>> # below the .gitignore level.
    >>> assert get_match_anchored('/some/thing/')
    >>> assert not get_match_anchored('something/')

    >>> # A single rule matches the path at its own level; directory exclusion
    >>> # cascades to the contents via ancestor pruning at match time (git model),
    >>> # so no separate "contents" rule is emitted for ordinary patterns.

    >>> # test match at any level (no leading /)
    >>> get_rules_from_git_pattern(git_pattern='test', path_base_dir=pathlib.Path('/base_dir/'))
    [IgnoreRule(pattern_glob='/base_dir/**/test', ...)]

    >>> # test relative to gitignore file
    >>> get_rules_from_git_pattern(git_pattern='test/test2', path_base_dir=pathlib.Path('/base_dir/'))
    [IgnoreRule(pattern_glob='/base_dir/test/test2', ...)]

    >>> # Test Match Directories only - trailing slash sets match_file=False
    >>> get_rules_from_git_pattern(git_pattern='test/', path_base_dir=pathlib.Path('/base_dir/'))
    [IgnoreRule(pattern_glob='/base_dir/**/test', ..., match_file=False, ...)]

    >>> # The "/**" suffix matches the contents only (not the directory itself)
    >>> get_rules_from_git_pattern(git_pattern='test/**', path_base_dir=pathlib.Path('/base_dir/'))
    [IgnoreRule(pattern_glob='/base_dir/test/**/*', ...)]

    >>> # ... and with a trailing slash ("test/**/") only the directories inside test
    >>> get_rules_from_git_pattern(git_pattern='test/**/', path_base_dir=pathlib.Path('/base_dir/'))
    [IgnoreRule(pattern_glob='/base_dir/test/**/*', ..., match_file=False, ...)]

    >>> # with case folded, the glob is in lower case and the line stays as written
    >>> get_rules_from_git_pattern('Build/', path_base_dir=pathlib.Path('/Base/'), fold_case=True)
    [IgnoreRule(pattern_glob='/base/**/build', pattern_original='Build/', ...)]

    """
    emit_self_rule = True
    emit_contents_rule = False

    # As git (dir.c): only a '#' in the first column starts a comment, and nothing is trimmed
    # at the start of a line - leading spaces are part of the pattern.
    if git_pattern.startswith("#"):
        return list()
    git_pattern = trim_trailing_spaces(git_pattern)
    if not git_pattern or ends_in_lone_backslash(git_pattern):
        return list()
    # the trimmed line, '!' included: what git check-ignore -v prints as the pattern
    pattern_original = git_pattern
    if git_pattern.startswith("!"):
        is_negation_rule = True
        git_pattern = git_pattern[1:]
    else:
        is_negation_rule = False

    if get_match_files(git_pattern):
        match_file = True
    else:
        match_file = False

    # As git (dir.c): exactly one trailing "/" is dropped. A pattern that then ends in a lone
    # backslash ("d\/") matches no path.
    if git_pattern.endswith("/"):
        git_pattern = git_pattern[:-1]
        if ends_in_lone_backslash(git_pattern):
            return list()
    match_anchored = get_match_anchored(git_pattern)
    pattern_as_git_reads_it = _rewrite_like_git(git_pattern, fold_case=fold_case)
    if pattern_as_git_reads_it is None:
        return list()
    git_pattern = pattern_as_git_reads_it

    if git_pattern.startswith("**/"):
        match_anchored = False
        git_pattern = git_pattern[3:]

    if git_pattern.endswith("/**"):
        # "abc/**" matches everything *inside* abc, but not abc itself: emit only
        # the contents rule, never a rule that matches the directory abc. A trailing
        # slash ("abc/**/") still makes the contents rule match directories only.
        emit_self_rule = False
        emit_contents_rule = True
        git_pattern = git_pattern[:-3]

    l_ignore_rules = create_rule_variations(
        pattern=git_pattern,
        pattern_original=pattern_original,
        path_base_dir=path_base_dir,
        match_file=match_file,
        emit_contents_rule=emit_contents_rule,
        match_anchored=match_anchored,
        is_negation_rule=is_negation_rule,
        source_file=path_source_file,
        source_line_number=source_line_number,
        emit_self_rule=emit_self_rule,
        fold_case=fold_case,
    )

    return l_ignore_rules


@dataclass(frozen=True, slots=True)
class _Bracket:
    """A bracket expression as git's wildmatch reads it.

    An item is ``(low, high)`` for a character or a range, or ``("[:", text)`` for a character
    class such as ``[:alpha:]``. ``close`` is the index of the closing ``]``.
    """

    negated: bool
    items: tuple[tuple[str, str], ...]
    close: int


# The names git's wildmatch knows. wcmatch knows "ascii" and "word" as well.
_GIT_CHARACTER_CLASSES = frozenset(
    ("alnum", "alpha", "blank", "cntrl", "digit", "graph", "lower", "print", "punct", "space", "upper", "xdigit")
)


def _range_items(low: str, high: str, *, fold_case: bool) -> list[tuple[str, str]]:
    """The items the range *low* to *high* stands for, beginning with the one for *low* alone.

    With case folded, the path is in lower case, and git tries each of its letters in upper case
    too, for a range only: ``[A-C]`` matches ``b`` and ``[+-[]`` any letter, but ``[B]`` not ``b``.

    >>> _range_items("a", "c", fold_case=False), _range_items("c", "a", fold_case=True)
    ([('a', 'c')], [('c', 'c')])
    >>> _range_items("+", "C", fold_case=True)
    [('+', 'C'), ('a', 'c')]
    """
    if low > high:
        return [(low, low)]
    first, last = max(low, "A"), min(high, "Z")
    if fold_case and first <= last:
        return [(low, high), (first.lower(), last.lower())]
    return [(low, high)]


def _bracket_items(git_pattern: str, start: int, *, fold_case: bool = False) -> _Bracket | None:
    """
    Read the bracket expression opening at *start* the way git's wildmatch does.

    Returns ``None`` when git gives up on it: it is not closed, or it names a character class git
    does not know. A reversed range (``c-a``) matches nothing in git, but git has already compared
    its first character on its own, so only that one is kept.

    >>> _bracket_items('[-c-a]', 0)
    _Bracket(negated=False, items=(('-', '-'), ('c', 'c')), close=5)
    >>> _bracket_items('[!]a-c]', 0)
    _Bracket(negated=True, items=((']', ']'), ('a', 'c')), close=6)
    >>> _bracket_items('[abc', 0) is None, _bracket_items('[[:foo:]]', 0) is None
    (True, True)
    """
    index = start + 1
    negated = index < len(git_pattern) and git_pattern[index] in "!^"
    index += 1 if negated else 0
    items: list[tuple[str, str]] = list()
    previous: str | None = None
    first = True
    while index < len(git_pattern):
        char = git_pattern[index]
        if char == "]" and not first:
            return _Bracket(negated, tuple(items), index)
        first = False
        class_end = _class_end(git_pattern, index)
        if class_end is not None:
            if git_pattern[index + 2 : class_end - 1] not in _GIT_CHARACTER_CLASSES:
                return None
            items.append(("[:", git_pattern[index : class_end + 1]))
            index = class_end
            previous = None
        elif char == "-" and previous is not None and git_pattern[index + 1 : index + 2] not in ("", "]"):
            high, index = _bracket_char(git_pattern, index + 1)
            items[-1:] = _range_items(previous, high, fold_case=fold_case)
            previous = None
        else:
            previous, index = _bracket_char(git_pattern, index)
            items.append((previous, previous))
        index += 1
    return None


def _bracket_char(git_pattern: str, index: int) -> tuple[str, int]:
    """The character at *index*, read past a backslash, and the index it ends at."""
    if git_pattern[index] == "\\" and index + 1 < len(git_pattern):
        return git_pattern[index + 1], index + 1
    return git_pattern[index], index


def _class_end(git_pattern: str, index: int) -> int | None:
    """The index of the ``]`` closing a ``[:name:]`` character class at *index*, if one starts there."""
    if not git_pattern.startswith("[:", index):
        return None
    close = git_pattern.find("]", index + 2)
    if close > index + 2 and git_pattern[close - 1] == ":":
        return close
    return None


def _without_char(items: tuple[tuple[str, str], ...], char: str) -> tuple[tuple[str, str], ...]:
    """Remove *char* from bracket items, splitting a range that spans it.

    >>> _without_char((('+', '0'), ('d', 'd'), ('/', '/')), '/')
    (('+', '.'), ('0', '0'), ('d', 'd'))
    """
    kept: list[tuple[str, str]] = list()
    for low, high in items:
        if low == "[:" or not low <= char <= high:
            kept.append((low, high))
            continue
        if low < char:
            kept.append((low, chr(ord(char) - 1)))
        if high > char:
            kept.append((chr(ord(char) + 1), high))
    return tuple(kept)


def _bracket_text(negated: bool, items: tuple[tuple[str, str], ...]) -> str:
    """Write bracket items for wcmatch, escaping the characters it reads specially."""

    def escaped(char: str) -> str:
        return "\\" + char if char in "\\[]!^-" else char

    if negated and not items:
        return "?"
    body = "".join(
        high if low == "[:" else escaped(low) if low == high else f"{escaped(low)}-{escaped(high)}"
        for low, high in items
    )
    return "[" + ("!" if negated else "") + body + "]"


def _bracket_for_wcmatch(bracket: _Bracket, *, windows: bool, fold_case: bool) -> str | None:
    """The bracket written so wcmatch reads it as git does, ``None`` when nothing is left to match."""
    items = _without_char(bracket.items, "/")
    if fold_case:
        # git counts every letter as upper case then, and the path is in lower case
        items = tuple(("[:", "[:lower:]") if item == ("[:", "[:upper:]") else item for item in items)
    if windows:
        items = _without_char(items, "\\")
    if not items and not bracket.negated:
        return None
    return _bracket_text(bracket.negated, items)


def _escape_matches_nothing(escaped: str, *, windows: bool, fold_case: bool) -> bool:
    """Whether a backslash before *escaped*, outside a bracket, keeps the pattern from matching any path.

    A backslash on Windows: no name holds one. An upper-case letter with case folded: git lowers
    the letters of the path and the plain letters of the pattern, but not an escaped one.

    >>> _escape_matches_nothing("A", windows=False, fold_case=True)
    True
    >>> _escape_matches_nothing("A", windows=False, fold_case=False)
    False
    """
    return (windows and escaped == "\\") or (fold_case and "A" <= escaped <= "Z")


def rewrite_brackets_like_git(
    git_pattern: str, *, windows: bool = _WINDOWS_PATHS, fold_case: bool = _FOLD_CASE
) -> str | None:
    """
    Write every bracket so that wcmatch reads it as git does; the rest is kept as written, or put
    into lower case with *fold_case*, for a path in lower case.

    Each bracket is read as git's wildmatch reads it and written again with its special characters
    escaped, since wcmatch reads several spellings differently:

    - A bracket that lists a ``/``. git matches paths with ``WM_PATHNAME``, so a bracket never
      matches ``/``: ``[d/]`` matches ``d`` and ``[!/]`` any one character. wcmatch reads a ``[``
      whose ``]`` comes after a ``/`` as a literal ``[``, so the bracket is written without the
      ``/``.
    - A bracket with a reversed range (``[-c-a]``). git matches its first character, which it
      compared on its own before it saw the ``-``; wcmatch drops the whole range.
    - On Windows, an escaped backslash (``\\\\``). git, git for Windows included, reads it as a
      literal backslash; wcmatch on Windows reads it as a path separator. No Windows path holds a
      backslash in a name, so it is dropped from a bracket, and a pattern that has one outside
      a bracket matches no path.
    - A ``[`` that is never closed (``a[b``, ``[c\\]``), and a character class git does not know
      (``[[:foo:]]``). git's wildmatch gives up on the whole pattern, so it matches no path;
      wcmatch reads them as literal characters, or knows the class (``[:word:]``, ``[:ascii:]``).

    Returns ``None`` when the pattern can match no path, such as one with a bracket left with
    nothing to match (``[/]``), one that is never closed, one with an unknown class, or, with
    *fold_case*, one with an escaped upper-case letter (see :func:`_escape_matches_nothing`).

    >>> rewrite_brackets_like_git('[d/]')
    '[d]'
    >>> rewrite_brackets_like_git('d/[!/]')
    'd/?'
    >>> rewrite_brackets_like_git('[x/[!a-e]')
    '[x\\\\[\\\\!a-e]'
    >>> rewrite_brackets_like_git('[+-/]')
    '[+-.]'
    >>> rewrite_brackets_like_git('[[:alpha:]\\\\/]')
    '[[:alpha:]]'
    >>> rewrite_brackets_like_git('a[/]b') is None
    True
    >>> rewrite_brackets_like_git('a[b') is None, rewrite_brackets_like_git('[c\\\\]') is None
    (True, True)
    >>> rewrite_brackets_like_git('[[:word:]]x') is None
    True
    >>> rewrite_brackets_like_git('[^\\\\[-[:alpha:]')
    '[!\\\\[:alpha:]'
    >>> rewrite_brackets_like_git('a\\\\[b')
    'a\\\\[b'
    >>> rewrite_brackets_like_git('[a-f]/\\\\[d/]')
    '[a-f]/\\\\[d/]'
    >>> rewrite_brackets_like_git('[-c-a]'), rewrite_brackets_like_git('x[z-a]y')
    ('[\\\\-c]', 'x[z]y')
    >>> rewrite_brackets_like_git('[!\\\\\\\\]', windows=False), rewrite_brackets_like_git('[!\\\\\\\\]', windows=True)
    ('[!\\\\\\\\]', '?')
    >>> rewrite_brackets_like_git('[c\\\\\\\\]x', windows=True)
    '[c]x'
    >>> rewrite_brackets_like_git('a\\\\\\\\b', windows=False), rewrite_brackets_like_git('a\\\\\\\\b', windows=True)
    ('a\\\\\\\\b', None)
    >>> rewrite_brackets_like_git('Ab[C-D][B][[:upper:]]', fold_case=True)
    'ab[C-Dc-d][B][[:lower:]]'
    >>> rewrite_brackets_like_git('\\\\Ab', fold_case=True) is None
    True
    """
    parts: list[str] = list()
    done = 0
    index = 0
    while index < len(git_pattern):
        char = git_pattern[index]
        if char == "\\":
            if _escape_matches_nothing(git_pattern[index + 1 : index + 2], windows=windows, fold_case=fold_case):
                return None
            index += 2
            continue
        if char != "[":
            index += 1
            continue
        bracket = _bracket_items(git_pattern, index, fold_case=fold_case)
        rewritten = None if bracket is None else _bracket_for_wcmatch(bracket, windows=windows, fold_case=fold_case)
        if bracket is None or rewritten is None:
            return None
        parts.append(_as_compared(git_pattern[done:index], fold_case=fold_case))
        parts.append(rewritten)
        done = index = bracket.close + 1
    parts.append(_as_compared(git_pattern[done:], fold_case=fold_case))
    return "".join(parts)


def _rewrite_like_git(git_pattern: str, *, fold_case: bool = _FOLD_CASE) -> str | None:
    """Write a pattern so that wcmatch reads it as git does, ``None`` when it can match no path.

    The one leading ``/`` git takes off is taken off here. Brackets come first: the ``/`` in one
    separates no path segments.

    >>> _rewrite_like_git('/a/[b/]/***'), _rewrite_like_git('//a')
    ('a/[b]/**', None)
    """
    brackets_rewritten = rewrite_brackets_like_git(git_pattern, fold_case=fold_case)
    if brackets_rewritten is None:
        return None
    slashes_rewritten = rewrite_slashes_like_git(brackets_rewritten.removeprefix("/"))
    return None if slashes_rewritten is None else collapse_asterisk_runs(slashes_rewritten)


def rewrite_slashes_like_git(git_pattern: str) -> str | None:
    """
    Write the ``/`` of a pattern so that wcmatch reads them as git does.

    The one leading and the one trailing ``/`` git takes off are already gone, and no bracket
    holds a ``/`` any more.

    Returns ``None`` when a path segment is empty (``/a``, ``a//b``, an empty pattern): no path
    has an empty segment, so git matches none, while wcmatch reads a run of ``/`` as one, and
    wcmatch 11.1 (the release Python 3.10 resolves) matches ``**/`` against every directory.

    An escaped slash is a plain ``/``, except that git does not let ``**`` stand for no directory
    in front of one: ``**\\/a`` matches ``x/a``, not ``a``.

    >>> rewrite_slashes_like_git('a/b'), rewrite_slashes_like_git('a\\\\/b')
    ('a/b', 'a/b')
    >>> [rewrite_slashes_like_git(pattern) for pattern in ('', '/a', 'a//b', 'a/', 'a/\\\\/b')]
    [None, None, None, None, None]
    >>> rewrite_slashes_like_git('**\\\\/a')
    '*/**/a'
    """
    segments: list[str] = list()
    for segment in git_pattern.split("/"):
        slash_is_escaped = ends_in_lone_backslash(segment)
        text = segment[:-1] if slash_is_escaped else segment
        if not text:
            return None
        if slash_is_escaped and text.startswith("**") and not text.strip("*"):
            segments.append("*")
        segments.append(text)
    return "/".join(segments)


def collapse_asterisk_runs(git_pattern: str) -> str:
    """
    Git reads a path segment made only of three or more asterisks as ``**``.

    >>> collapse_asterisk_runs('***/foo')
    '**/foo'
    >>> collapse_asterisk_runs('a/****/b')
    'a/**/b'
    >>> collapse_asterisk_runs('a***b/c')
    'a***b/c'
    """
    segments = git_pattern.split("/")
    return "/".join("**" if seg.startswith("***") and not seg.strip("*") else seg for seg in segments)


def trim_trailing_spaces(git_pattern: str) -> str:
    """
    Cut the final run of unescaped spaces, as git's ``trim_trailing_spaces()`` (dir.c) does.

    A backslash escapes the character after it, so an escaped space ends the run that may be
    cut, and an escaped backslash does not escape the space that follows it. Only spaces are
    cut, never tabs, and nothing at the start of the line. A line ending in a lone backslash
    is returned unchanged.

    >>> trim_trailing_spaces('something   ')
    'something'
    >>> trim_trailing_spaces('trailing 1 \\\\    ')  # the space before the escape stays
    'trailing 1 \\\\ '
    >>> trim_trailing_spaces('trailing 3 \\\\\\\\\\\\\\\\ ')  # two escaped backslashes, then a cut space
    'trailing 3 \\\\\\\\\\\\\\\\'
    >>> trim_trailing_spaces('a  \\\\ b')  # spaces inside the pattern are never touched
    'a  \\\\ b'
    >>> trim_trailing_spaces('tab\\t')  # git cuts spaces only
    'tab\\t'
    >>> trim_trailing_spaces('  lead')  # nor anything at the start
    '  lead'
    >>> trim_trailing_spaces('lone\\\\ ')  # escaped space at the very end stays
    'lone\\\\ '
    """
    cut_at: int | None = None
    index = 0
    while index < len(git_pattern):
        char = git_pattern[index]
        if char == " ":
            cut_at = index if cut_at is None else cut_at
        elif char == "\\" and index + 1 == len(git_pattern):
            return git_pattern
        else:
            cut_at = None
            index += 1 if char == "\\" else 0
        index += 1
    return git_pattern if cut_at is None else git_pattern[:cut_at]


def ends_in_lone_backslash(git_pattern: str) -> bool:
    """
    True when the pattern ends in a backslash that escapes nothing; git matches no path then.

    >>> ends_in_lone_backslash('lone\\\\')
    True
    >>> ends_in_lone_backslash('pair\\\\\\\\')
    False
    >>> ends_in_lone_backslash('plain')
    False
    """
    run = len(git_pattern) - len(git_pattern.rstrip("\\"))
    return run % 2 == 1


def get_match_anchored(git_pattern: str) -> bool:
    """
    is the pattern relative to the ignore file base directory

    If there is a separator at the beginning or middle (or both) of the
    pattern, then the pattern is relative to the directory level of the
    particular .gitignore file itself. Otherwise the pattern may also match at
    any level below the .gitignore level.

    >>> assert not get_match_anchored('')
    >>> assert not get_match_anchored('something')
    >>> assert get_match_anchored('some/thing')
    >>> assert get_match_anchored('/some/thing')
    >>> assert get_match_anchored('/some/thing/')
    >>> assert not get_match_anchored('something/')

    """
    return "/" in git_pattern.rstrip("/")


def get_match_files(git_pattern: str) -> bool:
    """
    If there is a separator at the end of the pattern then the pattern will
    match directories and their contents, otherwise the pattern can match both
    files and directories.

    >>> assert get_match_files('')
    >>> assert get_match_files('/something')
    >>> assert get_match_files('/some/thing')
    >>> assert not get_match_files('/some/thing/')
    """
    return not git_pattern.endswith("/")


def create_rule_variations(
    *,
    pattern: str,
    pattern_original: str,
    path_base_dir: pathlib.Path,
    match_file: bool,
    emit_contents_rule: bool,
    match_anchored: bool,
    is_negation_rule: bool,
    source_file: pathlib.Path | None,
    source_line_number: int | None,
    fold_case: bool,
    emit_self_rule: bool = True,
) -> list[IgnoreRule]:
    """
    create the variations of the rules, based on the parsed git line

    >>> path_base = pathlib.Path(__file__).parent.resolve()

    """
    # the directory is matched literally: "a[1]" must not act as a character class
    # git compares the directory of a .gitignore, and the work tree an absolute path lies in, as it
    # compares names, so it is folded with the pattern
    str_path_base_dir = wcmatch.glob.escape(_as_compared(str(path_base_dir).replace("\\", "/"), fold_case=fold_case))
    l_rules: list[IgnoreRule] = list()

    if match_anchored:
        pattern_resolved = str_path_base_dir + "/" + pattern
    else:
        pattern_resolved = str_path_base_dir + "/**/" + pattern

    if emit_self_rule:
        rule_match_file = IgnoreRule(
            pattern_glob=pattern_resolved,
            pattern_original=pattern_original,
            is_negation_rule=is_negation_rule,
            match_file=match_file,
            source_file=source_file,
            source_line_number=source_line_number,
        )
        l_rules.append(rule_match_file)

    if emit_contents_rule:
        rule_match_subdirs = IgnoreRule(
            pattern_glob=pattern_resolved + "/**/*",
            pattern_original=pattern_original,
            is_negation_rule=is_negation_rule,
            match_file=match_file,
            source_file=source_file,
            source_line_number=source_line_number,
        )
        l_rules.append(rule_match_subdirs)
    return l_rules


if __name__ == "__main__":
    print(
        b'this is a library only, the executable is named "igittigitt"',
        file=sys.stderr,
    )
