# igittigitt

<!-- Badges -->
[![CI](https://github.com/bitranox/igittigitt/actions/workflows/default_cicd_public.yml/badge.svg)](https://github.com/bitranox/igittigitt/actions/workflows/default_cicd_public.yml)
[![CodeQL](https://github.com/bitranox/igittigitt/actions/workflows/codeql.yml/badge.svg)](https://github.com/bitranox/igittigitt/actions/workflows/codeql.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Open in Codespaces](https://img.shields.io/badge/Codespaces-Open-blue?logo=github&logoColor=white&style=flat-square)](https://codespaces.new/bitranox/igittigitt?quickstart=1)
[![PyPI](https://img.shields.io/pypi/v/igittigitt.svg)](https://pypi.org/project/igittigitt/)
[![PyPI - Downloads](https://img.shields.io/pypi/dm/igittigitt.svg)](https://pypi.org/project/igittigitt/)
[![Code Style: Ruff](https://img.shields.io/badge/Code%20Style-Ruff-46A3FF?logo=ruff&labelColor=000)](https://docs.astral.sh/ruff/)
[![codecov](https://codecov.io/gh/bitranox/igittigitt/graph/badge.svg?token=UFBaUDIgRk)](https://codecov.io/gh/bitranox/igittigitt)
[![Maintainability](https://qlty.sh/badges/041ba2c1-37d6-40bb-85a0-ec5a8a0aca0c/maintainability.svg)](https://qlty.sh/gh/bitranox/projects/igittigitt)
[![security: bandit](https://img.shields.io/badge/security-bandit-yellow.svg)](https://github.com/PyCQA/bandit)

`igittigitt` is a spec-compliant `.gitignore` parser for Python - a library **and** a
command-line tool. Point it at `.gitignore` rules (or pass rules as strings) and ask
whether a path is ignored, or use it directly as the `ignore=` callback of
`shutil.copytree`.

## Features

- **100% git-compatible matching.** The matching engine reproduces git's algorithm
  exactly - a single ordered pass with *last-matching-pattern-wins*, correct
  **negations** (`!pattern`), the rule that a file cannot be re-included when a parent
  directory is excluded, per-directory `.gitignore` precedence, anchors, trailing-slash
  (directory-only), `**` (a segment of three or more asterisks such as `***/build` counts
  as `**` too, as in git), `*`, `?` and `[...]` character classes (ranges, `!`/`^`
  negation, `[:alpha:]`-style classes, and a `/` listed in a bracket, which git never
  matches). Compatibility is
  proven by a differential test suite that compares igittigitt against real `git
  check-ignore` on hundreds of generated cases. *(This fixes the negation and
  nested-precedence limitations of older releases.)*
- **Include / whitelist mode.** [`IncludeParser`](#whitelist--include-mode) inverts the
  logic: patterns describe what to **keep**. It is directory-aware (rsync-like), so it
  works correctly as a `copytree` filter even for deeply nested includes.
- **Memory-safe for millions of files.** Both modes stream per directory. Memory scales
  with the number of *rules*, never with the number of files or directories - so it stays
  flat on trees with millions of entries.
- **Fast with large `.gitignore` templates.** Like git, a pattern without a slash (`*.pyc`,
  `node_modules`, `__pycache__`) is decided by the path's last segment alone, through a
  dictionary lookup, so most rules are never run as a regular expression. Rule-file
  discovery does not walk into directories the rules exclude.
- **Scriptable CLI with piping.** `igittigitt check` mirrors `git check-ignore`, and
  `igittigitt filter` is a Unix filter that reads paths from stdin and prints the
  survivors - newline- or NUL-separated (`-z`), streamed, with clean SIGPIPE handling, so
  it drops cleanly into `find ... | igittigitt filter`.
- **Typed library, pure Python.** Ships `py.typed`, no runtime dependency on the `git`
  binary.

## Comparison

How igittigitt compares with the two other Python libraries for `.gitignore` matching,
[`pathspec`](https://pypi.org/project/pathspec/) and
[`gitignore_parser`](https://pypi.org/project/gitignore-parser/). Speed was measured in November
2026 with igittigitt 2.6.0, pathspec 1.1.1 and gitignore_parser 0.1.13. The features were checked
again in December 2026, against pathspec master as well. Git compatibility was measured in
December 2026 with igittigitt 2.8.2, pathspec 1.1.1 (the latest release on PyPI), pathspec master
at commit
[`2652cc4`](https://github.com/cpburnz/python-pathspec/commit/2652cc449c08370a395764594b46a78d5b4ad139)
(unreleased, after 1.1.1) and gitignore_parser 0.1.13.

### Features

|                                               | igittigitt                     | pathspec 1.1.1 and master                                                                                                   | gitignore_parser 0.1.13 |
|-----------------------------------------------|--------------------------------|-----------------------------------------------------------------------------------------------------------------------------|-------------------------|
| Reads nested per-directory `.gitignore` files | yes (`parse_rule_files`)       | **no**: it reads no files, so you find every `.gitignore`, rebase its patterns onto its directory and combine them yourself | no: one file per parser |
| Directory-aware include / whitelist mode      | yes (`IncludeParser`)          | no: `match_files` keeps the matches (`negate=True` drops them), but parent directories are not kept                         | no                      |
| `shutil.copytree` filter                      | yes                            | no                                                                                                                          | no                      |
| Command-line tool                             | yes                            | no                                                                                                                          | no                      |
| Matches without touching the disk             | no: it checks each path's type | yes                                                                                                                         | yes                     |

### Git compatibility

Checked against `git check-ignore --no-index` on Linux, Windows and macOS, each with git as
`git init` sets it up there, on 40 cases (73 paths) chosen to probe known differences: excluded
parent directories, `***`, a plain directory name, whether a path counts as a directory (git takes
a path as a directory when it ends in `/` or is a directory on disk, never a symlink to one),
bracket expressions (`[...]`) that list a `/`, hold a reversed range or a character class, or are
never closed, lines ending in `\/`, lines with an empty path segment (`//`), and upper and lower
case. igittigitt matched git on every path on all three systems. The table shows a selection of
the cases where another library differs, and the case rows, one row per system, with each answer
that differs from git in red;
[`scripts/compare_git_compat.py`](https://github.com/bitranox/igittigitt/blob/master/scripts/compare_git_compat.py)
holds all of them and measures them again on the system it runs on:

| Rules                           | Path                                 | OS      | git         | igittigitt  | pathspec 1.1.1                      | pathspec master                     | gitignore_parser 0.1.13             |
|---------------------------------|--------------------------------------|---------|-------------|-------------|-------------------------------------|-------------------------------------|-------------------------------------|
| `.venv`                         | `.venv/Lib/site-packages/m.py`       | Linux   | ignored     | ignored     | ignored                             | ignored                             | $\color{red}{\textsf{not ignored}}$ |
|                                 |                                      | Windows | ignored     | ignored     | ignored                             | ignored                             | $\color{red}{\textsf{not ignored}}$ |
|                                 |                                      | macOS   | ignored     | ignored     | ignored                             | ignored                             | $\color{red}{\textsf{not ignored}}$ |
| `x/***/y`                       | `x/y`, `x/a/b/y`                     | Linux   | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | ignored                             |
|                                 |                                      | Windows | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | ignored                             |
|                                 |                                      | macOS   | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | ignored                             |
| `build/` then `!build/keep.txt` | `build/keep.txt`                     | Linux   | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | $\color{red}{\textsf{not ignored}}$ |
|                                 |                                      | Windows | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | $\color{red}{\textsf{not ignored}}$ |
|                                 |                                      | macOS   | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | $\color{red}{\textsf{not ignored}}$ |
| `/a/` then `!/a/b/`             | `a/b/c.txt`                          | Linux   | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | ignored                             |
|                                 |                                      | Windows | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | ignored                             |
|                                 |                                      | macOS   | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | ignored                             |
| `build/`                        | `build`, a directory on disk         | Linux   | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | $\color{red}{\textsf{not ignored}}$ | ignored                             |
|                                 |                                      | Windows | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | $\color{red}{\textsf{not ignored}}$ | ignored                             |
|                                 |                                      | macOS   | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | $\color{red}{\textsf{not ignored}}$ | ignored                             |
| `logs/`                         | `logs`, a file on disk               | Linux   | not ignored | not ignored | not ignored                         | not ignored                         | $\color{red}{\textsf{ignored}}$     |
|                                 |                                      | Windows | not ignored | not ignored | not ignored                         | not ignored                         | $\color{red}{\textsf{ignored}}$     |
|                                 |                                      | macOS   | not ignored | not ignored | not ignored                         | not ignored                         | $\color{red}{\textsf{ignored}}$     |
| `gone/`                         | `gone`, not on disk                  | Linux   | not ignored | not ignored | not ignored                         | not ignored                         | $\color{red}{\textsf{ignored}}$     |
|                                 |                                      | Windows | not ignored | not ignored | not ignored                         | not ignored                         | $\color{red}{\textsf{ignored}}$     |
|                                 |                                      | macOS   | not ignored | not ignored | not ignored                         | not ignored                         | $\color{red}{\textsf{ignored}}$     |
| `link/`                         | `link`, a symlink to a directory     | Linux   | not ignored | not ignored | not ignored                         | not ignored                         | $\color{red}{\textsf{ignored}}$     |
|                                 |                                      | Windows | not ignored | not ignored | not ignored                         | not ignored                         | $\color{red}{\textsf{ignored}}$     |
|                                 |                                      | macOS   | not ignored | not ignored | not ignored                         | not ignored                         | $\color{red}{\textsf{ignored}}$     |
| `[d/]`                          | `d/f`                                | Linux   | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | $\color{red}{\textsf{not ignored}}$ |
|                                 |                                      | Windows | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | $\color{red}{\textsf{not ignored}}$ |
|                                 |                                      | macOS   | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | $\color{red}{\textsf{not ignored}}$ |
| `src/[!/]`                      | `src/a`                              | Linux   | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | $\color{red}{\textsf{error}}$       |
|                                 |                                      | Windows | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | $\color{red}{\textsf{error}}$       |
|                                 |                                      | macOS   | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | $\color{red}{\textsf{error}}$       |
| `lib/[a-c/]x`                   | `lib/bx`                             | Linux   | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | ignored                             |
|                                 |                                      | Windows | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | ignored                             |
|                                 |                                      | macOS   | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | ignored                             |
| `[/]`                           | `[/]`, a file `]` in a directory `[` | Linux   | not ignored | not ignored | not ignored                         | not ignored                         | $\color{red}{\textsf{error}}$       |
|                                 |                                      | Windows | not ignored | not ignored | not ignored                         | not ignored                         | $\color{red}{\textsf{error}}$       |
|                                 |                                      | macOS   | not ignored | not ignored | not ignored                         | not ignored                         | $\color{red}{\textsf{error}}$       |
| `[-c-a]`                        | `c`                                  | Linux   | ignored     | ignored     | $\color{red}{\textsf{error}}$       | ignored                             | $\color{red}{\textsf{error}}$       |
|                                 |                                      | Windows | ignored     | ignored     | $\color{red}{\textsf{error}}$       | ignored                             | $\color{red}{\textsf{error}}$       |
|                                 |                                      | macOS   | ignored     | ignored     | $\color{red}{\textsf{error}}$       | ignored                             | $\color{red}{\textsf{error}}$       |
| `foo\/`                         | `foo`, a directory on disk           | Linux   | not ignored | not ignored | $\color{red}{\textsf{error}}$       | not ignored                         | not ignored                         |
|                                 |                                      | Windows | not ignored | not ignored | $\color{red}{\textsf{error}}$       | not ignored                         | not ignored                         |
|                                 |                                      | macOS   | not ignored | not ignored | $\color{red}{\textsf{error}}$       | not ignored                         | not ignored                         |
| `[[:alpha:]]x`                  | `ax`                                 | Linux   | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | $\color{red}{\textsf{not ignored}}$ |
|                                 |                                      | Windows | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | $\color{red}{\textsf{not ignored}}$ |
|                                 |                                      | macOS   | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | ignored                             | $\color{red}{\textsf{not ignored}}$ |
| `[[:foo:]]`                     | `f]`                                 | Linux   | not ignored | not ignored | $\color{red}{\textsf{ignored}}$     | not ignored                         | $\color{red}{\textsf{ignored}}$     |
|                                 |                                      | Windows | not ignored | not ignored | $\color{red}{\textsf{ignored}}$     | not ignored                         | $\color{red}{\textsf{ignored}}$     |
|                                 |                                      | macOS   | not ignored | not ignored | $\color{red}{\textsf{ignored}}$     | not ignored                         | $\color{red}{\textsf{ignored}}$     |
| `a[b`                           | `a[b`                                | Linux   | not ignored | not ignored | not ignored                         | not ignored                         | $\color{red}{\textsf{ignored}}$     |
|                                 |                                      | Windows | not ignored | not ignored | not ignored                         | not ignored                         | $\color{red}{\textsf{ignored}}$     |
|                                 |                                      | macOS   | not ignored | not ignored | not ignored                         | not ignored                         | $\color{red}{\textsf{ignored}}$     |
| `[c\]`                          | `c`                                  | Linux   | not ignored | not ignored | $\color{red}{\textsf{ignored}}$     | not ignored                         | $\color{red}{\textsf{ignored}}$     |
|                                 |                                      | Windows | not ignored | not ignored | $\color{red}{\textsf{ignored}}$     | not ignored                         | $\color{red}{\textsf{ignored}}$     |
|                                 |                                      | macOS   | not ignored | not ignored | $\color{red}{\textsf{ignored}}$     | not ignored                         | $\color{red}{\textsf{ignored}}$     |
| `g*` then `!g[h`                | `g[h`                                | Linux   | ignored     | ignored     | ignored                             | ignored                             | $\color{red}{\textsf{not ignored}}$ |
|                                 |                                      | Windows | ignored     | ignored     | ignored                             | ignored                             | $\color{red}{\textsf{not ignored}}$ |
|                                 |                                      | macOS   | ignored     | ignored     | ignored                             | ignored                             | $\color{red}{\textsf{not ignored}}$ |
| `//a`                           | `a`                                  | Linux   | not ignored | not ignored | not ignored                         | not ignored                         | $\color{red}{\textsf{ignored}}$     |
|                                 |                                      | Windows | not ignored | not ignored | not ignored                         | not ignored                         | $\color{red}{\textsf{ignored}}$     |
|                                 |                                      | macOS   | not ignored | not ignored | not ignored                         | not ignored                         | $\color{red}{\textsf{ignored}}$     |
| `*.log`                         | `A.LOG`                              | Linux   | not ignored | not ignored | not ignored                         | not ignored                         | not ignored                         |
|                                 |                                      | Windows | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | $\color{red}{\textsf{not ignored}}$ | $\color{red}{\textsf{not ignored}}$ |
|                                 |                                      | macOS   | ignored     | ignored     | $\color{red}{\textsf{not ignored}}$ | $\color{red}{\textsf{not ignored}}$ | $\color{red}{\textsf{not ignored}}$ |
| `[A]x`                          | `ax`                                 | Linux   | not ignored | not ignored | not ignored                         | not ignored                         | not ignored                         |
|                                 |                                      | Windows | not ignored | not ignored | not ignored                         | not ignored                         | not ignored                         |
|                                 |                                      | macOS   | not ignored | not ignored | not ignored                         | not ignored                         | not ignored                         |
| `[AB]x`                         | `bx`                                 | Linux   | not ignored | not ignored | not ignored                         | not ignored                         | not ignored                         |
|                                 |                                      | Windows | not ignored | not ignored | not ignored                         | not ignored                         | not ignored                         |
|                                 |                                      | macOS   | not ignored | not ignored | not ignored                         | not ignored                         | not ignored                         |
| `x[!A]`                         | `xa`                                 | Linux   | ignored     | ignored     | ignored                             | ignored                             | ignored                             |
|                                 |                                      | Windows | ignored     | ignored     | ignored                             | ignored                             | ignored                             |
|                                 |                                      | macOS   | ignored     | ignored     | ignored                             | ignored                             | ignored                             |
| `\Ax`                           | `ax`                                 | Linux   | not ignored | not ignored | not ignored                         | not ignored                         | not ignored                         |
|                                 |                                      | Windows | not ignored | not ignored | not ignored                         | not ignored                         | not ignored                         |
|                                 |                                      | macOS   | not ignored | not ignored | not ignored                         | not ignored                         | not ignored                         |
| `Ä.txt`                         | `ä.txt`                              | Linux   | not ignored | not ignored | not ignored                         | not ignored                         | not ignored                         |
|                                 |                                      | Windows | not ignored | not ignored | not ignored                         | not ignored                         | not ignored                         |
|                                 |                                      | macOS   | not ignored | not ignored | not ignored                         | not ignored                         | not ignored                         |

The `build/keep.txt` and `a/b/c.txt` rows are git's rule that a file cannot be re-included when
a parent directory is excluded. A bracket expression never matches `/` in git, but its other
characters still do, and the `/` in it still anchors the pattern: `[d/]` matches `d` at the top,
and `[!/]` any one character. In `[-c-a]` the range `c-a` is reversed and matches nothing, but git
has already compared `c` on its own, so the bracket matches `-` and `c`. git takes one trailing
`/` off a line, which leaves `foo\` ending in a backslash that escapes nothing, so it matches no
path. git gives up on the whole pattern when a `[` is never closed (an escaped `\]` does not close
it) or when it does not know the character class, so `a[b`, `[c\]`, `!g[h` and `[[:foo:]]` match
no path. It takes only one leading `/` off `//a`, and no path starts with the `/` that is left.

pathspec master answers like git on every path of the comparison but one on Linux, and but two on
Windows and macOS. The one on every system is `build/` against `build`, a directory on disk:
pathspec matches strings and never looks at the disk, so it cannot know that `build` is a
directory; asked about `build/`, with the trailing slash, it gives git's answer. The second is the
`*.log` case row.

Only the case rows differ between the systems: `git init` turns `core.ignorecase` on for Windows
and macOS, so there git ignores case, and pathspec 1.1.1, pathspec master and gitignore_parser,
which compare case everywhere, do not. Where git ignores case it still does not fold a capital
letter inside a bracket or after a backslash, and it folds only the letters `A` to `Z`: `[A]x`,
`[AB]x` and `\Ax` do not match their lower-case names, `x[!A]` matches `xa`, and `Ä.txt` does not
match `ä.txt`. pathspec and gitignore_parser answer those rows the same on every system.

*error* means the library raises an exception: pathspec 1.1.1 when it reads the rules `[-c-a]` and
`foo\/`, gitignore_parser when it reads `[/]` and when it matches a path against `src/[!/]` or
`[-c-a]`.

### Speed and memory

One root `.gitignore` of 810 lines (GitHub's Python, Node and VisualStudio templates), a stream of
file paths as `find -type f` prints them, Python 3.13 on Linux, pinned to one CPU core. Each
figure is the median of three interleaved runs; gitignore_parser ran once, on the smaller set
only.

| Library                              | 105k files | 422k files | Peak memory | Compared with igittigitt |
|--------------------------------------|------------|------------|-------------|--------------------------|
| igittigitt (`IgnoreParser.match`)    | 0.53 s     | 2.08 s     | 26-27 MB    | -                        |
| pathspec, pure-Python backend        | 6.36 s     | 25.23 s    | 16 MB       | 12x slower               |
| pathspec with `google-re2` installed | 0.10 s     | 0.38 s     | 18-19 MB    | 5.3-5.5x faster          |
| pathspec with `hyperscan` installed  | 0.11 s     | 0.45 s     | 25 MB       | 4.6-4.7x faster          |
| gitignore_parser                     | 263 s      | not run    | 13 MB       | about 490x slower        |

All four pathspec and igittigitt runs ignored exactly the same files (90,386 of 105,416, and
361,919 of 421,961). gitignore_parser left 20,000 files inside a `.venv` directory unignored.
Peak memory did not grow from 105k to 422k files for igittigitt or pathspec, since the paths are
streamed rather than loaded into a list.

pathspec uses `re2` or `hyperscan` automatically once one of them is installed, and falls back to
its pure-Python backend otherwise. As of November 2026, `google-re2` publishes wheels for CPython
3.10 to 3.14 (none for 3.15), and `hyperscan` for CPython 3.10 to 3.15, both on Linux, macOS and
Windows. On a Python without a wheel, pip tries to build from source, which needs a C++ compiler
and the native library; for `google-re2` on Python 3.15 that build failed.

**Which one to use.** For one `.gitignore` applied to a list of file paths where speed matters
most, `pathspec` with `google-re2` or `hyperscan` installed is the fastest. For a real repository
tree with nested `.gitignore` files, results that must match git, a whitelist that keeps parent
directories, a `copytree` filter or a shell pipeline, use igittigitt.

---

## Install

[uv](https://docs.astral.sh/uv/) is the recommended installer.

```bash
# as a project dependency
uv add igittigitt

# as a standalone CLI tool (isolated environment, added to PATH)
uv tool install igittigitt

# run once without installing
uvx igittigitt --help

# or classic pip / pipx
pip install igittigitt
pipx install igittigitt
```

The project targets **Python 3.10+** and is tested on Linux and Windows across CPython
3.10-3.15 and the free-threaded 3.14t and 3.15t builds, and on macOS with the newest of them. See
[INSTALL.md](INSTALL.md) for every install method.

### Why we recommend uv: supply-chain protection

This repository commits a `uv.lock`. It pins every package the project needs, transitive
dependencies included, to an exact version and to the hashes of that version's files. The
`exclude-newer` setting under `[tool.uv]` in `pyproject.toml` adds a cooldown: uv leaves any
release younger than that out of the lock. CI installs from the lock, so a hijacked release that
gets pulled again within the cooldown never reaches our builds, and a file whose hash does not
match is refused.

That protection stays in this repository. The installable package declares only lower bounds
(`>=`) for its dependencies, so a plain `pip install` takes the newest release of every transitive
dependency at the moment you run it. If one of them was hijacked an hour earlier, you get the
hijacked version. `pipx install` and `uv tool install` without options do the same.

To install the command line tool with a cooldown of your own (uv then skips any release younger
than 7 days, transitive ones included), or to run the exact tree our CI tests:

```bash
uv tool install --exclude-newer "7 days" igittigitt
git clone https://github.com/bitranox/igittigitt.git && cd igittigitt && uv sync --locked && uv run igittigitt --help
```

If you depend on igittigitt in your own project, give that project the same cooldown (7 days here, as
an example) and commit the `uv.lock` that `uv add igittigitt` writes:

```toml
[tool.uv]
exclude-newer = "7 days"
```

---

## Library usage

### Ignore mode

```python
import igittigitt

parser = igittigitt.IgnoreParser()

# discover and parse every .gitignore below base_dir (per-directory precedence)
parser.parse_rule_files(base_dir="/opt/project")

# ... or add rules explicitly
parser.add_rule("*.py[cod]", base_path="/opt/project")
parser.add_rule("!keep.pyc", base_path="/opt/project")

parser.match("/opt/project/main.pyc")  # True  (ignored)
parser.match("/opt/project/keep.pyc")  # False (re-included by the negation)

ignored, rule = parser.match_with_rule("/opt/project/main.pyc")
rule.pattern_original  # '*.py[cod]' - the deciding rule, also returned for a negation
```

`match_with_rule` returns `(ignored, rule)`; the rule (or `None` when nothing matched) carries
`pattern_original`, `is_negation_rule`, `source_file` and `source_line_number` (both `None` for a
rule added with `add_rule`).

Rules ending in `/` (`build/`) match directories only, so `match` needs to know whether a path is
one. It decides as git does: a directory when the path is a string ending in `/` or is a directory
on disk; anything else is a file, including a path that does not exist and a symlink to a
directory. A `pathlib.Path` drops a trailing slash, so pass `is_dir=True` for a directory that is
not on disk. When you already know the type (a `find -type f` stream, `os.scandir` entries), pass
`is_dir=` and no system call is made:

```python
parser.match("/opt/project/build/")  # a directory, written with the slash
parser.match("/opt/project/build", is_dir=True)  # the same, said explicitly
parser.match("/opt/project/build/out.o", is_dir=False)  # a file, no stat
```

`parse_rule_files` also loads git's user-level ignore file (`$XDG_CONFIG_HOME/git/ignore`, or
`~/.config/git/ignore`), as git does: pass `add_default_patterns=False` to skip it, set
`igittigitt.conf_igittigitt.add_default_patterns = False` to change that default for later calls, or
call `load_default_patterns(base_dir)` to add it to a parser on its own. `IgnoreParser(dir_cache_max=N)`
sets the directory-decision cache for one parser (see `[performance]` below).

Use it as a `shutil.copytree` filter to copy a tree without the ignored files:

```python
import shutil, igittigitt

parser = igittigitt.IgnoreParser()
parser.parse_rule_files(base_dir="src_tree")
shutil.copytree("src_tree", "dst_tree", ignore=parser.shutil_ignore)
```

### Upper and lower case

On Linux case counts: `*.log` does not match `A.LOG`. On macOS and Windows case is ignored, as in
git, where `git init` sets `core.ignorecase` to true if the file system ignores case: `*.log`
matches `A.LOG` and `Build/` matches a directory `build`. The directory a rule file lies in is
compared the same way.

On macOS and Windows the result is git's in the details too. Only the letters `A` to `Z` have
another case, so a rule with an umlaut matches only the case it is written in. A single upper-case
letter in a bracket (`[A]`) or behind a backslash (`\A`) matches nothing, while a range (`[A-C]`)
and `[[:upper:]]` match letters of either case.

igittigitt reads no git configuration, so the operating system decides, not the repository. For a
repository whose `core.ignorecase` differs from that default (on a case-sensitive APFS volume, or
set by hand), say so with `fold_case`, which both parsers take:

```python
parser = igittigitt.IgnoreParser(fold_case=False)  # as git with core.ignorecase=false
parser = igittigitt.IgnoreParser(fold_case=True)  # as git with core.ignorecase=true
```

The command line has no such option and always uses the default of the operating system.

### Spaces, backslashes and comments in rule lines

A rule line is read exactly as git reads it. Git cuts only the final run of *unescaped* spaces;
a backslash escapes the character after it, so `\ ` keeps a space and `\\` is a literal
backslash. Tabs are never cut, and nothing is cut at the start of a line: leading spaces are part
of the pattern, and only a `#` in the first column starts a comment, so an indented `  !keep.log`
is a pattern for a file of that name, not a negation. A blank or spaces-only line, and a line
ending in a backslash that escapes nothing (`lone\`), match no path. So does a line ending in
`\/` (`lone\/`): as in git, one trailing `/` is taken off, which leaves a lone backslash. On
Windows `\\` is a literal backslash too, as in git for Windows, not a path separator; no Windows
file name holds one, so there a pattern with `\\` outside a bracket matches no path, while a
`\\` inside a bracket adds no character to it (`[c\\]x` matches only `cx`).
Three more kinds of line match no path, in git and here: one with a `[` that is never closed
(`a[b`; write `a\[b` for a file of that name), one with a character class git does not know
(`[[:word:]]`), and one with an empty path segment (`a//b`).
`pattern_original` and `check -v` show the line with its trailing spaces cut, as
`git check-ignore -v` does.

```python
import igittigitt

parser = igittigitt.IgnoreParser()
for line in [
    "*.log   ",  # trailing spaces are cut: the rule is "*.log"
    r"name\ ",  # an escaped space stays: matches "name "
    r"two \    ",  # the plain space before it stays too: matches "two  "
    r"pair \\\\ ",  # "pair", a space, 2 escaped backslashes; the last space is cut
    "tab\t",  # a tab is never cut: matches "tab<TAB>", not "tab"
    "  indented",  # leading spaces belong to the pattern
    "  # not a comment",  # only a '#' in the first column starts a comment
    "# a comment",
    r"\#hash",  # escape a leading '#' to match a name that starts with one
    "  !keep.log",  # not a negation: a pattern for the name "  !keep.log"
    "lone\\",  # ends in one unpaired backslash: matches nothing
]:
    parser.add_rule(line, base_path="/opt/project")

parser.match("/opt/project/app.log")  # True
parser.match("/opt/project/name ")  # True
parser.match("/opt/project/name")  # False
parser.match("/opt/project/two  ")  # True  (two spaces)
parser.match("/opt/project/two ")  # False
parser.match(r"/opt/project/pair \\")  # True  (two backslashes)
parser.match("/opt/project/tab\t")  # True
parser.match("/opt/project/tab")  # False
parser.match("/opt/project/  indented")  # True
parser.match("/opt/project/indented")  # False
parser.match("/opt/project/  # not a comment")  # True
parser.match("/opt/project/#hash")  # True
parser.match("/opt/project/keep.log")  # True  (still ignored by *.log)
parser.match("/opt/project/lone")  # False
```

The same rules apply to every rule file the parser reads and to the CLI's `--rule` (`-r`)
values. `add_rule` takes one line without its line ending and removes nothing beyond git's own
cut of trailing spaces, so never `.strip()` a line before passing it, but do drop the whole line
ending you read with it (`\r\n` or `\n`) and a byte order mark on the first line: a `\r` or BOM
left on the line becomes part of the pattern. To load a rule file, call `parse_rule_file` instead
of reading it yourself; like git, it ends a line only at `\n`, drops one `\r` before it, and skips
a leading UTF-8 byte order mark. The names in this example are POSIX file names; Windows allows no
backslash or tab anywhere in a file name, and no trailing space.

### Whitelist / include mode

`IncludeParser` keeps only what matches; everything else is dropped. Including a
directory keeps its whole subtree, and unanchored patterns are found at any depth:

```python
import shutil, igittigitt

inc = igittigitt.IncludeParser()
inc.add_rule("*.py", base_path="src_tree")  # keep only python files...
inc.add_rule("docs/", base_path="src_tree")  # ...and the whole docs/ subtree

# copy only the kept files (parent directories are descended into automatically)
shutil.copytree("src_tree", "dst_tree", ignore=inc.shutil_include)

inc.match("src_tree/pkg/deep.py")  # True  (kept)
```

`IncludeParser` reads rule files the same way (`parse_rule_file`, `parse_rule_files`) and takes the
same `dir_cache_max` argument.

---

## CLI usage

```bash
# which of these paths are ignored? (like `git check-ignore`)
igittigitt check -C /path/to/repo a.log src/main.py
#   exit 0 if at least one path is ignored, 1 if none

# show the deciding rule (source:line:pattern), like `git check-ignore -v`: as in git, a
# path a negation re-includes is listed too and that makes the exit 0 (without -v it is
# not ignored: exit 1); the rule file is named relative to -C
igittigitt check -C /path/to/repo -v a.log

# Unix filter: drop ignored paths from a stream
find . -type f | igittigitt filter

# keep only what matches the include patterns
find . -type f | igittigitt filter --include -r '*.py'

# paths can also be given as arguments
igittigitt filter -C /path/to/repo a.log src/main.py

# a path ending in / is taken as a directory, as in git: with rule build/, `build/` is
# ignored even when no build directory exists, and a missing `build` is not
igittigitt check -C /path/to/repo build/

# NUL-separated I/O for paths with spaces/newlines
find . -print0 | igittigitt filter -z | xargs -0 ...

# inline rules and explicit ignore files
igittigitt check -r '*.tmp' -f .gitignore --stdin < paths.txt
```

### Global options

| Option                         | Description                                                                           |
|--------------------------------|---------------------------------------------------------------------------------------|
| `--version`                    | Print the version and exit.                                                           |
| `--traceback / --no-traceback` | Show a full Python traceback on errors (default: off).                                |
| `--profile NAME`               | Load configuration from a named profile.                                              |
| `--set SECTION.KEY=VALUE`      | Override one config value (repeatable), e.g. `--set performance.dir_cache_max=16384`. |
| `--env-file PATH`              | Use an explicit `.env` file (skips the upward search).                                |
| `-h, --help`                   | Show help.                                                                            |

### Commands

| Command                    | What it does                                                                                                                                                                   |
|----------------------------|--------------------------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `info`                     | Print resolved package metadata.                                                                                                                                               |
| `check [PATHS...]`         | Print the paths that are ignored (mirrors `git check-ignore`, `-v` included). Reads stdin with `--stdin`, `-`, or when no path is given. Exit `0` if any matched, `1` if none. |
| `filter [PATHS...]`        | Unix filter: read paths from stdin (or the arguments) and print the survivors. `--include` switches to whitelist mode. Exit `0`.                                               |
| `config`                   | Print the merged, layered configuration (with provenance).                                                                                                                     |
| `config-deploy`            | Write the default config files into the app/host/user config directories.                                                                                                      |
| `config-generate-examples` | Write example config files you can copy and edit.                                                                                                                              |
| `logdemo`                  | Emit sample log records; `--theme classic\|dark\|neon\|pastel` previews a console theme.                                                                                       |

Shared `check` / `filter` options: `-C/--base-dir`, `-f/--gitignore FILE` (repeatable),
`-r/--rule PATTERN` (repeatable), `--scan/--no-scan`, `--default-patterns`, `-z/--zero`
(NUL I/O), `check` only: `-v/--verbose` and `--stdin`, `filter` only: `-i/--include`.

Two defaults differ from what you might expect:

- `--default-patterns` is off on the command line, while `parse_rule_files` loads git's user-level
  ignore file by default. `git check-ignore` reads that file too, so pass `--default-patterns`
  when `check` must answer exactly as git does on your machine.
- `--include` keeps only what the `-r`/`-f` rules match; it never scans for `.gitignore` files, so
  with neither option it prints nothing. `--scan` and `--default-patterns` apply to ignore mode.

With `-v -z`, `check` writes each record as four NUL-terminated fields
(`source`, `line`, `pattern`, `path`), as `git check-ignore -v -z` does.

`check` and `filter` stream their input and write results immediately, with clean
`SIGPIPE` handling - so `... | igittigitt filter | head` works without a traceback; the
command then exits `141`.

---

## Configuration

igittigitt uses [lib_layered_config](https://github.com/bitranox/lib_layered_config):
settings are merged from, lowest to highest precedence,

```
bundled defaults -> app -> host -> user -> .env file -> environment variables -> --set
```

Inspect the effective configuration with `igittigitt config`, and deploy editable copies
with `igittigitt config-deploy`. Override a single value per run with `--set`, in a `.env`
file as `SECTION__KEY=value`, or via an environment variable as `IGITTIGITT___SECTION__KEY=value`.
When a configuration file cannot be loaded, `config`, `check` and `filter` exit `78` with one line
naming it, while `info`, `config-deploy` (which replaces the file), `config-generate-examples`,
`logdemo` and `--help` still run; a malformed `--set` or an invalid `--profile` name exits `2`. See [CONFIG.md](CONFIG.md).

### `[performance]` - engine and CLI tuning

These knobs only affect speed and cache memory, never which paths match. Defaults were
chosen by measurement; all keep memory bounded.

| Key                 | Default   | Meaning                                                                                                                                                      |
|---------------------|-----------|--------------------------------------------------------------------------------------------------------------------------------------------------------------|
| `dir_cache_max`     | `8192`    | Capacity of the per-parser directory-decision LRU cache (`0` disables it). The main speed-up on tree-shaped workloads; memory is `O(this)`, not `O(#files)`. |
| `pattern_cache_max` | `4096`    | Capacity of the process-wide compiled-regex cache (keyed by distinct pattern).                                                                               |
| `stdin_chunk_bytes` | `65536`   | Read granularity for streaming paths from stdin.                                                                                                             |
| `max_token_bytes`   | `1048576` | Per-path safety bound; a separator-less token larger than this is rejected instead of buffered unbounded.                                                    |

Example: `igittigitt --set performance.dir_cache_max=32768 filter -C repo`.

### `[lib_log_rich]` - logging

Logging is provided by [lib_log_rich](https://github.com/bitranox/lib_log_rich). The
`[lib_log_rich]` section configures console level/theme, journald/eventlog/Graylog
backends, queueing, scrubbing and payload limits. Every key is documented inline in the
deployed `config.d/90-logging.toml`; for example set the console level with
`igittigitt --set lib_log_rich.console_level=DEBUG info` or
`IGITTIGITT___LIB_LOG_RICH__CONSOLE_LEVEL=DEBUG`.

The full, commented settings live in the bundled config files (see `config-generate-examples`)
and in [CONFIG.md](CONFIG.md).

---

## Claude Code skill

This repo is itself a [Claude Code](https://docs.claude.com/en/docs/claude-code)
plugin/marketplace and ships a skill ([`skills/python-gitignore/`](skills/python-gitignore/SKILL.md))
that teaches Claude how to install, configure and use igittigitt (library, CLI, and bash
piping). Install it in any project:

```text
/plugin marketplace add bitranox/igittigitt
/plugin install igittigitt
```

The same skill is also mirrored in the central bitranox marketplace
(<https://github.com/bitranox/bitranox-skills>) as `coding-python-gitignore`.

---

## AI transparency

This project was built by a human with AI assistance, used as a tool under human direction.

- [ai-stance.md](ai-stance.md) - why we work this way and how we think about AI in software.
- [ai-disclosure.md](ai-disclosure.md) - exactly where AI was and was not used in this project,
  and what has and has not been tested.

## Naming

*igittigitt* is German: the doubled *igitt*, what German speakers, and children above all, cry out
when something disgusts them, much like "yuck!" in English. It suits the files you would rather git
never saw.

---

## Further Documentation

- [INSTALL.md](INSTALL.md) - every installation method.
- [DEVELOPMENT.md](DEVELOPMENT.md) - make targets, testing, release workflow.
- [CHANGELOG.md](CHANGELOG.md) - release history.
- [CONTRIBUTING.md](CONTRIBUTING.md) - how to contribute.
