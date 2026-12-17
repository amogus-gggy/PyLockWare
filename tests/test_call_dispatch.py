"""Integration tests for call dispatch."""

import asyncio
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
                "def multiply(value, factor=2):\n"
                "    return value * factor\n\n"
                "async def async_multiply(value, factor=2):\n"
                "    return value * factor\n\n"
                "sync_result = multiply(6, factor=7)\n"
                "async_result = async_multiply(3, factor=14)\n"
            )
            output = root / "dist"
            build(source, output, registry=Registry(Signature(), CallDispatch()))

            namespace = runpy.run_path(str(output / "main.pyc"))
            self.assertEqual(namespace["sync_result"], 42)
            self.assertEqual(
                asyncio.run(namespace["async_result"]), 42
            )


if __name__ == "__main__":
    unittest.main()
