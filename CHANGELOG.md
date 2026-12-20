# Changelog

All notable changes to this project will be documented in this file following
the [Keep a Changelog](https://keepachangelog.com/) format.

This project adheres to semantic versioning: MAJOR for incompatible API changes,
MINOR for backwards-compatible functionality, PATCH for backwards-compatible fixes.

## [Unreleased]

## [2.8.2] - 2026-12-20

### Fixed

- **On Windows a rule's folder matches in either case, whatever `fold_case` says.** Windows finds
  `C:\Repo` for `c:\repo`, and git for Windows then applies the rules of that work tree and of each
  `.gitignore` in it even with `core.ignorecase=false`. With `fold_case=False` igittigitt compared
  that folder exactly, so a path spelled in another case (a lower-case drive letter, `rEPO` for
  `Repo`) matched no rule. Only the pattern after the folder compares case now, as in git. Linux
  and macOS are unchanged.

### Documentation

- The `python-gitignore` skill says which part of a rule `fold_case=False` compares on Windows and
  on other systems.
- The README's git compatibility table has a column for pathspec master (unreleased, commit
  `2652cc4`) beside pathspec 1.1.1, and its column titles name the versions measured.

## [2.8.1] - 2026-12-20

### Fixed

- **On Windows case is folded as git folds it**, as on macOS: `fold_case` is on by default there.
  Before, wcmatch ignored case on its own, which differs from git for Windows (`core.ignorecase=true`
  by default): `[A]`, `[AB]` and `\A` matched `a`, and `Ä.txt` matched `ä.txt`. Those now match
  nothing and only `Ä.txt`, as in git. `fold_case=False` now makes case count on Windows too.

### Documentation

- The README's "Git compatibility" table has a row per operating system: every case was measured on
  Linux, Windows and macOS, and igittigitt answers like git on all 73 paths on each. Six new cases
  cover upper and lower case: on Windows and macOS, where git ignores case, `*.log` matches `A.LOG`
  in git and igittigitt but not in pathspec or gitignore_parser.
  `scripts/compare_git_compat.py` runs on Windows and macOS too, checks the rows of the system it
  runs on, and `--write-readme` rewrites the table from one `--json` run per system.
- The `python-gitignore` skill: the archive pipeline archives only the files git does not ignore
  (files only, `.git` pruned, one `tar` run); a `-f` file is read from the current directory;
  `.git/info/exclude` and `core.excludesFile` are never read; a `config.d` drop-in must sort after
  the deployed `50-performance.toml`; the `[performance]` settings apply to the CLI only.

## [2.8.0] - 2026-12-17

### Added

- `IgnoreParser` and `IncludeParser` take `fold_case`: `True` ignores case as git does with
  `core.ignorecase=true`, `False` compares it. The default is `True` on macOS and `False` elsewhere.
  On Windows `False` changes nothing, since case is always ignored there.

### Changed

- **On macOS rules ignore case**, as git does there by default: `git init` sets `core.ignorecase` to
  true on a file system that ignores case. `*.log` now matches `A.LOG` and `Build/` matches `build`,
  in `IgnoreParser`, `IncludeParser`, `igittigitt check` and `igittigitt filter`, so a tree with such
  names can have more ignored (or, in include mode, more kept) paths than before. `pattern_glob` of
  a rule is in lower case there; `pattern_original` is the line as written. igittigitt reads no git
  configuration: a repository whose `core.ignorecase` differs from that default (on a case-sensitive
  APFS volume, or set by hand) gets the operating system's answer unless you pass `fold_case`. Linux
  and Windows behave as before.

### Documentation

- `scripts/compare_git_compat.py` measures the README's "Git compatibility" table again and names
  every cell that no longer holds. It is not part of the published package.

## [2.7.8] - 2026-12-15

### Documentation

- The python-gitignore skill lists three more kinds of rule line that match no path: one with a
  `[` that is never closed, one with a named class git does not know, and one with an empty path
  segment, each with the spelling that works. It also says that pathspec does not know named
  classes such as `[:alpha:]`.

## [2.7.7] - 2026-12-15

### Fixed

- A pattern with a `[` that is never closed (`a[b`, `[c\]`, `!g[h`) matches no path, as in git,
  whose wildmatch gives up on the whole pattern. wcmatch read that `[` as a literal character, so
  `a[b` ignored a file named `a[b` and `!g[h` re-included `g[h`.
- A pattern with a character class git does not know (`[[:foo:]]`, and `[[:word:]]` and
  `[[:ascii:]]`, which wcmatch knows) matches no path, as in git. `[[:word:]]` ignored every
  name of one letter, digit or `_`.
- A bracket with a range that ends in front of a class, or of text that looks like one
  (`[^\[-[:alpha:]`, `[--[:alpha:][:alpha:]]`), matches as in git. wcmatch read a class where git
  reads none, and some of these patterns made matching fail with `re.error`.
- A pattern with an empty path segment (`//a`, `a//b`) matches no path, as in git; a run of `/`
  was read as one. On Python 3.10 (wcmatch 11.1) a line holding only `/` ignored every directory.
- `**\/b` matches `b` only below a directory, as in git, not at the top.

### Documentation

- The README's git compatibility table covers character classes, brackets that are never closed
  and empty path segments (34 cases).

## [2.7.6] - 2026-12-14

### Fixed

- A bracket expression that lists a `/` (`[d/]`, `src/[!/]`, `[a-c/]x`) matches as in git: the
  `/` is never matched, so `[d/]` matches `d` and `[!/]` any one character. wcmatch read the `[`
  of such a bracket as a literal character, so these patterns matched nothing, and `[/]` matched
  a path named `[/]`, which git never ignores.
