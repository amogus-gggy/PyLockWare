"""Integration tests for call dispatch."""

import asyncio
import inspect
import runpy
import tempfile
import unittest
from pathlib import Path

from pylockware import CallDispatch, Registry, Signature, build


class CallDispatchTests(unittest.TestCase):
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
