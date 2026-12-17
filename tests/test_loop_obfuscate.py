"""Runtime and pipeline coverage for bytecode loop obfuscation."""

import dis
import marshal
import runpy
import tempfile
import unittest
from pathlib import Path
from types import CodeType

from pylockware import CfgMut, DeadBranch, LoopObfuscate, Registry, Signature, build


SOURCE = '''
events = []
for value in range(3):
    events.append(("for", value))
index = 0
while index < 2:
    events.append(("while", index))
    index += 1

def nested(limit):
    total = 0
    for value in range(limit):
        total += value
    return total

def plain(value):
    return value + 1

result = [nested(value) for value in range(4)]
try:
    raise ValueError("handled")
except ValueError:
    handled = True
'''


class LoopObfuscateTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.source = self.root / "src"
        self.source.mkdir()
        (self.source / "main.py").write_text(SOURCE)

    def test_loops_execute_with_other_bytecode_modules(self):
        pipelines = (
            ("loop", LoopObfuscate()),
            ("dead_loop", DeadBranch(), LoopObfuscate()),
            ("cfg_loop", CfgMut(seed=7), LoopObfuscate()),
            ("all", DeadBranch(), CfgMut(seed=7), LoopObfuscate()),
        )
        expected_events = [
            ("for", 0), ("for", 1), ("for", 2),
            ("while", 0), ("while", 1),
        ]
        for name, *modules in pipelines:
            with self.subTest(pipeline=name):
                output = self.root / name
                build(self.source, output, registry=Registry(Signature(), *modules))
                namespace = runpy.run_path(str(output / "main.pyc"))
                self.assertEqual(namespace["events"], expected_events)
                self.assertEqual(namespace["result"], [0, 0, 1, 3])
                self.assertTrue(namespace["handled"])
                self.assertEqual(namespace["nested"](5), 10)
                self.assertEqual(namespace["plain"](4), 5)

    def test_only_code_objects_with_loops_are_unreadable(self):
        source = self.source / "main.py"
        source.write_text(
            "def with_loop(n):\n    while n:\n        n -= 1\n    return n\n"
            "def plain(value):\n    return value + 1\n"
        )
        output = self.root / "out"
        build(self.source, output, registry=Registry(LoopObfuscate()))
        path = output / "main.pyc"
        code = marshal.loads(path.read_bytes()[16:])
        list(dis.get_instructions(code))
        nested = {
            item.co_name: item for item in code.co_consts
            if isinstance(item, CodeType)
        }
        with self.assertRaises(IndexError):
            list(dis.get_instructions(nested["with_loop"]))
        list(dis.get_instructions(nested["plain"]))
        namespace = runpy.run_path(str(path))
        self.assertEqual(namespace["with_loop"](3), 0)
        self.assertEqual(namespace["plain"](4), 5)


if __name__ == "__main__":
    unittest.main()