- A bracket with a reversed range matches its first character, as in git: `[-c-a]` matches `-`
  and `c`. wcmatch dropped the whole range, so `c` was not matched.
- A bracket holding an escaped backslash (`[!\\]`, `[a\\]`) matches as in git. A literal kept
  for speed was taken from the text after the backslash, so on POSIX `[!\\]` matched no path.
- On Windows an escaped backslash (`\\`) is a literal backslash, as in git for Windows, not a
  path separator: `a\\b` matches no path (it matched `a/b`), and `[!\\]` and `[c\\]x` match `x`
  and `cx` (they matched nothing).
- Only one trailing `/` is taken off a pattern, as in git: a line ending in `\/` (`foo\/`) or in
  two slashes (`foo//`) matches no path. Both ignored `foo` and everything in it.

### Documentation

- The README's git compatibility table covers bracket expressions and lines ending in `\/`
  (nineteen cases), and shows in red each answer of pathspec or gitignore_parser that differs
  from git. The PyPI page shows those answers in bold, since PyPI does not render the colour.

## [2.7.5] - 2026-12-13

### Fixed

- A `--set` value holding a byte that is not valid UTF-8 (on POSIX it reaches Python as a lone
  surrogate) is again kept as the text given. 2.7.4 handed such text to pydantic-core, which raised
  `TypeError`, and the command failed.
- Runtime floor raised: `lib_layered_config>=9.1.1`, which keeps an environment value holding such
  a byte as text too.

## [2.7.4] - 2026-12-13

### Changed

- `--set` values are read with pydantic-core (`pydantic_core.from_json`, through the existing
  `pydantic` dependency) on every interpreter, free-threaded 3.14t and 3.15t included. orjson is
  no longer a dependency and the `orjson` extra is gone: orjson ships no free-threaded build and
  carries four unpatched advisories (PYSEC-2026-4403 to 4406). The answers stay those of earlier
  releases: `NaN`, `Infinity`, `1e400` and a lone surrogate escape stay the string typed, an
  integer outside the 64-bit range is read as a float, and a value nested deeper than 1024 levels
  stays a string. A value nested deeper than pydantic-core's own limit (about 200 levels) is read
  by the stdlib reader under the same rules.

## [2.7.3] - 2026-12-01

### Changed

