# Treeport Check

Audit a Git revision for Windows checkout risks, even in a bare repository or after checkout failed. Compare two snapshots to isolate new findings without installing hooks. The scanner reads Git trees without writing files. It requests that Git disable lazy fetching. Use a complete local clone for offline work.

## Install and run

Use Python 3.9+ and modern Git on PATH (tested with Git 2.54 on Windows). Download and extract the source archive from Releases. Copy treeport.py into a tools directory. No pip packages required. From that directory run

```sh
git clone --no-checkout https://github.com/octocat/Hello-World.git sample
python treeport.py -C sample HEAD
python treeport.py -C sample --root "C:/work/sample" --json HEAD
```

In a repository with both revisions available, run `python treeport.py -C sample --base HEAD~1 HEAD --json` to filter out identical existing findings. Fetch enough history first. A change to the first spelling of an alias can change the reported pair.

Exit 0 means no findings, 1 means review findings, 2 means usage or read failure. JSON is an array of objects, for example `[{"rule":"device","path":"aux","other":null}]`. Rename the reported component on a compatible filesystem and rerun before merging. For an alias, inspect both spellings including parent directories.

- device, illegal and trailing flag reserved components, invalid characters and final dots or spaces.
- alias uses NFC and Unicode case folding. This conservative heuristic can differ from a specific filesystem.
- component-length flags over 255 UTF-16 units. With --root, legacy-length flags paths at or above 260 units including the supplied folder. Long path support varies.

