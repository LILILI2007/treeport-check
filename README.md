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

Checks committed tree entries only. No submodule traversal, working tree checks or automatic renames. Requires UTF-8 paths. Loads paths in memory. A clean result cannot guarantee checkout on every filesystem.

Run `python -m unittest -v` in the source directory to test, including a temporary bare Git repository with Windows-incompatible paths.
