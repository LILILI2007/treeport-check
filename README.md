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
is guessed. Other rules skip the entire undecodable path. These findings
use exit 1 and participate in --base comparisons by exact bytes.

Checks committed tree entries only. No submodule traversal, working tree checks or automatic renames. Loads paths in memory. A clean result cannot guarantee checkout on every filesystem.

Run `python -m unittest -v` in the source directory to test, including a temporary bare Git repository with Windows-incompatible paths.
