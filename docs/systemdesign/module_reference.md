# Module Reference

## Core engine - `igittigitt/igittigitt.py`

The whole matching engine lives here (pure Python, no dependency on the `git` binary).

- `IgnoreParser` - parse `.gitignore` rules (`parse_rule_files`, `parse_rule_file`,
  `add_rule`, `load_default_patterns`) and query paths (`match`, `match_with_rule`).
  Use `shutil_ignore` as the `ignore=` callback of `shutil.copytree`.
- `IncludeParser` - the inverse include / whitelist mode (directory-aware). Use
  `shutil_include` as the `copytree` filter.
- `IgnoreRule` - a slotted `@dataclass` holding one compiled rule.
- Pattern-translation helpers: `get_rules_from_git_pattern`, `rewrite_brackets_like_git`,
  `rewrite_slashes_like_git`, `collapse_asterisk_runs`, `trim_trailing_spaces`,
  `ends_in_lone_backslash`, `get_match_anchored`, `get_match_files`, `create_rule_variations`.

### From a git pattern to a wcmatch glob

wcmatch translates each pattern to a regex, but it reads a few things differently from git's
wildmatch, so `get_rules_from_git_pattern` rewrites them first:

- Exactly one trailing `/` is taken off and makes the rule directory-only, as in git's `dir.c`.
  A pattern then ending in a lone backslash (`foo\/`) matches no path.
- `rewrite_brackets_like_git` reads each bracket expression as wildmatch does (a leading `]`,
  `!` or `^`, ranges, escapes, `[:class:]`) and always writes it again with its special
  characters escaped, since wcmatch reads several spellings differently: a bracket that lists `/`
  (git never matches `/` with a bracket; wcmatch takes the `[` literally) loses the `/`, and a reversed range (`c-a`) keeps only its first character,
  which git has already compared on its own. A bracket left with nothing to match makes the
  pattern match no path; a negated one left empty becomes `?`. A bracket that is never
  closed, or that names a class git does not know (`[:word:]`, which wcmatch does know), makes the
  whole pattern match no path, because wildmatch gives up there.
- `rewrite_slashes_like_git` refuses a pattern with an empty path segment (`//a`, `a//b`, a bare
  `/`): no path has one, while wcmatch reads a run of `/` as one. An escaped `\/` is a plain `/`,
  except that `**\/b` needs at least one directory, so it is written `*/**/b`.
- On Windows wcmatch reads an escaped backslash as a path separator, while git, git for Windows
  included, reads it as a literal backslash. No Windows file name holds one, so the backslash is
  dropped from a bracket, and a pattern with one outside a bracket matches no path.

The anchoring decision (`get_match_anchored`) is taken before these rewrites, so the `/` inside
`[d/]` still anchors the pattern to its rule file's directory, as in git.

### Upper and lower case

git ignores case when `core.ignorecase` is true, which `git init` sets on a file system that ignores
case. igittigitt does not read git's configuration; the operating system decides.

- On macOS the parsers fold case as git does (`fold_case`, whose default comes from
  `_folds_case_like_git`). A rule is written in lower case when it is read, its base directory
  included, and `_highest_rule_index` and `_leads_to_a_match`, the two places every path goes
  through, put the path into lower case. Everything after that compares case exactly.
- Only `A` to `Z` are folded, since git folds bytes. wcmatch's own flag is not used for this: a regex
  that ignores case also joins the two cases of an umlaut, and the Kelvin sign and `k`.
- wildmatch lowers the letters of the path and the plain letters of the pattern, and nothing else.
  An escaped upper-case letter (`\A`) therefore makes the pattern match no path, and a single one in
  a bracket (`[A]`) matches nothing. For a range it also tries the letter in upper case, so `[A-C]`
  is written with `a-c` beside it, and `[[:upper:]]` counts every letter.
- wcmatch would ignore case on Windows by itself, with the regex flag above. igittigitt passes it
  `CASE`, so it compares case on every OS, and `fold_case` is on by default on Windows as on macOS.

### Runs of asterisks

git's wildmatch treats any run of two or more asterisks that fills a whole path segment
as `**`. `collapse_asterisk_runs` rewrites such a segment (`***`, `****`, ...) to `**`
before the leading `**/` and trailing `/**` forms are handled, so `***/build`,
`a/****/b` and `logs/***` take the same path as their `**` spellings. A run inside a
longer segment is left alone: `a***b` behaves like `a*b` and never crosses a `/`.

### Matching algorithm (git-faithful)

Rules are kept in a single ordered list (per directory by depth, then by line). A path is
evaluated by walking it top-down: if an ancestor directory is excluded (and not
re-included at its own level) the path is ignored and cannot be re-included; otherwise the
path's own last-matching rule decides. Directory exclusion therefore cascades to the whole
subtree without storing per-file state, keeping memory `O(rules)`.

"Last matching rule" is answered by `_RuleIndex`, not by testing every rule. As in git's
`dir.c`, a rule whose glob is `<base>/**/<one segment>` (a pattern without a slash) is
decided by the path's last segment: a literal segment through a dictionary, a `*suffix`
through a dictionary of suffixes, any other one-segment glob by a regex on the segment;
a base check confirms the path lies below the rule's directory. Every other rule is matched
on the full path. The highest matching rule position wins, which is what a reverse scan over
the list returned. Where the globs ignore case (Windows) a name that is not ASCII is matched
by the full scan, since `str.lower` does not fold like the regex engine. The index grows
with appended rules and is rebuilt when `rules` changed any other way.

`parse_rule_files` walks the tree in sorted order, reads each rule file when the walk meets
it, and does not enter a directory the rules read so far exclude; then it puts the rules into
git's order (shallow files first, then by path). `tests/test_rule_index.py` compares the
index with a reverse scan on random rule sets and checks which directories discovery lists.

Compatibility is verified against real `git check-ignore` in `tests/test_git_compat.py`.

## Configuration - `igittigitt/conf_igittigitt.py`

`ConfIgittIgitt` (a `pydantic` model) holds runtime options, currently
`add_default_patterns`. The module-level `conf_igittigitt` instance provides the defaults.

## Metadata - `igittigitt/__init__conf__.py`

Static package metadata constants and `print_info()` (used by the CLI `info` command),
kept in sync with `pyproject.toml`.

## CLI - `igittigitt/adapters/cli/`

A rich-click application (adapter layer) that depends only on the core engine.

- `root.py` - the root group with `--version` / `--traceback`.
- `config_load.py` - loads the layered configuration for the root group and records a load
  failure instead of raising it; `require_config` refuses a command that reads a configuration
  that did not load with exit 78 (`config`, `check`, `filter`), while `info`, `config-deploy`,
  `config-generate-examples`, `logdemo` and help still run. A malformed or conflicting `--set` and an
  invalid `--profile` name are usage errors (exit 2), checked before loading.
- `main.py` / `entry.py` / `__main__.py` - entry points with a `lib_cli_exit_tools` error
  boundary.
- `exit_codes.py` - the POSIX `ExitCode` enum (including `BROKEN_PIPE = 141`).
- `commands/info.py` - `info`.
- `commands/check.py` - `check`, mirroring `git check-ignore`; `-v` reports the deciding rule
  (negations included) with the rule file relative to `--base-dir`, and `-v -z` NUL-terminates
  each field, as git does. `tests/test_git_compat.py` compares both forms with real git.
- `commands/filter.py` - `filter`, a streaming Unix filter (stdin, `-z`, ignore/include).
- `commands/_common.py` - shared streaming/parser-building helpers (bounded memory).
