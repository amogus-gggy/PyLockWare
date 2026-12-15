import py_compile
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from pylockware import build


class ProjectTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root / "dist"

    def test_package(self):
        pkg = self.root / "pkg"
        pkg.mkdir()
        (pkg / "__init__.py").touch()
        (pkg / "value.txt").write_text("42")
        (pkg / "data.py").write_text(
            'from pathlib import Path\nvalue = Path(__file__).with_name("value.txt").read_text()'
        )
        (pkg / "__main__.py").write_text("from .data import value\nprint(value)")
        self.assertEqual(build(self.root, self.output), 3)
        self.assertFalse(list(self.output.rglob("*.py")))
        result = subprocess.check_output(
            [sys.executable, "-m", "pkg"], cwd=self.output, text=True
        )
        self.assertEqual(result.strip(), "42")

    def test_invalid_source(self):
        (self.root / "bad.py").write_text("def !")
        with self.assertRaises(py_compile.PyCompileError):
            build(self.root, self.output)
        self.assertFalse(self.output.exists())

    def test_existing_output(self):
        self.output.mkdir()
        with self.assertRaises(FileExistsError):
            build(self.root, self.output)
