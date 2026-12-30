import json
import subprocess
import sys
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from treeport import inspect, scan_zip


class ArchiveChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.archive = Path(tmp.name) / "input.zip"

    def rules(self, *names, root=None):
        with zipfile.ZipFile(self.archive, "w") as z, warnings.catch_warnings():
            warnings.simplefilter("ignore", UserWarning)
            for name in names:
                z.writestr(name, b"")
        return [(row["rule"], row["path"]) for row in scan_zip(self.archive, root)]

    def test_explicit_directory(self):
        self.assertEqual(self.rules("pkg/readme", "pkg/", "pkg/docs/"), [])

    def test_alias_and_reserved(self):
        self.assertEqual(self.rules("Docs/aux", "docs/test"),
                         [("alias", "docs"), ("device", "Docs/aux")])

    def test_duplicates(self):
        self.assertEqual(self.rules("x", "x", "x"), [("duplicate-entry", "x")])

    def test_file_directory(self):
        for name in ["x/", "x/y"]:
            self.assertEqual(self.rules("x", name), [("file-directory", "x")])

    def test_empty_directory_length(self):
        path = "x" * 245
        self.assertEqual(self.rules(path + "/", root="C:/"),
                         [("legacy-directory-length", path)])

    def test_nonportable_structure(self):
        for name in ["../a", "a//b", "./a", "C:/a", "/a", "a/" * 257]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                self.rules(name)

    def test_backslash(self):
        # Windows zipfile normalizes separators on write.
        self.rules("a!b")
        self.archive.write_bytes(self.archive.read_bytes().replace(b"a!b", b"a\\b"))
        with self.assertRaises(ValueError):
            scan_zip(self.archive)

    def test_bad_input(self):
        self.archive.write_bytes(b"bad")
        for extra in [[], ["--index"], ["--base", "HEAD"], ["HEAD"], ["-C", "."]]:
            p = subprocess.run([sys.executable, str(Path(__file__).with_name("treeport.py")),
                                "--zip", self.archive, *extra], capture_output=True)
            self.assertEqual(p.returncode, 2)
            self.assertNotIn(b"Traceback", p.stderr)
            self.assertIn(b"Cannot read ZIP" if not extra else b"--zip cannot", p.stderr)


