import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from treeport import inspect


class Checks(unittest.TestCase):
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
            old = tree(b"aux")
            new = tree(b"aux",b"bad:name")
            result = run(new,"--base",old)
            self.assertEqual(result.returncode,1,result.stderr)
            self.assertEqual(json.loads(result.stdout),[dict(rule="illegal",path="bad:name",other=None)])
            self.assertEqual(run(new,"--base",new).returncode,0)
            self.assertEqual(run("--","--help").returncode,2)
            self.assertEqual(run("missing").returncode,2)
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


if __name__ == "__main__":
    unittest.main()

