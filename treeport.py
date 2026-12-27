"""Inspect Git paths before checkout."""
import argparse
import json
import os
import re
import subprocess
import sys
import unicodedata

DEVICE = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[1-9¹²³])", re.I)


def inspect(paths, root=None):
    seen = {}
    findings = []
    for path in sorted(set(paths)):
        parts = path.split("/")
        for i, name in enumerate(parts):
            prefix = "/".join(parts[:i+1])
            key = unicodedata.normalize("NFC", prefix).casefold()
            if key in seen:
                if prefix != seen[key]:
                    findings.append(("alias", prefix, seen[key]))
                else:
                    continue
            seen.setdefault(key, prefix)
            if DEVICE.fullmatch(name.split(".")[0].rstrip(" ")):
                findings.append(("device", prefix, None))
            if name.endswith((" ", ".")):
                findings.append(("trailing", prefix, None))
            if re.search(r'[<>:"\\|?*\x00-\x1f]', name):
                findings.append(("illegal", prefix, None))
            if len(name.encode("utf-16-le", "surrogatepass")) > 510:
                findings.append(("component-length", prefix, None))
        if root and len((root.rstrip("/\\") + "/" + path).encode("utf-16-le", "surrogatepass")) >= 520:
            findings.append(("legacy-length", path, None))
    return [dict(rule=r, path=p, other=o) for r,p,o in sorted(set(findings))]


def read_tree(repo, rev):
    raw = subprocess.check_output(["git", "-C", repo, "ls-tree", "-rz", "--name-only",
                                   "--full-tree", "--end-of-options", rev],
                                  env=dict(os.environ, GIT_NO_LAZY_FETCH="1"),
                                  stderr=subprocess.PIPE)
    return [x.decode("utf8") for x in raw.split(b"\0") if x]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision", nargs="?", default="HEAD")
    parser.add_argument("-C", "--repo", default=".")
    parser.add_argument("--base", help="only report findings absent in this revision")
    parser.add_argument("--root", help="planned Windows checkout folder for legacy length checks")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        rows = inspect(read_tree(args.repo, args.revision), args.root)
        if args.base is not None:
            old = {tuple(x.items()) for x in inspect(read_tree(args.repo, args.base), args.root)}
            rows = [x for x in rows if tuple(x.items()) not in old]
    except subprocess.CalledProcessError as exc:
        print("Cannot read Git tree:", ascii(exc.stderr.decode("utf8", "replace").strip()),
              file=sys.stderr)
        return 2
    except (OSError, UnicodeError) as exc:
        print("Cannot read Git tree:", ascii(str(exc)), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(rows))
    else:
        for row in rows:
            print(row["rule"], ascii(row["path"]), "vs " + ascii(row["other"]) if row["other"] else "")
        print(len(rows), "finding(s)")
    return int(bool(rows))


if __name__ == "__main__":
    sys.exit(main())