class Checks(unittest.TestCase):
    def changes(self, before, after):
        from treeport import spelling_changes
        old, new = {}, {}
        inspect(before, spellings=old)
        inspect(after, spellings=new)
        return [(x["other"], x["path"]) for x in spelling_changes(old, new)]

    def test_parent_spelling_only_once(self):
        self.assertEqual(self.changes(["Docs/a", "Docs/b"], ["docs/a", "docs/c"]),
                         [("Docs", "docs")])

    def test_nested_and_unicode(self):
        self.assertEqual(self.changes(["Docs/é"], ["docs/e\u0301"]),
                         [("Docs", "docs"), ("Docs/é", "docs/e\u0301")])

    def test_no_ambiguous_pair(self):
        self.assertEqual(self.changes(["A", "a", "x"], ["a", "other"]), [])
        self.assertEqual(self.changes(["A"], ["A", "a"]), [])

    def test_devices(self):
        self.assertEqual(len(inspect(["aux/x","AUX.txt","COM¹.log","lpt9","nul.abc"])), 5)

    def test_clean(self):
        self.assertFalse(inspect(["auxiliary","com10","常规/说明.md","dev/null"]))

    def test_alias(self):
        self.assertEqual(len(inspect(["Foo/a","foo/b","foo/c","é","e\u0301"])), 2)

    def test_invalid(self):
        self.assertEqual({x["rule"] for x in inspect(["a:b","ok.","x\n","F","f/a?"])},
                         {"illegal","trailing","alias"})

    def test_length(self):
        self.assertEqual(len(inspect(["😀"*128], "C:/tmp")), 2)
        self.assertEqual(inspect(["a"*255], "C:/t"), [
            dict(rule="legacy-length", path="a"*255, other=None)])
        self.assertFalse(inspect(["a"*254], "C:/t/"))

    def test_directory_limit(self):
        folder = "d" * 243
        self.assertFalse(inspect([folder[:-1]+"/x"], "C:/t"))
        self.assertFalse(inspect([folder], "C:/t"))
        self.assertFalse(inspect([folder+"/x"]))
        self.assertEqual(inspect([folder+"/x", folder+"/y"], "C:/t/"), [
            dict(rule="legacy-directory-length", path=folder, other=None)])

    def test_directory_utf16(self):
        folder = "😀" * 121
        self.assertFalse(inspect([folder+"/x"], "C:/t"))
        self.assertEqual(inspect([folder+"/x"], "C:\\tt\\")[0]["path"], folder)

    def test_gitlink_directory_limit(self):
        folder = "d" * 243
        self.assertEqual(inspect([folder], "C:/t", {folder}), [
            dict(rule="legacy-directory-length", path=folder, other=None)])

    def test_parent_once(self):
        self.assertEqual(inspect(["bad:/a", "bad:/b"]), [
            dict(rule="illegal", path="bad:", other=None)])

    def test_bare(self):
        with tempfile.TemporaryDirectory() as repo:
            def git(*args, data=b""):
                return subprocess.check_output(["git","-C",repo,*args],input=data).strip()
            git("init","--bare","-q")
            blob = git("hash-object","-w","--stdin")
            def tree(*names):
                return git("mktree","-z",data=b"".join(b"100644 blob "+blob+b"\t"+n+b"\0" for n in names)).decode()
            def run(*args):
                return subprocess.run([sys.executable,str(Path(__file__).with_name("treeport.py")),
                                       "-C",repo,"--json",*args],capture_output=True)
            start, end = tree(b"File"), tree(b"file")
            self.assertEqual(run(end, "--spelling-changes").returncode, 2)
            self.assertEqual(run(end, "--base", start).returncode, 0)
            diff = run(end, "--base", start, "--spelling-changes")
            self.assertEqual(diff.returncode, 1)
            self.assertEqual(json.loads(diff.stdout),
                             [dict(rule="spelling-change", path="file", other="File")])
            old = tree(b"aux")
            limit = "汉" * 85
            bad = limit + "x"
            args = ("--max-component-bytes", "255")
            good = tree(limit.encode())
            over = tree(bad.encode(), limit.encode())
            self.assertEqual(run(good, *args).returncode, 0)
            self.assertEqual(run(over, *args, "--base", over).returncode, 0)
            result = run(over, *args, "--base", good)
            self.assertEqual(result.returncode, 1)
            self.assertEqual(json.loads(result.stdout), [
                dict(rule="component-bytes", path=bad, other=None, bytes=256)])
            self.assertEqual(run(good, "--max-component-bytes", "0").returncode, 2)
            raw = b"abcd\xff"
            result = run(tree(raw), "--report-non-utf8", "--max-component-bytes", "4")
            self.assertEqual(result.returncode, 1)
            self.assertEqual(json.loads(result.stdout)[1],
                             dict(rule="component-bytes", path=r"abcd\xff", other=None,
                                  path_hex=raw.hex(), bytes=5))
            folder = "d" * 243
            module = git("mktree", "-z", data=b"160000 commit " + b"1"*len(blob)
                         + b"\t" + folder.encode() + b"\0").decode()
            result = run(module, "--root", "C:/t", "--base", tree(folder.encode()))
            self.assertEqual(result.returncode, 1, result.stderr)
            self.assertEqual(json.loads(result.stdout), [
                dict(rule="legacy-directory-length", path=folder, other=None)])
            new = tree(b"aux",b"bad:name")
            result = run(new,"--base",old)
            self.assertEqual(result.returncode,1,result.stderr)
            self.assertEqual(json.loads(result.stdout),[dict(rule="illegal",path="bad:name",other=None)])
            self.assertEqual(run(new,"--base",new).returncode,0)
            self.assertEqual(run("--","--help").returncode,2)
            self.assertEqual(run("missing").returncode,2)
            self.assertEqual(run("--index").returncode, 2)
            self.assertEqual(run(new, "--base", "").returncode, 2)
            invalid = run(tree(b"bad\xff"))
            self.assertEqual(invalid.returncode, 2)
            self.assertEqual(invalid.stdout, b"")

    def test_mixed_bytes(self):
        with tempfile.TemporaryDirectory() as repo:
            def git(*args, data=b""):
                return subprocess.check_output(["git", "-C", repo, *args], input=data).strip()
            git("init", "--bare", "-q")
            blob = git("hash-object", "-w", "--stdin")

            def tree(*paths):
                entries = [b"100644 blob " + blob + b"\t" + path + b"\0" for path in paths]
                return git("mktree", "-z", data=b"".join(entries)).decode()

            old = tree(b"a\xff")
            new = tree(b"a\xff", b"a\xfe\n", b"aux", b"a\\xff")
            cmd = [sys.executable, str(Path(__file__).with_name("treeport.py")),
                   "-C", repo, "--report-non-utf8", new]
            proc = subprocess.run(cmd + ["--json", "--base", old], capture_output=True)
            self.assertEqual(proc.returncode, 1, proc.stderr)
            rows = json.loads(proc.stdout)
            self.assertEqual([row["rule"] for row in rows], ["device", "illegal", "non-utf8"])
            self.assertEqual(bytes.fromhex(rows[-1]["path_hex"]), b"a\xfe\n")
            text = subprocess.run(cmd, capture_output=True)
            self.assertIn(b"hex=61ff", text.stdout)
            self.assertIn(b"hex=61fe0a", text.stdout)
            self.assertEqual(len(text.stdout.splitlines()), 5)
            self.assertEqual(subprocess.run(cmd + ["--base", new], capture_output=True).returncode, 0)


