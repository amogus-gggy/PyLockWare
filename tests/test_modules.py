"""Integration tests for the public extension API."""

import runpy
import tempfile
import unittest
from pathlib import Path

from pylockware import Module, Registry, Signature, build


class ModuleTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.src = self.root / "src"
        self.src.mkdir()
        self.out = self.root / "out"

    def test_signature(self):
        source = self.src / "main.py"
        source.write_text('"""docs"""\nfrom __future__ import annotations\n'
                          'seen = __pylockware__\n')
        (self.src / "empty.py").touch()
        (self.src / "custom.py").write_text('__pylockware__ = "original"')
        build(self.src, self.out)
        main = runpy.run_path(str(self.out / "main.pyc"))
        self.assertEqual(main["__doc__"], "docs")
        self.assertEqual(main["seen"], "obfuscated by pylockware v3")
        for name, value in [("empty", Signature.value), ("custom", "original")]:
            result = runpy.run_path(str(self.out / f"{name}.pyc"))
            self.assertEqual(result["__pylockware__"], value)

    def test_pipeline(self):
        events = []

        class Recorder(Module):
            def __init__(self, key, order):
                self.key, self.order = key, order

            @property
            def name(self):
                return self.key

            def start(self, context):
                events.append((self.name, "start"))
                context.state.setdefault("files", [])

            def transform(self, tree, relative, context):
                context.state["files"].append((self.name, relative.name))
                return tree

            def finish(self, context):
                events.append((self.name, tuple(context.state["files"])))

        registry = Registry(Recorder("last", 20), Recorder("first", 10))
        registry.register(Recorder("second", 10))
        with self.assertRaises(ValueError):
            registry.register(Recorder("first", 1))
        for filename in ("b.py", "a.py"):
            (self.src / filename).touch()
        names = ["first", "second", "last"]
        visits = tuple((n, f) for f in ("a.py", "b.py") for n in names)
        for directory in ("one", "two"):
            events.clear()
            build(self.src, self.root / directory, registry=registry)
            self.assertEqual(events, [(n, "start") for n in names] +
                             [(n, visits) for n in names])

    def test_opt_out(self):
        (self.src / "empty.py").touch()
        build(self.src, self.out, registry=Registry())
        self.assertNotIn("__pylockware__", runpy.run_path(str(self.out / "empty.pyc")))

    def test_failed_finish(self):
        class Reject(Signature):
            def finish(self, context):
                raise ValueError("Rejected")

        (self.src / "main.py").touch()
        with self.assertRaisesRegex(ValueError, "Rejected"):
            build(self.src, self.out, registry=Registry(Reject()))
        self.assertFalse(self.out.exists())