With `--root`, `legacy-directory-length` reports each directory (including
submodule paths) at or above 248 UTF-16 units. For example, a 248-unit
directory plus `/x` is below the file limit but can still fail during
directory creation. Supply an absolute, normalized checkout root.
These checks model a fresh checkout with Git for Windows and
`core.longpaths=false`. Try a shorter root or review the
[Git for Windows FAQ](https://github.com/git-for-windows/git-for-windows.github.io/blob/main/content/faq.md)
for long path support. Other tools can have different limits.

## Check a release ZIP before extraction

Packaging can add a long versioned folder or generate two files
whose names differ only by case. In a local Windows test, extracting
a.txt and A.txt with Python zipfile left just one file. See the
[LanguageTool report](https://github.com/languagetool-org/languagetool/issues/1584)
for an example of the impact on distributed data.

~~~sh
python treeport.py --zip release.zip --root "C:/work" --explain-length --json
~~~

Supply the destination folder. The scanner includes all folders
already inside the ZIP when measuring paths. A legacy-length finding
is a compatibility estimate. Shorten the destination or archive prefix
and check again. Rename case aliases in the package before distribution.

This mode uses Python alone and reads central directory names without
extracting files. It also reports duplicate-entry for repeated member
names and file-directory for a file used as a directory, including
implicit parents. Use --root, --explain-length and --json as needed.
Git options are unavailable.

Use trusted archives that fit in memory. Expect relative names using
forward slashes, up to 256 components deep. Drive prefixes, backslashes,
NUL, empty components and dot or dot-dot segments give exit 2. A final
slash denotes a directory. Names follow Python zipfile decoding.
Payloads, link targets, permissions and local headers are unchecked.
Passing this check does not establish extraction safety.

## How much shorter should the checkout folder be?

For a [marketplace staging checkout](https://github.com/stablyai/orca/issues/50964)
or CI workspace, pass the **final** absolute checkout folder, including
any generated directories. You can scan a clone made with --no-checkout.

```sh
python treeport.py -C sample --root "C:/build/work/project" --explain-length HEAD
python treeport.py -C sample --root "C:/p" --explain-length --json HEAD
```

The [legacy Windows](https://learn.microsoft.com/en-us/windows/win32/fileio/maximum-file-path-limitation)
checks use 259 UTF-16 units for files and a conservative 247 for directories.
Length findings gain `total_units`, `limit_units`, `shorten_by` and
`max_prefix_units`. The prefix includes one final separator. For example,
a 250-unit relative file path leaves 9 units for the prefix. The smallest
reported allowance applies across findings. Below 3, even `C:/` cannot fit.
Shorten tracked names or use long-path-aware tooling. Rerun without
`--base` to include pre-existing findings. These estimates do not model
every application's limits or resolve relative segments, links or aliases.

## Check filename byte limits

An 86-character name made of three-byte UTF-8 characters needs 258
bytes. It can pass the Windows component check and exceed the
[ext4 limit of 255 bytes](https://docs.kernel.org/filesystems/ext4/directory.html).
See [StackEdit #1506](https://github.com/benweet/stackedit/issues/1506).

```sh
python treeport.py -C sample --max-component-bytes 255 --json HEAD
python treeport.py -C sample --index --max-component-bytes 255 --base HEAD
```

Supply a positive integer. Each `component-bytes` finding reports the
path through the offending name and its individual `bytes` count.
An oversized directory is reported once even with several descendants.
The check measures raw Git names before decoding or normalization.
With `--report-non-utf8` it also checks undecodable names. The checkout
root, separators and parent names do not count toward a child's limit.
Choose the limit for your destination. Existing Windows checks still run.

## Find links that may become text files

With [core.symlinks=false](https://git-scm.com/docs/git-config#Documentation/git-config.txt-coresymlinks),
Git checks out a symbolic link as a plain file containing the target path.
For instance, a plugin expecting Markdown might receive only the text
`../shared/guide.md`. To review these paths before checkout or commit, run

```sh
python treeport.py -C sample --report-symlinks HEAD
python treeport.py -C sample --index --report-symlinks --base HEAD --json
```

The first command reports every Git mode 120000 entry as a `symlink`
finding in addition to the usual checks. The second flags new links
in the index, including regular files converted to links at the same
path. An existing link whose target changes is suppressed by the baseline.
The scan uses recorded modes regardless of local configuration. It never
follows links or checks target contents. If plain-file checkouts matter,
consider distributing copies in your release bundle. The rule is off
by default. Submodules do not count as symbolic links.

## Catch accidentally embedded repositories

Adding a nested repository can record only its commit (mode 160000,
also called a gitlink). A fresh clone then lacks the files, and without
a [submodule mapping](https://git-scm.com/docs/gitmodules) Git cannot
initialize that path. Check the staged snapshot or a committed tree:

```sh
python treeport.py -C sample --index --check-gitlinks
python treeport.py -C sample --check-gitlinks --base HEAD~1 HEAD --json
```

The check reads the exact root `.gitmodules` blob from the snapshot with
`git config --no-includes`. Unstaged edits cannot repair a staged finding.
It compares paths byte for byte and reports:

- `unmapped-gitlink` for a nested repository without a declared path.
  Decide whether to use a submodule or track the files directly. For
  a submodule, stage its path and URL in .gitmodules with the gitlink.
- `stale-module-path` for a declaration without a corresponding gitlink.
- `duplicate-module-path` for a path used more than once.
- `missing-module-url` for an absent or blank URL. A section without
  a usable path gets `missing-module-path` against .gitmodules.
- `multiple-module-paths` or `multiple-module-urls` for repeated keys.

Identical rule/path pairs collapse into one finding. A malformed config
or unreadable blob causes exit 2. URLs are not printed or tested. The
check does not fetch submodules, verify commit availability, validate
URL syntax, or inspect nested repositories. It cannot detect stale
configuration in a runner's previous checkout.

## Mixed filename encodings

By default an invalid UTF-8 path stops the scan with exit 2. To locate
such entries while continuing to check UTF-8 names, run

```sh
python treeport.py -C sample --report-non-utf8 --json HEAD
```

Each undecodable path produces one `non-utf8` finding. For example,
`{"rule":"non-utf8","path":"a\\xff","other":null,"path_hex":"61ff"}`.
Use `bytes.fromhex(row["path_hex"])` in Python for the exact Git path.
The display string can resemble a literal backslash escape. No encoding
is guessed. Name checks skip the entire undecodable path. With
`--report-symlinks`, a link still gets a separate finding with path_hex.
These findings
use exit 1 and participate in --base comparisons by exact bytes.

## Catch spelling changes across snapshots

A checkout on a case-insensitive disk can leave a directory named
Docs even though the new commit spells it docs. We reproduced this
on Windows with an untracked cache file inside Docs. Both snapshots
passed the usual alias check and Git showed no tracked changes.

~~~sh
python treeport.py --base HEAD~1 --spelling-changes HEAD
python treeport.py --base HEAD --spelling-changes --index --json
~~~

The optional spelling-change finding shows the new path and the old
one in other. It compares unique full prefixes after NFC normalization
and case folding, regardless of file contents or Git rename detection.
A changed parent appears once. Children appear separately only if their
own component spelling also changes. No pair is guessed for a prefix
with multiple spellings in either snapshot. Existing --base filtering
still applies to the ordinary findings.

Use this as a review signal. A delete and an unrelated addition can
also match. Check a fresh checkout and any local generated files before
acting. The check compares Git names and cannot see an unstaged rename
or measure the actual spelling on disk.

## Check before committing

Run `python treeport.py -C sample --index` to scan every indexed path
including existing names outside the current subdirectory. This works
before the first commit. In an existing repo, add `--base HEAD` to
ignore unchanged findings. For example, adding `docs/new.md` beside
an existing `Docs/intro.md` introduces a directory alias.

For a Git pre-commit hook, put the script at `tools/treeport.py` in
the project and run this from an executable hook in the hooks directory
(preserve any existing checks).

```sh
#!/bin/sh
python tools/treeport.py --index || exit $?
```

Use the Python command available on your PATH. Index mode requires
a working tree, rejects unmerged entries with exit 2 and accepts no
target revision. It includes intent-to-add entries, so it can report
paths that will be omitted from the commit. It does not inspect
untracked files or unstaged edits.

No submodule traversal or automatic renames. Loads paths in memory. A clean result cannot guarantee checkout on every filesystem.

Run `python -m unittest -v` in the source directory to test, including a temporary bare Git repository with Windows-incompatible paths.