class IndexChecks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name)
        (self.repo / "sub").mkdir()
        self.git("init", "-q")
        self.git("config", "core.ignorecase", "false")
        self.blob = self.git("hash-object", "-w", "--stdin")

    def git(self, *args, data=b""):
        return subprocess.check_output(["git", "-C", self.repo, *args], input=data).strip()

    def stage(self, name, stage=b"0"):
        self.git("update-index", "-z", "--index-info",
                 data=b"100644 " + self.blob + b" " + stage + b"\t" + name + b"\0")

    def cli(self, code, *args):
        cmd = [sys.executable, str(Path(__file__).with_name("treeport.py")),
               "-C", self.repo / "sub", "--index", "--json", *args]
        result = subprocess.run(cmd, capture_output=True)
        self.assertEqual(result.returncode, code, result.stderr)
        if code == 2:
            self.assertFalse(result.stdout)
        else:
            return json.loads(result.stdout)

    def test_length_explanation(self):
        self.cli(2, "--explain-length")
        self.stage(b"a"*254)
        opts = ("--root", "C:/😀\\", "--explain-length")
        row, = self.cli(1, *opts)
        self.assertEqual(row, dict(rule="legacy-length", path="a"*254, other=None,
                                   total_units=260, limit_units=259, shorten_by=1,
                                   max_prefix_units=5))
        self.assertEqual(self.cli(0, "--root", "C:/x", "--explain-length"), [])
        self.assertEqual(self.cli(0, *opts, "--base", self.git("write-tree").decode()), [])

    def test_impossible_directory_budget(self):
        self.stage(b"d"*248 + b"/x")
        row, = self.cli(1, "--root", "C:/", "--explain-length")
        self.assertEqual((row["total_units"], row["limit_units"], row["shorten_by"],
                          row["max_prefix_units"]), (251, 247, 4, -1))

    def test_unborn_and_whole_index(self):
        self.assertEqual(self.cli(0), [])
        self.stage(b"Docs/a")
        base = self.git("write-tree").decode()
        self.stage(b"docs/b")
        index = self.repo / ".git" / "index"
        before = index.read_bytes()
        self.assertEqual(self.cli(1, "--base", base),
                         [dict(rule="alias", path="docs", other="Docs")])
        self.assertEqual(index.read_bytes(), before)
        self.git("update-index", "--force-remove", "--", "docs/b")
        self.assertEqual(self.cli(0), [])

    def test_unmerged(self):
        self.stage(b"file", b"2")
        self.cli(2)

    def gitlink(self):
        self.git("update-index", "--add", "--cacheinfo",
                 "160000," + "1" * len(self.blob) + ",vendor/lib one")

    def modules(self, content):
        (self.repo / ".gitmodules").write_bytes(content)
        self.git("add", ".gitmodules")

    def test_gitlink_snapshot(self):
        self.gitlink()
        self.assertEqual(self.cli(0), [])
        missing = self.git("write-tree").decode()
        self.assertEqual(self.cli(1, "--check-gitlinks"),
                         [dict(rule="unmapped-gitlink", path="vendor/lib one", other=None)])
        self.assertEqual(self.cli(0, "--check-gitlinks", "--base", missing), [])
        self.modules(b'[submodule "custom.name"]\npath = "vendor/lib one"\nurl = ../private.git\n')
        (self.repo / ".gitmodules").write_bytes(b"broken")
        self.assertEqual(self.cli(0, "--check-gitlinks"), [])
        valid = self.git("write-tree").decode()
        self.git("update-index", "--force-remove", "--", ".gitmodules")
        self.assertEqual(self.cli(1, "--check-gitlinks", "--base", valid)[0]["rule"],
                         "unmapped-gitlink")

    def test_gitlink_invalid_config(self):
        self.modules(b'[submodule "bad"]\nurl = private-value\n')
        self.assertEqual(self.cli(1, "--check-gitlinks"),
                         [dict(rule="missing-module-path", path=".gitmodules", other=None)])
        self.modules(b'[submodule "bad"]\nurl = "unterminated\n')
        self.cli(2, "--check-gitlinks")

    def test_gitlink_duplicates(self):
        self.gitlink()
        self.modules(b'[submodule "x"]\npath = vendor/lib one\nurl =\n'
                     b'[submodule "y"]\npath = vendor/lib one\nurl = private-value\n'
                     b'[submodule "z"]\npath = old\nurl = ../old\n')
        rows = self.cli(1, "--check-gitlinks")
        self.assertEqual({r["rule"] for r in rows},
                         {"duplicate-module-path", "missing-module-url", "stale-module-path"})
        self.assertNotIn("private-value", str(rows))

    def test_gitlink_includes_and_repeated_keys(self):
        self.gitlink()
        external = self.repo / "external"
        external.write_bytes(b'[submodule "other"]\npath = unexpected\n')
        self.modules(b'[include]\npath = "' + external.as_posix().encode() + b'"\n'
                     b'[submodule "pkg"]\npath = vendor/lib one\npath = old\n'
                     b'url = ../first\nurl = ../second\n')
        rows = self.cli(1, "--check-gitlinks")
        self.assertEqual({r["rule"] for r in rows},
                         {"multiple-module-paths", "multiple-module-urls", "stale-module-path"})

    def test_gitlink_bytes(self):
        self.modules(b'[submodule "pkg"]\npath = bad\xff\nurl = ../pkg\n')
        self.cli(2, "--check-gitlinks")
        rows = self.cli(1, "--check-gitlinks", "--report-non-utf8")
        self.assertEqual(rows[0]["path_hex"], "626164ff")

    def link(self, name):
        blob = self.git("hash-object", "-w", "--stdin", data=b"real.md")
        self.git("update-index", "-z", "--index-info",
                 data=b"120000 " + blob + b"\t" + name + b"\0")

    def test_link_checkout(self):
        self.git("config", "core.symlinks", "false")
        self.stage(b"real.md")
        self.stage(b"guide.md")
        base = self.git("write-tree").decode()
        self.link(b"guide.md")
        self.git("checkout-index", "-a")
        guide = self.repo / "guide.md"
        self.assertFalse(guide.is_symlink())
        self.assertEqual(guide.read_bytes(), b"real.md")
        self.assertEqual(self.cli(0), [])
        self.assertEqual(self.cli(1, "--report-symlinks", "--base", base),
                         [dict(rule="symlink", path="guide.md", other=None)])
        same = self.git("write-tree").decode()
        self.assertEqual(self.cli(0, "--report-symlinks", "--base", same), [])

    def test_bare_links(self):
        bare = self.repo / "bare.git"
        self.git("init", "--bare", "-q", bare)
        blob = self.git("-C", bare, "hash-object", "-w", "--stdin", data=b"real.md")
        tree = self.git("-C", bare, "mktree", "-z",
                        data=b"120000 blob " + blob + b"\ta\tb\0").decode()
        cmd = [sys.executable, str(Path(__file__).with_name("treeport.py")),
               "-C", bare, tree, "--report-symlinks", "--json"]
        result = subprocess.run(cmd, capture_output=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(json.loads(result.stdout), [
            dict(rule=rule, path="a\tb", other=None)
            for rule in ("illegal", "symlink")])

    def test_link_encoding(self):
        self.link(b"bad\xff")
        self.cli(2, "--report-symlinks")
        rows = self.cli(1, "--report-symlinks", "--report-non-utf8")
        self.assertEqual([r["rule"] for r in rows], ["non-utf8", "symlink"])
        self.assertEqual([r["path_hex"] for r in rows], ["626164ff"] * 2)

    def test_target_and_length(self):
        self.cli(2, "HEAD")
        self.stage(b"long")
        self.assertEqual(self.cli(1, "--root", "x"*256)[0]["rule"], "legacy-length")


if __name__ == "__main__":
    unittest.main()

