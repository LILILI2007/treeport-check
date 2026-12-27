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


def tree_paths(repo, rev):
    if rev is None:
        def git(*args):
            return subprocess.check_output(["git", "-C", repo, *args],
                                           env=dict(os.environ, GIT_NO_LAZY_FETCH="1"),
                                           stderr=subprocess.PIPE)

        if git("rev-parse", "--is-inside-work-tree").strip() != b"true":
            raise ValueError("--index requires a working tree")
        paths = []
        for entry in git("--no-literal-pathspecs", "ls-files", "--stage", "--full-name",
                         "-z", "--", ":/").split(b"\0"):
            if entry:
                header, path = entry.split(b"\t", 1)
                if not header.endswith(b" 0"):
                    raise ValueError("resolve index conflicts before scanning")
                paths.append(path)
        return paths
    raw = subprocess.check_output(["git", "-C", repo, "ls-tree", "-rz", "--name-only",
                                   "--full-tree", "--end-of-options", rev],
                                  env=dict(os.environ, GIT_NO_LAZY_FETCH="1"),
                                  stderr=subprocess.PIPE)
    return [x for x in raw.split(b"\0") if x]


def read_tree(repo, rev):
    return [x.decode("utf8") for x in tree_paths(repo, rev)]


def scan(repo, rev, root, report_non_utf8):
    if not report_non_utf8:
        return inspect(read_tree(repo, rev), root)
    paths = []
    invalid = []
    for raw in tree_paths(repo, rev):
        try:
            paths.append(raw.decode("utf8"))
        except UnicodeDecodeError:
            invalid.append(dict(rule="non-utf8", path=raw.decode("utf8", "backslashreplace"),
                                other=None, path_hex=raw.hex()))
    return inspect(paths, root) + invalid


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision", nargs="?")
    parser.add_argument("--index", action="store_true", help="inspect the complete Git index")
    parser.add_argument("-C", "--repo", default=".")
    parser.add_argument("--base", help="only report findings absent in this revision")
    parser.add_argument("--root", help="planned Windows checkout folder for legacy length checks")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--report-non-utf8", action="store_true",
                        help="report undecodable paths with exact bytes and check the rest")
    args = parser.parse_args()
    if args.index and args.revision is not None:
        parser.error("--index cannot be combined with a target revision")
    target = args.revision
    if target is None and not args.index:
        target = "HEAD"
    try:
        rows = scan(args.repo, target, args.root, args.report_non_utf8)
        if args.base is not None:
            old = {tuple(x.items()) for x in scan(args.repo, args.base, args.root, args.report_non_utf8)}
            rows = [x for x in rows if tuple(x.items()) not in old]
    except subprocess.CalledProcessError as exc:
        print("Cannot read Git tree:", ascii(exc.stderr.decode("utf8", "replace").strip()),
              file=sys.stderr)
        return 2
    except (OSError, ValueError) as exc:
        print("Cannot read Git tree:", ascii(str(exc)), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(rows))
    else:
        for row in rows:
            detail = "vs " + ascii(row["other"]) if row["other"] else ""
            if "path_hex" in row:
                detail = "hex=" + row["path_hex"]
            print(row["rule"], ascii(row["path"]), detail)
        print(len(rows), "finding(s)")
    return int(bool(rows))


if __name__ == "__main__":
    sys.exit(main())


