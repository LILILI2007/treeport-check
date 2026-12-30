"""Inspect Git paths before checkout or ZIP names before extraction."""
import argparse
import json
import os
import re
import subprocess
import sys
import unicodedata
import zipfile

DEVICE = re.compile(r"(?:con|prn|aux|nul|conin\$|conout\$|(?:com|lpt)[1-9¹²³])", re.I)


LIMITS = {"legacy-length": 259, "legacy-directory-length": 247}


def units(value):
    return len(value.encode("utf-16-le", "surrogatepass")) // 2


def root_prefix(root):
    return root.rstrip("/\\") + "/" if root else ""


def explain_lengths(rows, root):
    size = units(root_prefix(root))
    for row in rows:
        limit = LIMITS.get(row["rule"])
        if limit is not None:
            allowance = limit - units(row["path"])
            row.update(total_units=size + limit - allowance, limit_units=limit,
                       shorten_by=size - allowance, max_prefix_units=allowance)


def alias_key(path):
    return unicodedata.normalize("NFC", path).casefold()


def spelling_changes(before, after):
    rows = []
    for key in sorted(before.keys() & after.keys()):
        old, new = before[key], after[key]
        # Ambiguous groups are handled by the snapshot alias check.
        if old and new and old.rsplit("/", 1)[-1] != new.rsplit("/", 1)[-1]:
            rows.append(dict(rule="spelling-change", path=new, other=old))
    return rows


def inspect(paths, root=None, directory_entries=(), spellings=None):
    seen = {}
    findings = []
    base = root_prefix(root)
    checked_dirs = set()
    for path in sorted(set(paths)):
        parts = path.split("/")
        for i, name in enumerate(parts):
            prefix = "/".join(parts[:i+1])
            if base and (i < len(parts) - 1 or prefix in directory_entries):
                if prefix not in checked_dirs:
                    checked_dirs.add(prefix)
                    if units(base + prefix) > LIMITS["legacy-directory-length"]:
                        findings.append(("legacy-directory-length", prefix, None))
            key = alias_key(prefix)
            if spellings is not None and spellings.setdefault(key, prefix) != prefix:
                spellings[key] = None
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
            if units(name) > 255:
                findings.append(("component-length", prefix, None))
        if base and units(base + path) > LIMITS["legacy-length"]:
            findings.append(("legacy-length", path, None))
    return [dict(rule=r, path=p, other=o) for r,p,o in sorted(set(findings))]


def tree_entries(repo, rev):
    if rev is None:
        def git(*args):
            return subprocess.check_output(["git", "-C", repo, *args],
                                           env=dict(os.environ, GIT_NO_LAZY_FETCH="1"),
                                           stderr=subprocess.PIPE)

        if git("rev-parse", "--is-inside-work-tree").strip() != b"true":
            raise ValueError("--index requires a working tree")
        for entry in git("--no-literal-pathspecs", "ls-files", "--stage", "--full-name",
                         "-z", "--", ":/").split(b"\0"):
            if entry:
                header, path = entry.split(b"\t", 1)
                if not header.endswith(b" 0"):
                    raise ValueError("resolve index conflicts before scanning")
                mode, oid, _ = header.split()
                yield mode, path, oid
        return
    raw = subprocess.check_output(["git", "-C", repo, "ls-tree", "-rz",
                                   "--full-tree", "--end-of-options", rev],
                                  env=dict(os.environ, GIT_NO_LAZY_FETCH="1"),
                                  stderr=subprocess.PIPE)
    for entry in raw.split(b"\0"):
        if entry:
            header, path = entry.split(b"\t", 1)
            mode, _, oid = header.split()
            yield mode, path, oid


def tree_paths(repo, rev):
    return [path for mode, path, oid in tree_entries(repo, rev)]


def read_tree(repo, rev):
    return [x.decode("utf8") for x in tree_paths(repo, rev)]


