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
                "def multiply(value, factor=2):\n"
                "    return value * factor\n\n"
                "async def async_multiply(value, factor=2):\n"
                "    return value * factor\n\n"
                "async def async_values(count):\n"
                "    yield count\n\n"
                "async def collect_values():\n"
                "    return [value async for value in async_values(3)]\n\n"
                "def generated_values(count):\n"
                "    yield from range(count)\n\n"
                "sync_result = multiply(6, factor=7)\n"
                "async_result = async_multiply(3, factor=14)\n"
                "collected_values = collect_values()\n"
                "generated_result = list(generated_values(3))\n"
            )
            output = root / "dist"
            build(source, output, registry=Registry(Signature(), CallDispatch()))

            namespace = runpy.run_path(str(output / "main.pyc"))
            self.assertEqual(namespace["sync_result"], 42)
            self.assertEqual(namespace["generated_result"], [0, 1, 2])
            self.assertTrue(inspect.isgeneratorfunction(namespace["generated_values"]))
            self.assertTrue(inspect.isasyncgenfunction(namespace["async_values"]))
            self.assertEqual(
                asyncio.run(namespace["async_result"]), 42
            )
            self.assertEqual(asyncio.run(namespace["collected_values"]), [3])


if __name__ == "__main__":
    unittest.main()
