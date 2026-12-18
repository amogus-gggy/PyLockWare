"""Integration tests for call dispatch."""

import asyncio
import dis
import inspect
import marshal
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from types import CodeType

from pylockware import (
    CallDispatch, CfgMut, LoopObfuscate, Module, NameGenerator, Registry, Signature, build,
)


class CallDispatchTests(unittest.TestCase):
    def test_resolver_name_avoids_nested_bindings_and_other_extensions(self):
        relative = Path("main.py")
        initial = NameGenerator().allocate(compile("", "main.py", "exec"))
        other_file = Path("unrelated.py")
        self.assertEqual(
            NameGenerator().allocate(compile("", str(other_file), "exec"), other_file),
            initial,
        )
        allocated = []

        class ReserveName(Module):
            order = 30

            def transform(self, code, relative, context):
                allocated.append(context.names.allocate(code))
                return code

        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "src"
            source.mkdir()
            (source / relative).write_text(
                f"def with_local({initial}):\n"
                f"    return {initial}\n"
                "def target():\n"
                "    return 42\n"
                "answer = target()\n"
            )
            pipeline = Registry(ReserveName(), CallDispatch())
            resolvers = []
            for output in (root / "one", root / "two"):
                build(source, output, registry=pipeline)
                namespace = runpy.run_path(str(output / relative.with_suffix(".pyc")))
                resolver, = (
                    name for name, value in namespace.items()
                    if callable(value) and name not in {"with_local", "target"}
                )
                self.assertRegex(resolver, r"^_[0-9a-f]{16}$")
                self.assertEqual(namespace["answer"], 42)
                self.assertEqual(len({initial, allocated[-1], resolver}), 3)
                resolvers.append(resolver)
            self.assertEqual(allocated[0], allocated[1])
            self.assertEqual(resolvers[0], resolvers[1])

    def test_module_and_function_call_sites_resolve_targets(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "src"
            source.mkdir()
            (source / "main.py").write_text(
                "def add(left, right=2):\n"
                "    return left + right\n\n"
                "def calculate(value):\n"
                "    return add(value, 2)\n\n"
                "answer = calculate(40)\n"
            )
            pipelines = [(), (LoopObfuscate(),)]
            # CfgMut's assembler currently supports CPython 3.12.
            if sys.version_info[:2] == (3, 12):
                pipelines.append((CfgMut(), LoopObfuscate()))
            for transforms in pipelines:
                with self.subTest(transforms=transforms):
                    output = root / f"dist-{len(transforms)}"
                    build(
                        source, output,
                        registry=Registry(Signature(), CallDispatch(), *transforms),
                    )
                    path = output / "main.pyc"
                    code = marshal.loads(path.read_bytes()[16:])
                    functions = {
                        value.co_name: value for value in code.co_consts
                        if isinstance(value, CodeType)
                    }
                    resolver, = functions.keys() - {"add", "calculate"}
                    for caller, target in ((code, "calculate"), (functions["calculate"], "add")):
                        loads = [
                            op.argval for op in dis.get_instructions(caller)
                            if op.opname in {"LOAD_NAME", "LOAD_GLOBAL"}
                        ]
                        self.assertIn(resolver, loads)
                        self.assertNotIn(target, loads)
                    self.assertIn("add", functions[resolver].co_names)
                    if not transforms:
                        ops = list(dis.get_instructions(functions[resolver]))
                        branch = next(op for op in ops if op.opname == "POP_JUMP_IF_TRUE")
                        alternate = next(op for op in ops if op.opname == "JUMP_FORWARD")
                        back_edge = next(op for op in ops if op.opname == "JUMP_BACKWARD")
                        self.assertEqual(branch.argval, back_edge.argval)
                        self.assertLess(alternate.offset, branch.argval)
                        self.assertLess(branch.argval, alternate.argval)
                        self.assertLess(alternate.argval, back_edge.offset)
                    self.assertEqual(runpy.run_path(str(path))["answer"], 42)

    def test_dispatch_preserves_lookup_scope_and_argument_order(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "src"
            source.mkdir()
            (source / "main.py").write_text(
                "def target(value, *, suffix=''):\n"
                "    return 'original' + value + suffix\n"
                "original = target\n"
                "global later\n"
                "def later(value, *, suffix=''):\n"
                "    return 'new' + value + suffix\n"
                "class Scope:\n"
                "    target = later\n"
                "    value = target(*['!'], **{'suffix': '?'})\n"
                "def change():\n"
                "    global target\n"
                "    target = later\n"
                "    return '!'\n"
                "before = target(change())\n"
                "after = target('!')\n"
            )
            output = root / "dist"
            build(source, output, registry=Registry(CallDispatch()))
            code = marshal.loads((output / "main.pyc").read_bytes()[16:])
            globals_dict, locals_dict = {}, {}
            exec(code, globals_dict, locals_dict)
            self.assertEqual(locals_dict["Scope"].value, "new!?")

            namespace = runpy.run_path(str(output / "main.pyc"))
            self.assertEqual(namespace["before"], "original!")
            self.assertEqual(namespace["after"], "new!")
            self.assertFalse(hasattr(namespace["original"], "__wrapped__"))

    def test_sync_and_async_module_functions(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "src"
            source.mkdir()
            (source / "main.py").write_text(
                "type = None\n\n"
                "def tag(function):\n"
                "    function.tag = 'kept'\n"
                "    return function\n\n"
                "@tag\n"
                "def multiply(value, factor=2):\n"
                "    return value * factor\n\n"
                "async def async_multiply(value, factor=2):\n"
                "    return value * factor\n\n"
                "async def async_values(count):\n"
                "    yield count\n\n"
                "async def collect_values():\n"
                "    return [value async for value in async_values(3)]\n\n"
                "def decorator(function):\n"
                "    return 42\n\n"
                "@decorator\n"
                "def decorated(value):\n"
                "    return value\n\n"
                "def read_decorated():\n"
                "    return decorated\n\n"
                "def generated_values(count):\n"
                "    yield from range(count)\n\n"
                "sync_result = multiply(6, factor=7)\n"
                "async_result = async_multiply(3, factor=14)\n"
                "collected_values = collect_values()\n"
                "generated_result = list(generated_values(3))\n"
                "decorated_result = read_decorated()\n"
            )
            for hops in (1, 3, 8):
                with self.subTest(hops=hops):
                    output = root / f"dist-{hops}"
                    build(
                        source,
                        output,
                        registry=Registry(Signature(), CallDispatch(hops=hops)),
                    )

                    namespace = runpy.run_path(str(output / "main.pyc"))
                    self.assertEqual(namespace["sync_result"], 42)
                    self.assertEqual(namespace["multiply"].__defaults__, (2,))
                    self.assertEqual(namespace["multiply"].tag, "kept")
                    self.assertEqual(namespace["generated_result"], [0, 1, 2])
                    self.assertEqual(namespace["decorated_result"], 42)
                    self.assertTrue(
                        inspect.isgeneratorfunction(namespace["generated_values"])
                    )
                    self.assertTrue(
                        inspect.isasyncgenfunction(namespace["async_values"])
                    )
                    self.assertEqual(
                        asyncio.run(namespace["async_result"]), 42
                    )
                    self.assertEqual(
                        asyncio.run(namespace["collected_values"]), [3]
                    )


if __name__ == "__main__":
    unittest.main()