def module_checks(repo, blob, gitlinks, report_non_utf8):
    sections = {}
    if blob:
        # Git config --blob can treat 0xff as EOF. Feed the raw blob via stdin.
        env = dict(os.environ, GIT_NO_LAZY_FETCH="1")
        content = subprocess.run(
            ["git", "-C", repo, "cat-file", "blob", blob.decode("ascii")],
            capture_output=True, env=env)
        if content.returncode or b"\0" in content.stdout:
            raise ValueError("unreadable or binary snapshot .gitmodules")
        proc = subprocess.run(
            ["git", "-C", repo, "config", "--no-includes", "--file", "-", "--null", "--list"],
            input=content.stdout, capture_output=True, env=env)
        if proc.returncode:
            raise ValueError("cannot parse snapshot .gitmodules")
        for entry in proc.stdout.split(b"\0"):
            key, _, value = entry.partition(b"\n")
            section, _, field = key.rpartition(b".")
            if section.startswith(b"submodule."):
                fields = sections.setdefault(section, {})
                if field in (b"path", b"url"):
                    fields.setdefault(field, []).append(value)

    issues = set()
    declared = set()
    for fields in sections.values():
        paths = fields.get(b"path", [])
        urls = fields.get(b"url", [])
        if not paths or b"" in paths:
            issues.add(("missing-module-path", b".gitmodules"))
        if len(paths) > 1:
            issues.add(("multiple-module-paths", b".gitmodules"))
        for path in filter(None, paths):
            if path in declared:
                issues.add(("duplicate-module-path", path))
            declared.add(path)
            if not urls or not all(url.strip() for url in urls):
                issues.add(("missing-module-url", path))
            if len(urls) > 1:
                issues.add(("multiple-module-urls", path))
    issues.update(("unmapped-gitlink", p) for p in gitlinks - declared)
    issues.update(("stale-module-path", p) for p in declared - gitlinks)
    for rule, raw in sorted(issues):
        yield raw_finding(rule, raw, report_non_utf8)


def raw_finding(rule, raw, report_non_utf8):
    try:
        return dict(rule=rule, path=raw.decode("utf8"), other=None)
    except UnicodeDecodeError:
        if not report_non_utf8:
            raise
        return dict(rule=rule, path=raw.decode("utf8", "backslashreplace"),
                    other=None, path_hex=raw.hex())


def scan(repo, rev, root, report_non_utf8, report_symlinks=False, check_gitlinks=False,
         max_component_bytes=None, spellings=None):
    paths = []
    invalid = []
    links = []
    blob = None
    gitlinks = set()
    directories = set()
    oversized = set()
    for mode, raw, oid in tree_entries(repo, rev):
        if max_component_bytes is not None:
            offset = 0
            for part in raw.split(b"/"):
                offset += len(part)
                if len(part) > max_component_bytes:
                    oversized.add(raw[:offset])
                offset += 1
        if check_gitlinks:
            if raw == b".gitmodules":
                if mode not in (b"100644", b"100755"):
                    raise ValueError(".gitmodules must be a regular file")
                blob = oid
            if mode == b"160000":
                gitlinks.add(raw)
        link = report_symlinks and mode == b"120000"
        try:
            path = raw.decode("utf8")
        except UnicodeDecodeError:
            if not report_non_utf8:
                raise
            invalid.append(dict(rule="non-utf8", path=raw.decode("utf8", "backslashreplace"),
                                other=None, path_hex=raw.hex()))
            if link:
                links.append(dict(invalid[-1], rule="symlink"))
            continue
        paths.append(path)
        if mode == b"160000":
            directories.add(path)
        if link:
            links.append(dict(rule="symlink", path=path, other=None))
    rows = inspect(paths, root, directories, spellings) + invalid + links
    for raw in sorted(oversized):
        row = raw_finding("component-bytes", raw, report_non_utf8)
        row["bytes"] = len(raw.rsplit(b"/", 1)[-1])
        rows.append(row)
    if check_gitlinks:
        rows.extend(module_checks(repo, blob, gitlinks, report_non_utf8))
    return rows