- `match()`, `match_with_rule()` and the `shutil.copytree` callbacks no longer build `pathlib`
  objects for each path they decide: the path and its parent directories are handled as strings.
  Building those objects was the largest remaining cost per path, most of all on Windows. Paths,
  rule order and results are unchanged; UNC and `\\?\` paths on Windows are still spelled by
  `pathlib`.

### Documentation

- README and the `python-gitignore` skill: the comparison with pathspec and gitignore_parser is
  measured again with this release (igittigitt 0.53 s / 2.08 s on 105k / 422k paths, before
  1.35 s / 5.17 s). pathspec with `re2` or `hyperscan` is now about 5x faster than igittigitt,
  and its pure-Python backend about 12x slower.

## [2.7.2] - 2026-11-30

### Changed

- `match()` is faster for rules the name index cannot answer (patterns with a `/` inside, and
  one-segment patterns with sets or several wildcards, such as `[Dd]ebug/x64` or `*.py[cod]`).
  Each such rule now keeps its compiled regex and a literal piece of text that every match must
  contain; a path without that text skips the regex. Results are unchanged.

## [2.7.1] - 2026-11-30

### Changed

- The `python-gitignore` skill documents the `is_dir=` keyword that 2.7.0 added to
  `IgnoreParser.match`, `match_with_rule` and `IncludeParser.match`, and how a path's type is
  decided without it, as in git: a string ending in `/` or a directory on disk is a directory,
  while a missing path and a symlink to a directory are files. A given `is_dir` wins. It shows
  passing the type from `os.scandir` with `follow_symlinks=False`, warns that `pathlib.Path`
  drops a trailing slash, and notes that the CLI takes a trailing `/` on a path as a directory.

## [2.7.0] - 2026-11-30

### Added

- `IgnoreParser.match`, `IgnoreParser.match_with_rule` and `IncludeParser.match` take an optional
  keyword `is_dir`. A caller that already knows a path's type (a `find -type f` stream,
  `os.scandir` entries) passes it, and no system call is made for that path.

### Fixed

- Whether a path counts as a directory now follows git: a path ending in `/`, or a directory on
  disk found by `lstat`. A dir-only rule such as `build/` no longer matches a path that does not
  exist (git takes a missing path as a file) or a symlink to a directory. A path written with a
  trailing `/` (`"logs/"`, or `igittigitt check logs/`) counts as a directory whatever is on disk,
  as in git; before, an existing file written that way still counted as a file. `pathlib.Path`
  drops a trailing slash, so pass `is_dir=True` for a directory that is not on disk.
- README: the "Git compatibility" table gains four rows on how a path's type is decided; there
  `gitignore_parser` treats every path under a dir-only rule as a directory.

## [2.6.2] - 2026-11-30

### Changed

- The `python-gitignore` skill no longer tells readers to avoid `pathspec` as "heavier" for
  filtering a `find` stream. It now says what was measured: `pathspec` 1.x with its `re2` or
  `hyperscan` backend matches one `.gitignore` 12-14x faster than igittigitt with the same
  results (the backend it picks by default once installed), falls back to a pure-Python backend
  about 5x slower than igittigitt without one, reads no `.gitignore` files itself, and has no
  directory-aware include mode. It also names the edge cases where pathspec differs from git
  (re-including a file under an excluded directory, `x/***/y`).
- README: a new "Comparison" section measures igittigitt against `pathspec` (pure-Python, `re2`
  and `hyperscan` backends) and `gitignore_parser` for speed, memory and agreement with git, says
  which Python versions the `re2` and `hyperscan` wheels cover, and lists features, including that
  `pathspec` reads no nested `.gitignore` files: you assemble them yourself. It reads features
  first, then git compatibility (with an igittigitt column beside git), then speed and memory.

## [2.6.1] - 2026-11-30

### Changed

- The `python-gitignore` skill no longer says matching costs `O(depth x rules)` per path. It
  names the rule shapes that are decided through the last-segment dictionary lookup and says
  every other rule is tried one by one, so a reader trimming a large `.gitignore` knows which
  rules cost work per path.

## [2.6.0] - 2026-11-30

### Changed

- Matching is several times faster with large `.gitignore` files. Like git, a pattern without a
  slash (`*.pyc`, `node_modules`) is now decided by the path's last segment through a dictionary
  lookup, instead of running every rule as a regular expression on every path. Results are
  unchanged.
- `parse_rule_files` no longer walks into directories the rules exclude (`node_modules`,
  `.venv`, build output) while it looks for `.gitignore` files, as git does not. The rules read
  and their order are unchanged.
- `shutil_ignore` and `shutil_include` take each name's file type from one listing of the
  directory instead of a separate system call per name.

Measured on a 112,593-entry project tree (`node_modules`, `.venv`, build output, nested
`.gitignore` files) with GitHub's Python, Node and VisualStudio templates (417 rules), median of
three interleaved runs against 2.5.2:

| Workload                                   | Linux (tmpfs)           | Windows (NTFS, VM)      |
|--------------------------------------------|-------------------------|-------------------------|
| `copytree` with `shutil_ignore`, total     | 7.38 s -> 0.77 s (9.6x) | 40.3 s -> 6.84 s (5.9x) |
| walk calling `match()` per entry, total    | 7.36 s -> 0.76 s (9.7x) | 40.2 s -> 7.04 s (5.7x) |
| `parse_rule_files` alone                   | 0.12 s -> 0.11 s (1.2x) | 2.18 s -> 1.21 s (1.8x) |
| 2,400 parsers of 1-12 rules, 23 paths each | 1.28 s -> 1.31 s (+2%)  | 10.3 s -> 10.5 s (+2%)  |

The last row is the opposite case: many short-lived parsers with few rules and few paths each, as
in a test harness. Each parser builds its lookup once and asks it only a few times, so that case
stays about 2% slower. Memory stays flat: peak growth for 100,000 and 400,000 paths through
`match()` is the same 4.3 MB, and the index adds about 0.1 to 0.2 MB for 417 rules.

## [2.5.2] - 2026-11-30

### Fixed

- `parse_rule_files` reads a nested `.gitignore` whose own name is matched by a parent rule, as
  git does. It skipped such a file, so with `*` and `!*/` in the root (or `sub/*`), the negations
  in `sub/.gitignore` were lost. A rule file is now skipped only when its directory is excluded.

## [2.5.1] - 2026-11-29

### Fixed

- A pattern ending in `/**/` (e.g. `d/**/`) matches only the directories inside `d`, as git does.
  The trailing slash was dropped for these patterns, so `d/**/` also ignored the files directly
  in `d`, and a negation such as `!*/**/` re-included files that `x/**` ignores.

## [2.5.0] - 2026-11-26

### Added

- Free-threaded CPython: CI now tests the 3.14t and 3.15t builds on Linux and Windows, and the GIL
  stays off after igittigitt and its CLI are imported. The package carries the
  `Free Threading :: 2 - Beta` classifier.

### Changed

- orjson is a dependency only below Python 3.14, because it has no free-threaded build. From 3.14
  it is the `orjson` extra (`pip install "igittigitt[orjson]"`). Without it, `--set` values are
  read with the standard library, which answers exactly as orjson does: `NaN`, `Infinity`, `1e400`
  and a lone surrogate escape stay text, and an integer outside the 64-bit range reads as a float.
- The dev extra no longer pins python-multipart, wheel, pynacl and virtualenv: no locked package
  depends on them, so each pin only installed the package itself.

## [2.4.3] - 2026-11-26

### Fixed

- Spaces in a rule line are now cut exactly as git cuts them ([#53](https://github.com/bitranox/igittigitt/issues/53),
  reported by @DicksonWu654 with two cases from git's own tests): only the final run of unescaped
  spaces goes, and a backslash escapes the character after it. `trailing 1 \    ` used to lose the
  space in front of the escape, so it did not match `trailing 1  `; `trailing 3 \\\\ ` (two escaped
  backslashes, then a space git cuts) kept its trailing space and did not match `trailing 3 \\`.
  Spaces in front of an escaped space are no longer removed (`a  \ b` matches `a   b`), and a
  trailing tab is no longer cut.
- A rule line ending in a backslash that escapes nothing (`lone\`) matches no path, as in git; it
  used to match `lone`.
- A rule file line ends only at `\n`, with one `\r` before it dropped, as in git. A lone `\r`
  inside a line used to split it in two, so the patterns differed from git's and every later line
  number reported by `check -v` was off.
- `check -v`, and the `pattern_original` of the rule `match_with_rule` returns, show the rule with
  its trailing spaces cut, which is what `git check-ignore -v` prints.

### Changed

- Leading whitespace now belongs to the pattern and a comment starts only with a `#` in the first
  column, as in git. A line such as `  *.log` used to act as `*.log` and now matches only names
  that start with two spaces; `  # note` used to be a comment and is now a pattern, and an indented
  `  !keep.log` is a pattern for a file named `  !keep.log`, not a negation, so `keep.log` stays
  ignored after `*.log`. Rule files with indented lines lose those rules, as they already do in git.
- README, skill and Quickstart notebook: a new section on spaces, backslashes and comments in rule
  lines. The test suite checks the README example against `git check-ignore`, and CI runs the
  notebook's asserts.

## [2.4.2] - 2026-11-18

### Changed

- `lib_layered_config>=8.1.0`: `DeployAction` (and `DeployResult`) are imported from the package
  root instead of the `lib_layered_config.examples` shim, which lib_layered_config 9.0.0 removes.

## [2.4.1] - 2026-11-12

### Fixed

- A failure while shutting down logging no longer replaces the command's result: `main()` used to
  end in a `RuntimeError` traceback ("Queue worker failed to stop within the allotted timeout") when a
  log sink such as an unreachable Graylog stalled lib_log_rich's queue, losing the exit code of a
  finished command. It now prints one warning on stderr and keeps the exit code.
- `display_config` takes its `output_format` as the plain value too (`"json"`), as an untyped caller passes it, instead of failing with `AttributeError: 'str' object has no attribute 'value'`.
- `notebooks/Quickstart.ipynb` installs the checkout it runs in, so CI's "Execute notebooks" job
  tests the commit under test. It used to install `git+https://github.com/...` every time, which is
  the pushed default branch, so a pull request's notebook run tested the code already there.
  Outside a checkout (a downloaded notebook) it still installs from GitHub.

### Changed

- lib_log_rich floor raised to 8.2.0, which backs off from an unreachable Graylog instead of
  stalling the logging queue.
- README and skill: `check -v` now states the exit code a negation-re-included path gives (0 with
  `-v`, 1 without, as in git) and shows the `src:line:pattern<TAB>path` line format.

## [2.4.0] - 2026-10-28

### Changed

- `check -v` prints what `git check-ignore -v` prints. A path whose deciding rule is a negation
  (`!keep.log`) is listed too and counts for exit 0; before, it was left out and could make the
  command exit 1. The rule file is named relative to `--base-dir` (`sub/.gitignore`) rather than as
  an absolute path. With `-z`, each of the four fields (source, line, pattern, path) is
  NUL-terminated, where it used to be one `source:line:pattern<TAB>path` record. Scripts that parse
  the old `-v` output need adjusting. `tests/test_git_compat.py` compares both forms with real git.
- The `lib_log_rich` floor is 8.0.3. From 8.0.0 a key in `[lib_log_rich]` that lib_log_rich does not
  know (a misspelled `console_levle`) is refused: `config`, `check` and `filter` exit 78 with one
  line naming it, instead of ignoring it and leaving the intended setting at its default. A fresh
  install of 2.3.1 already resolves lib_log_rich 8 and behaves this way; the documentation said the
  key was ignored.

### Fixed

- `--help` of `config`, `config-deploy`, `config-generate-examples` and `info` no longer shows
  doctest scaffolding (`>>> from click.testing import CliRunner`), and `config-deploy --help` no
  longer prints a literal `\b`. `config --help` names `--set` in its precedence line; `check
  --help` and `filter --help` say how `-v`, arguments, stdin, include mode and the exit codes behave.
- Documentation: DEVELOPMENT.md and CONTRIBUTING.md described scripts, workflows and make targets
  this repository no longer has; they now describe the bmk targets and the template-managed
  workflows. CONFIG.md lists the host layer and the Windows paths, names `config.toml` and the
  `config.d/` merge order, and says that `logdemo` also exits 78 on a refused `LOG_*` variable. The
  README and the skill name the bitranox-skills copy of the skill correctly
  (`coding-python-gitignore`), document `match_with_rule`'s rule, `load_default_patterns`,
  `conf_igittigitt`, the `dir_cache_max` constructor argument, positional `filter` paths, the CLI's
  `--default-patterns` default (off, unlike the library), and include mode without rules.
  ai-disclosure.md describes what CI checks today.

- `logdemo` refuses a `LOG_*` variable lib_log_rich refuses (`LOG_CONSOLE_LEVEL=bogus`) with exit 78
  and lib_log_rich's own line, as `config` does. The demo reads the variables itself, so its
  `ValueError` reached `main()` and exited with the OS errno (22 on POSIX, 87 on Windows).
- `logdemo` works with lib_log_rich 7, which takes a `ConsoleTheme` member rather than a string (it
  failed with `AttributeError: 'str' object has no attribute 'value'`); the `lib_log_rich` floor is
  now 7.2.0. `--theme` offers lib_log_rich's own theme list, so an unknown name is a usage error
  (exit 2) instead of the library's `ValueError` reaching `main()`, whose exit code was the OS errno
  (22 on POSIX, 87 on Windows).
- The test suite no longer reads the app and host configuration layers of the machine it runs on.
  An autouse fixture points lib_layered_config's three app-root variables (`LIB_LAYERED_CONFIG_ETC`,
  `_MAC_APP_ROOT`, `_PROGRAMDATA`) at an empty directory under `tmp_path`, so a system-wide deploy
  (for example a `/etc/xdg/<slug>/config.d/99-*.toml`) can no longer fail tests locally while CI stays
  green. The subprocess tests in `test_logging_dotenv_isolation.py` dropped every
  `LIB_LAYERED_CONFIG*` variable and so read the real system layers; they now keep the redirect.
- The test suite no longer reads the developer's own user configuration layer. A new autouse fixture,
  `user_layer_in_tmp_path`, points the user layer (`XDG_CONFIG_HOME`, `LIB_LAYERED_CONFIG_MAC_HOME_ROOT`,
  `_APPDATA`, `_LOCALAPPDATA`) at an empty directory under `tmp_path`; `HOME` is left alone, because
  git and uv read it.
- The doctests under `src/` no longer run against the machine's configuration layers: a fixture in
  `tests/conftest.py` never reaches them. The two layer redirects now live in a rootdir `conftest.py`,
  their variable lists in `tests/layer_roots.py`; pyproject sets `testpaths` to include `src` and
  `tests` (which keeps the root `conftest.py` out of doctest collection) and adds `tests` to
  `pythonpath` and pyright's `extraPaths`. A test checks that every doctest collected from `src/`
  gets both redirects.

## [2.3.1] - 2026-10-26

### Fixed

- A UTF-8 byte order mark at the start of a `.gitignore` is skipped, as git does. The file was read
  with the locale's encoding and the BOM became part of the first pattern, so that pattern never
  matched (e.g. a `.gitignore` saved as "UTF-8 with BOM" by Windows Notepad). Rule files are now
  read as UTF-8 on every platform. Contributed by @wleeaf (#51).
- A rule file containing bytes that are not valid UTF-8 no longer raises `UnicodeDecodeError`; such
  a pattern matches a file name with the same bytes, as in git.

## [2.3.0] - 2026-10-25

### Removed

- `IgnoreParser.last_matching_rule` (and the same attribute on `IncludeParser`, where it was
  always `None`). No match decision read it, and it often named a rule that had not decided the
  last result: after a path no rule matched it still held the previous rule, and a cached
  directory decision left it untouched. Use `match_with_rule(path)`, which returns the deciding
  rule for that path.

## [2.2.11] - 2026-10-25

### Changed

- `IgnoreParser.shutil_ignore` decides each entry without re-normalising its path through the
  public `match()`, which makes a `copytree` with a small `.gitignore` noticeably faster. The
  decisions are unchanged.

## [2.2.10] - 2026-10-25

### Fixed

- `.gitignore` files inside hidden directories (e.g. `.config/`) are read, as git does.
  `parse_rule_files` found rule files with `glob`, which skips hidden directories, so their
  rules were missing. The `.git` directory is still not searched.
- Rules from a `.gitignore` whose directory name contains glob characters (e.g. `a[1]/`) match
  as git does. The directory was put into the rule's glob unescaped, so `a[1]/.gitignore` applied
  to `a1/` instead of `a[1]/`.
- On Windows, git's user-level ignore file is found where git looks for it. Without `HOME` (the
  usual case for a Windows process), git uses `%HOMEDRIVE%%HOMEPATH%\.config\git\ignore` when that
  directory exists, otherwise `%USERPROFILE%\.config\git\ignore`. igittigitt read
  `%USERDATA%\git\ignore` instead, a file git never reads, so the user's ignore rules were missing
  and a `USERDATA` file was applied. `XDG_CONFIG_HOME` and `HOME` keep precedence, as in git.
- Setting `igittigitt.conf_igittigitt.add_default_patterns` takes effect. `parse_rule_files` read
  it once at import, so a later change was ignored; its `add_default_patterns` now defaults to
  `None`, which reads the setting when the call runs. Passing `True` or `False` works as before.

### Changed

- A `[lib_log_rich]` section with several settings of the wrong type now reports each of them,
  one `lib_log_rich.<key>: <reason>` line per setting. Before, only `service` and `environment`
  were checked first, so a wrong `service` or `environment` hid every other wrong setting. The section is now
  validated once, by lib_log_rich's own `RuntimeConfig`. A single wrong setting reports the same
  line as before.
- `igittigitt config --profile ""` is a usage error (exit 2, `profile cannot be empty`), as an
  empty `--profile` already was on the root command and on `config-deploy`. It used to fall back
  to the root's profile.

## [2.2.9] - 2026-10-22

### Fixed

- A path segment made only of three or more asterisks (e.g. `***/foo`, `a/****/b`) is read as `**`,
  as git does. It was treated as a single `*`, so `***/foo` missed `foo` and `x/y/foo`.
  Contributed by @manoj-1407 (#48). The README, the module reference and the `python-gitignore`
  skill now describe the rule, including that a run inside a segment (`a***b`) stays a single `*`.

### Changed

- The development cooldown `[tool.uv] exclude-newer` is 7 days (was 1 day): the lock admits no
  release file younger than a week, and bmk raises third-party floors only to releases at least
  that old. It is not part of the published package and changes nothing for installers.
- The dev extra pins `certifi>=2026.10.19` (PYSEC-2026-4320) and `virtualenv>=21.14.9`
  (CVE-2026-113722). Both fixes are younger than the cooldown, so `exclude-newer-package` admits
  exactly those releases until the window catches up.

## [2.2.8] - 2026-10-15

### Fixed

- The source distribution ships only the package, its tests, its docs, `README.md`, `LICENSE`,
  `CHANGELOG.md` and `pyproject.toml` (an include list). Earlier sdists also carried every other
  root file and, in a local build, anything hidden only through `.git/info/exclude` or a nested
  `.gitignore`. `tests/test_packaging.py` builds the sdist and wheel and checks both; `hatchling`
  joins the dev extra for it.

### Changed

- Ruff selects `C90` (mccabe), so a function over cyclomatic complexity 10, the house hard limit,
  now fails `make test`; before, nothing enforced it.

### Tests

- The `os_windows`, `os_macos`, `os_linux` and `os_posix` markers now skip a test off its platform
  (`pytest_runtest_setup` in `tests/conftest.py`); registered in `pyproject.toml` alone they skipped
  nothing, so a test trusting its marker ran everywhere. `tests/test_platform_markers.py` pins it.

## [2.2.7] - 2026-10-12

### Added
- Python 3.15 is a supported version: declared in the classifiers, so CI and `make test-all` run it.
- `uv.lock` is committed, and `[tool.uv] exclude-newer` sets a cooldown that keeps releases younger
  than it out of the lock. CI installs exactly the locked tree on push and pull request; the nightly
  scheduled run still resolves afresh to catch upstream breakage early.

### Changed
- The install section explains why installing with uv protects against supply-chain attacks and why
  a plain `pip install` from PyPI does not.

## [2.2.6] - 2026-10-12

### Fixed
- **A digit-only `.env` value no longer stops logging setup.** lib_layered_config 7.1 reads an
  unquoted `.env` or environment value that spells a number losslessly as an int, so
  `LIB_LOG_RICH__SERVICE=4711` reached `LoggingConfigModel` as `4711` and was refused with
  `Input should be a valid string`. The model now turns such a number back into the text the
  operator wrote; a value that is not a scalar is still refused.

## [2.2.5] - 2026-10-12

### Fixed

- **`igittigitt config` shows `performance.max_token_bytes`.** lib_layered_config masks any key
  whose name contains `token`, so this size limit printed as `***REDACTED***` in the human and
  JSON views. igittigitt now declares it not sensitive (lib_layered_config 7.1.0 `not_sensitive`),
  and the view prints its value, including one set with `--set`.

### Changed

- Dependency floors raised: `lib_layered_config>=7.1.3`, `pydantic>=2.14.0`, `lib_log_rich>=6.5.1`;
  dev `virtualenv>=21.14.6`, `rtoml>=0.14.0`.

## [2.2.4] - 2026-10-08

### Fixed

- **`build_testing()` can run a command.** Every CLI command except `check` and `filter` binds job
  context onto the process-global lib_log_rich runtime, but the testing composition's
  `init_logging` was a no-op, so `info`, `config` and the deploy commands raised
  `RuntimeError('lib_log_rich.init() must be called before using the logging API')` under
  `build_testing()`. The in-memory initializer now starts a quiet runtime: journald, event log,
  Graylog and the queue off, console at ERROR, and no `.env` loading.
- **`main()` keeps the exit code of a command that exits through click's context.** rich_click's
  `main()` returns the code of a `ctx.exit(N)` under `standalone_mode=False`; `main()` discarded
  that return value and reported 0, and its `except click.exceptions.Exit` branch could never
  fire. It now returns the code (exit code change: such a command exits N instead of 0).
- **Conflicting `--set` overrides are a usage error.** `--set a.b=1 --set a.b.c=2` escaped as a
  `TypeError` from the override nesting, and the other order, `--set a.b.c=2 --set a.b=1`,
  silently dropped the earlier override. All `--set` values are now checked together and a key
  that one gives a value and another puts a key under is refused, naming both (exit code change:
  exit 2 for every command, where the second order used to exit 0). The same key given twice still
  takes the last value; `a.b` and `a.bc` stay siblings.
- **A broken configuration file no longer disables every command.** The root group loaded the
  configuration before any subcommand option was parsed and let a load error escape, so a
  malformed `config.toml`, a `.env` that is not UTF-8 or an unreadable file made every command,
  `--help` and `config-deploy` (the command that replaces the file) exit 1. The root now records
  the failure (`adapters/cli/config_load.py`): `config`, `check` and `filter`, which read the
  configuration, refuse with exit 78 and one line naming the file, after the loader's traceback
  with `--traceback`; `info`, `config-deploy`, `config-generate-examples` and help still run
  (exit code change: 78 or 0 where every command exited 1). What the command line gets wrong is
  checked before loading, so a broken file cannot hide it: a malformed or conflicting `--set` or
  an invalid `--profile` name is a usage error (exit 2) for every command, where an invalid
  root `--profile` used to exit 22 and an invalid `config-deploy --profile` failed inside the
  deploy with exit 1. Any other exception from the loader is a bug and propagates as one.
  `config --profile X` reloads with the root's `--env-file` instead of searching for another
  `.env`.
- **Logging takes only `LOG_*` lines from a `.env`.** `init_logging` called lib_log_rich's
  `enable_dotenv()`, which copied every line of the nearest `.env` into the process environment,
  so a later configuration load (`config --profile`, the deploy's permission read) took an
  app-prefixed `.env` line for the environment layer: a prefixed `default_permissions` line in the
  working directory's `.env` refused `config-deploy`, and a prefixed `[performance]` value showed
  up in `config --profile`. Logging now copies only `LOG_*` lines, never over a variable that is
  already set, from `--env-file` when given, otherwise from the nearest `.env` up to the project
  root, without `chdir` and passing over unreadable directories; a `.env` that is not UTF-8 no
  longer stops logging.
- **An invalid `[lib_log_rich]` value is a configuration failure, not a crash of every command.**
  A value lib_log_rich refuses (a wrong type, or its own range checks such as `queue_maxsize = 0`)
  stopped every command with exit 22 and pydantic's multi-line report. It is now recorded like a load
  failure: logging starts with its defaults, `config`, `check` and `filter` exit 78 with one
  `Error:` line per problem naming the key, never the value, and `info`, `config-deploy` and help
  run (exit code change). The `InitLogging` port takes `dotenv_path`, and the root types the
  services factory instead of ignoring the type.
- **A refused `LOG_*` variable no longer disables every command (exit code change).** A value
  lib_log_rich refuses in a `LOG_*` variable, set in the environment or in the `.env` logging reads
  (`LOG_CONSOLE_LEVEL=bogus`), made every command but a bare `--help` exit 22 with lib_log_rich's
  `ValueError`. Logging now falls back to its defaults with every `LOG_*` variable hidden for that
  start (and put back afterwards), so only `config`, `check` and `filter` exit 78, and `info`,
  `config-deploy` and the help of every command run with exit 0. The 78 carries lib_log_rich's own
  message, `Error: lib_log_rich: Unknown log level: 'bogus'`, which may name neither the variable
  nor where it was set. A refused `[lib_log_rich]` value still leaves every valid `LOG_*` variable
  in force for the fallback: only a refused variable hides them.
- **`config-deploy` leaves every permission decision to lib_layered_config.** The command read
  `[lib_layered_config.default_permissions]` from its own merged configuration, so a `.env` found
  upward from the working directory decided or blocked a system deploy, and of the whole section
  only `enabled` was ever used: the configured per-layer modes never reached a deploy, and a
  section that was not a table crashed with `AttributeError`. It now passes its options and any
  `--set` of that section to `deploy_config` unchanged; the library reads the section from the
  bundled defaults, the files the deploy does not overwrite and the environment, never from
  `.env`, and applies each target's own layer modes. A refused setting exits 78 with one `Error:`
  line per problem naming the key and its source, plus a hint in the CLI's spelling when both mode
  options would get past it (exit code change: 78 where an invalid section used to exit 1 or
  deploy). "Deployed configuration" is logged after the deploy, and the report says
  "(permissions not set)" only for an explicit `--no-permissions`.
- **The documented `.env` and environment syntax for lists and tables works.** `.env.example`,
  `90-logging.toml` and `CONFIG.md` showed comma-separated `LEVEL=style` and `field=regex` pairs
  for `console_styles` and `scrub_patterns` and `host:port` / `100:60` strings for
  `graylog_endpoint` and `rate_limit`; each arrives as ONE string and is refused. They now show
  a JSON array or object (unquoted in `.env`, shell-quoted in the environment) or one key per entry
  (`LIB_LOG_RICH__SCRUB_PATTERNS__API_KEY=.+`), and say how an unquoted value is converted.
- **Tests no longer depend on test order, colour or terminal width.** An autouse fixture shuts the
  logging runtime down and restores the root logger's handlers, level and propagate flag after
  every test (production `init_logging` attaches a stdlib handler and raises the root level, which
  `runtime.shutdown()` does not undo). A second one pins rich-click's colour and width globals,
  which it reads from the terminal and from GITHUB_ACTIONS once at import, so a usage-error box
  no longer wraps a message the test looks for on a narrow terminal.

### Changed

- **Requires lib_layered_config 7.0.1**, whose `deploy_config` reads and validates the permission
  section itself. An unquoted `.env` value now converts like the environment layer, so
  `ENABLED=false` arrives as the boolean `false`.
- **`--no-permissions` together with `--dir-mode` or `--file-mode` is a usage error** (exit 2):
  a mode cannot be applied while permission setting is off.
- **`python-dotenv` is a declared dependency** (logging reads the `LOG_*` lines of a `.env` with
  it), and lib_log_rich is required at 6.3.9, the version the logging refusal is tested against.
- **`click` is a declared dependency.** The package imports it directly (`adapters/cli/main.py`)
  but only had it through rich-click. A new test fails when a module imported at run time is
  missing from `[project].dependencies`.

### Removed

- `adapters.config.permissions` (`PermissionDefaults`, `parse_mode`, `get_permission_defaults`,
  `get_modes_for_target`): lib_layered_config reads and validates the section now. `parse_mode`
  silently fell back to the default on a malformed value, and `get_modes_for_target` had no
  production caller, which is why the configured modes never took effect.

### Security

- **`config-deploy` refuses unsafe and malformed modes.** `--dir-mode -1` passed the unbounded
  octal parser and reached the deploy as mode -1, and `--dir-mode 777` or `--file-mode 666` were
  applied as given. `--dir-mode`/`--file-mode` and the configured modes are now parsed by
  lib_layered_config's `DeployMode`: only a plain octal literal inside 0..0o7777 is accepted, and
  setuid/setgid/sticky, group or world write, an execute bit on a file and a mode that takes away
  the owner's access are refused (exit 2 for an option, 78 for a configured value). A bare integer
  in the configuration is refused because it is read as decimal (`400` is `0o620`).

## [2.2.3] - 2026-07-30

### Changed

- **The shipped skill's plugin version now tracks the package version.** bmk 3.14.0 raises
  `.claude-plugin/plugin.json` to the package version on bump, push and release, and never lowers
  it. An install re-fetches a skill only when that version changes, so the two numbers drifting
  apart meant a skill edit could ship to nobody. No functional change to the library.

## [2.2.2] - 2026-07-24

### Fixed
- Latest `ruff` (0.16+) widened default rule coverage; the project's curated
  `[tool.ruff.lint]` blanket ignore list (`RUF002`, `RUF022`, `PLC0415`, `TC001-3`,
  `TC006`) is removed and every violation it was masking is fixed at the root
  instead: keyword-only params on the six flagged Click callbacks/helpers
  (`build_ignore_parser`, `cli_check`, `cli_filter`, `cli_config_deploy`,
  `_execute_deploy`, `create_rule_variations`) rather than adding rule
  suppressions, an ASCII hyphen in place of an ambiguous en-dash in a docstring,
  and top-level (rather than deferred) imports where no circular-import or
  lazy-load reason applied. A doctest in `adapters/config/permissions.py` that
  relied on `DeployTarget` moving out of `TYPE_CHECKING` is made self-contained.
- Deferred imports in `tests/*.py` are now a declared per-file ignore
  (`PLC0415`) rather than silently unflagged - they are a deliberate test idiom
  (exercising import/cache behaviour), not an oversight.

### Changed
- CI (template-managed, from `default_cicd_public`): `pip-audit` now audits this
  project's own resolved dependency tree instead of the whole `--system`
  environment, so runner-image packages we neither declare nor ship (`setuptools`,
  `pip`, `wheel`) can no longer report findings against us. `actions/cache` moves
  to v6 in the same distribution.
- Dev dependency floor: `httpx2>=2.7.0` (was `>=2.6.0`).
- `[tool.ruff.lint.flake8-type-checking].runtime-evaluated-base-classes` now
  lists `pydantic.BaseModel`, so the `TC00x` autofix leaves Pydantic model base
  classes importable at runtime instead of moving them into `TYPE_CHECKING`.
- `skills/python-gitignore/SKILL.md` example code blocks reformatted to match
  ruff's latest formatting (cosmetic only; no semantic change to the skill).
  `.claude-plugin/plugin.json` bumped to `1.0.1` to ship the change.

## [2.2.1] - 2026-07-14

A maintenance release: no library or CLI behaviour changes beyond the profile
validation fix below. The public API is unchanged.

### Fixed
- `validate_profile()` raises `ValueError` for every invalid profile again. Newer
  `lib_layered_config` raises its own `ValidationError`, which escaped the
  documented `ValueError` contract and slipped past callers' `except ValueError`
  guards; the dependency's exception is now normalised back to `ValueError`.
- Pyright strict passes against click 8.3+. The `argument` decorator's re-exported
  signature carries an unknown `type` parameter, so it joins `option` and
  `version_option` behind a fully-typed wrapper in `adapters/cli/typed_click`
  instead of the rule being disabled.

### Documentation
- `ExitCode`'s docstring no longer claims the application never exits with a
  signal code. `BROKEN_PIPE` (141) is raised directly by `check` and `filter` when
  their output pipe closes early; only 130 and 143 are informational.
- `INSTALL.md`: the install-from-tag example pointed at `v1.1.0`, a tag that was
  never cut, and the closing line named the installed command twice. Both fixed.

### Changed
- `codecov-cli` is disabled as a dev dependency. It pins `click<8.3.0`, which both
  held click at a version with a known `click.edit()` command-injection flaw and
  silently backtracked `bmk` to 3.1.7. CI uploads coverage via
  `codecov/codecov-action`, so nothing is lost.
- The bmk-managed `Makefile` regenerates at 3.6.0 (from 2.9.5), and bmk now lives
  in a per-project `.venv-bmk` tool environment rather than a shared one. This is
  the first bmk update the repo has picked up since the `click` pin was removed.
- The `[tool.pip-audit]` ignore list is now empty. Every entry it carried had
  become inert (fixed upstream, or naming a package absent from the dependency
  tree), and a stale entry silently suppresses any future advisory filed under the
  same id.

## [2.2.0] - 2026-06-26

Full rebuild of the project scaffolding on the `bitranox_template_py_cli` template
(src layout, hatchling, ruff + pyright strict, clean-architecture CLI). The public
library API (`import igittigitt; igittigitt.IgnoreParser`) is unchanged.

### Added
- **`IncludeParser`** - a directory-aware include / whitelist mode with
  `shutil_include` for use as a `shutil.copytree` filter.
- **Scriptable CLI** built on rich-click: `check` (mirrors `git check-ignore`,
  including `-v`) and `filter` (a streaming Unix filter reading paths from stdin),
  with newline- or NUL-separated (`-z`) I/O and clean SIGPIPE handling. Plus
  `info`, `config`, `config-deploy`, `config-generate-examples` and `logdemo`.
- **Layered configuration** (`lib_layered_config`) and **structured logging**
  (`lib_log_rich`). All engine/CLI tuning knobs are exposed and documented in the
  `[performance]` config section (`dir_cache_max`, `pattern_cache_max`,
  `stdin_chunk_bytes`, `max_token_bytes`) and overridable via file / `.env` / env
  var / `--set`.
- Differential test suite comparing igittigitt against real `git check-ignore`,
  plus memory-boundedness, include, config-knob and real-pipe/SIGPIPE tests.

### Changed
- **Matching is now 100% git-compatible.** The engine performs a single ordered
  pass (last-matching-pattern-wins) with correct negations, parent-directory
  exclusion blocking re-inclusion, and per-directory `.gitignore` precedence. This
  resolves the long-standing negation and nested-precedence limitations.
- Matching is memory-bounded: per-path cost is `O(depth x rules)` and memory scales
  with the number of rules, not the number of files.
- Matching is ~5x faster: globs are translated and compiled to `re.Pattern` once
  (cached), and the ancestor-directory decision is memoized in a bounded LRU - both
  keep memory bounded and preserve 100% git compatibility.
- Dropped the `attrs` runtime dependency in favour of `dataclasses` and `pydantic`.
- Python baseline raised to **3.10+** (was 3.8).
- CLI migrated from `click` to `rich-click` with `lib_cli_exit_tools`.
- Documentation moved from reStructuredText to Markdown.

### Removed
- The old two-phase (sort-and-deduplicate) rule evaluation that broke negations.

## [2.1.5] - 2024-10-16
- Final release on the previous (PizzaCutter / setuptools-scm) scaffolding.
- Earlier history: a spec-compliant gitignore parser whose negation and nested
  precedence handling was known to be incomplete (see this release's README).
