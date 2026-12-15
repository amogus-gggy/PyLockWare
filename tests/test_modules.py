"""Integration tests for the public extension API."""

import dis
import marshal
import runpy
import tempfile
import unittest
from pathlib import Path

from bytecode import Bytecode

from pylockware import DeadBranch, Module, Registry, Signature, build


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

            def transform(self, code, relative, context):
                context.state["files"].append((self.name, relative.name))
                return code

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

    def test_dead_branch(self):
        (self.src / "main.py").write_text(
            '"""docs"""\nfrom __future__ import annotations\n'
            'try:\n    result = 1 / 0\nexcept ZeroDivisionError:\n    result = 42\n'
        )
        build(self.src, self.out, registry=Registry(Signature(), DeadBranch()))
        path = self.out / "main.pyc"
        code = marshal.loads(path.read_bytes()[16:])
        with self.assertRaises(IndexError):
            list(dis.get_instructions(code))
        main = runpy.run_path(str(path))
        self.assertEqual(main["result"], 42)
        self.assertEqual(main["__doc__"], "docs")
        self.assertEqual(main[Signature.variable], Signature.value)

    def test_dead_branch_allows_later_assembler(self):
        class Reassemble(Module):
            order = 30

            def transform(self, code, relative, context):
                return Bytecode.from_code(code).to_code()

        (self.src / "main.py").write_text("answer = 42")
        build(self.src, self.out, registry=Registry(DeadBranch(), Reassemble()))
        code = marshal.loads((self.out / "main.pyc").read_bytes()[16:])
        with self.assertRaises(IndexError):
            list(dis.get_instructions(code))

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

    def test_bytecode_chain(self):
        """A second transform sees the marker and its result reaches disk."""
        class Rename(Module):
            def transform(self, code, relative, context):
                context.state["names"] = code.co_names
                return code.replace(co_filename="assembled.py")

            def finish(self, context):
                if Signature.variable not in context.state["names"]:
                    raise ValueError("Missing signature")

        (self.src / "main.py").write_text(
            "try:\n    result = 1 / 0\nexcept ZeroDivisionError:\n"
            "    result = [n for n in range(3)]\n"
        )
        build(self.src, self.out, registry=Registry(Rename(), Signature()))
        path = self.out / "main.pyc"
        code = marshal.loads(path.read_bytes()[16:])
        self.assertEqual(code.co_filename, "assembled.py")
        ops = list(dis.get_instructions(code))
        self.assertEqual([(i.opname, i.argval) for i in ops[1:3]], [
            ("LOAD_CONST", Signature.value), ("STORE_NAME", Signature.variable)
        ])
        self.assertEqual(runpy.run_path(str(path))["result"], [0, 1, 2])

    def test_invalid_module_result(self):
        """Reject a broken extension before publishing the build."""
        class Broken(Module):
            def transform(self, code, relative, context):
                return code.co_code

        (self.src / "main.py").touch()
        with self.assertRaisesRegex(TypeError, "Broken must return CodeType"):
            build(self.src, self.out, registry=Registry(Broken()))
        self.assertFalse(self.out.exists())