def scan_zip(filename, root=None):
    files, folders, entries, duplicates = set(), set(), set(), set()
    with zipfile.ZipFile(filename) as archive:
        for info in archive.infolist():
            name = info.orig_filename
            directory = name.endswith("/")
            path = name[:-1] if directory else name
            parts = path.split("/")
            if ("\0" in path or "\\" in path or re.match("[a-zA-Z]:", path) or len(parts) > 256
                    or any(p in ("", ".", "..") for p in parts)):
                raise ValueError("expected relative slash-separated ZIP names up to 256 levels")
            if name in entries:
                duplicates.add(name)
            entries.add(name)
            (folders if directory else files).add(path)
            for i in range(1, len(parts)):
                folders.add("/".join(parts[:i]))
    paths = files | {name[:-1] for name in entries if name.endswith("/")}
    rows = inspect(paths, root, folders)
    for name in sorted(duplicates):
        rows.append(dict(rule="duplicate-entry", path=name, other=None))
    for path in sorted(files & folders):
        rows.append(dict(rule="file-directory", path=path, other=None))
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("revision", nargs="?")
    parser.add_argument("--index", action="store_true", help="inspect the complete Git index")
    parser.add_argument("-C", "--repo")
    parser.add_argument("--zip", metavar="ARCHIVE", help="check ZIP names without extracting")
    parser.add_argument("--base", help="only report findings absent in this revision")
    parser.add_argument("--spelling-changes", action="store_true",
                        help="report changes of case or Unicode spelling relative to --base")
    parser.add_argument("--root", help="planned Windows checkout folder for legacy length checks")
    parser.add_argument("--explain-length", action="store_true",
                        help="show UTF-16 reduction needed for legacy findings with --root")
    parser.add_argument("--max-component-bytes", type=int, metavar="N",
                        help="flag individual Git names longer than N bytes")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--check-gitlinks", action="store_true",
                        help="compare submodule entries with the same snapshot's .gitmodules")
    parser.add_argument("--report-symlinks", action="store_true",
                        help="flag Git links that become plain files with core.symlinks=false")
    parser.add_argument("--report-non-utf8", action="store_true",
                        help="report undecodable paths with exact bytes and check the rest")
    args = parser.parse_args()
    if args.zip is not None and (args.repo is not None or args.revision is not None
            or args.base is not None or args.index or args.check_gitlinks or args.report_symlinks
            or args.report_non_utf8 or args.max_component_bytes is not None):
        parser.error("--zip cannot be combined with Git options")
    if args.repo is None:
        args.repo = "."
    if args.spelling_changes and args.base is None:
        parser.error("--spelling-changes requires --base")
    if args.explain_length and not args.root:
        parser.error("--explain-length requires --root")
    if args.max_component_bytes is not None and args.max_component_bytes < 1:
        parser.error("--max-component-bytes must be positive")
    if args.index and args.revision is not None:
        parser.error("--index cannot be combined with a target revision")
    target = args.revision
    if target is None and not args.index:
        target = "HEAD"
    try:
        options = (args.root, args.report_non_utf8, args.report_symlinks, args.check_gitlinks,
                   args.max_component_bytes)
        before, after = ({}, {}) if args.spelling_changes else (None, None)
        if args.zip is not None:
            rows = scan_zip(args.zip, args.root)
        else:
            rows = scan(args.repo, target, *options, spellings=after)
        if args.base is not None:
            old = {tuple(x.items()) for x in scan(args.repo, args.base, *options, spellings=before)}
            rows = [x for x in rows if tuple(x.items()) not in old]
            if args.spelling_changes:
                rows.extend(spelling_changes(before, after))
    except subprocess.CalledProcessError as exc:
        print("Cannot read Git tree:", ascii(exc.stderr.decode("utf8", "replace").strip()),
              file=sys.stderr)
        return 2
    except (OSError, ValueError, zipfile.BadZipFile, NotImplementedError) as exc:
        source = "ZIP" if args.zip is not None else "Git tree"
        print(f"Cannot read {source}:", ascii(str(exc)), file=sys.stderr)
        return 2
    if args.explain_length:
        explain_lengths(rows, args.root)
    if args.json:
        print(json.dumps(rows))
    else:
        for row in rows:
            detail = "vs " + ascii(row["other"]) if row["other"] else ""
            if "path_hex" in row:
                detail = "hex=" + row["path_hex"]
            if "bytes" in row:
                detail = f'{row["bytes"]} bytes ' + detail
            if "shorten_by" in row:
                detail = (f'{row["total_units"]}/{row["limit_units"]} UTF-16 units, '
                          f'shorten by {row["shorten_by"]}')
            print(row["rule"], ascii(row["path"]), detail)
        budgets = [row["max_prefix_units"] for row in rows if "max_prefix_units" in row]
        if budgets:
            if min(budgets) < 3:
                print("Even a drive root is too long for these findings.")
            else:
                print("Maximum checkout prefix including separator for reported findings:",
                      min(budgets), "UTF-16 units")
        print(len(rows), "finding(s)")
    return int(bool(rows))


if __name__ == "__main__":
    sys.exit(main())


