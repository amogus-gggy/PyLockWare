"""Semantic tests for the source-level state machine transform."""

import dis
import marshal
import runpy
import tempfile
import unittest
from pathlib import Path
from types import CodeType

from pylockware import (
    CallDispatch, CfgMut, DeadBranch, LoopObfuscate, Registry, Signature,
    StateMachine, build,
)
from pylockware.modules import BuildContext


SOURCE = '''"state machine sample"
from __future__ import annotations

def adjust(x: int) -> int:
    if x < 0:
        value = -x
    elif x < 5:
        value = x + 3
    else:
        value = x * 2
    if value % 2:
        value += 11
    else:
        value -= 4
    return value

def summarize(values):
    total = 0
    for value in values:
        if value == 4:
            total += adjust(value)
        else:
            total -= adjust(value)
    return total

result = [adjust(x) for x in range(-12, 16)], summarize(range(8))
'''


def _function(code: CodeType, name: str) -> CodeType:
    return next(value for value in code.co_consts
                if isinstance(value, CodeType) and value.co_name == name)


class StateMachineTests(unittest.TestCase):
    def test_branches_and_nested_returns_keep_results(self):
        original = {}
        exec(compile(SOURCE, "main.py", "exec"), original)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source_dir = root / "src"
            source_dir.mkdir()
            (source_dir / "main.py").write_text(SOURCE)
            output = root / "out"
            build(source_dir, output, registry=Registry(StateMachine(seed=9)))
            actual = runpy.run_path(str(output / "main.pyc"))
            code = marshal.loads((output / "main.pyc").read_bytes()[16:])

        self.assertEqual(actual["result"], original["result"])
        self.assertEqual(actual["adjust"].__annotations__, original["adjust"].__annotations__)
        self.assertEqual(actual["__doc__"], "state machine sample")
        adjust = _function(code, "adjust")
        self.assertIn("_sm_", " ".join(adjust.co_varnames))
        self.assertIn("JUMP_BACKWARD", {i.opname for i in dis.get_instructions(adjust)})

    def test_break_continue_and_namespace_introspection_are_skipped(self):
        source = '''def loop(values):
    total = 0
    for value in values:
        if value == 2:
            continue
        if value == 5:
            break
        total += value
    return total

def inspect_locals(value):
    if value:
        return sorted(locals())
    return sorted(locals())

result = loop([1, 2, 3, 5, 8]), inspect_locals(1), inspect_locals(0)
'''
        original = {}
        exec(compile(source, "main.py", "exec"), original)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source_dir = root / "src"
            source_dir.mkdir()
            (source_dir / "main.py").write_text(source)
            output = root / "out"
            build(source_dir, output, registry=Registry(StateMachine(seed=3)))
            actual = runpy.run_path(str(output / "main.pyc"))
            code = marshal.loads((output / "main.pyc").read_bytes()[16:])

        self.assertEqual(actual["result"], original["result"])
        self.assertNotIn("_sm_", " ".join(_function(code, "loop").co_varnames))
        self.assertNotIn("_sm_", " ".join(_function(code, "inspect_locals").co_varnames))

    def test_condition_truth_value_is_evaluated_once(self):
        source = """class Flag:
    def __init__(self):
        self.calls = 0
    def __bool__(self):
        self.calls += 1
        return True

def choose(flag):
    if flag:
        return 7
    return 9

flag = Flag()
result = choose(flag), flag.calls
"""
        original = {}
        exec(compile(source, "main.py", "exec"), original)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source_dir = root / "src"
            source_dir.mkdir()
            (source_dir / "main.py").write_text(source)
            output = root / "out"
            build(source_dir, output, registry=Registry(StateMachine(seed=13)))
            actual = runpy.run_path(str(output / "main.pyc"))
        self.assertEqual(actual["result"], original["result"])

    def test_seed_controls_deterministic_source_output(self):
        context = BuildContext(Path("src"), Path("out"))
        path = Path("main.py")
        first = StateMachine(seed=4).transform_source(SOURCE.encode(), path, context)
        repeated = StateMachine(seed=4).transform_source(SOURCE.encode(), path, context)
        different = StateMachine(seed=5).transform_source(SOURCE.encode(), path, context)
        self.assertEqual(first, repeated)
        self.assertNotEqual(first, different)

    def test_trace_instrumented_modules_are_left_alone(self):
        source = b"""import sys
def trace(frame, event, arg):
    if event == 'line':
        return trace
def f(value):
    if value:
        return 1
    return 0
previous = sys.gettrace()
try:
    sys.settrace(trace)
    result = f(0)
finally:
    sys.settrace(previous)
"""
        transformed = StateMachine().transform_source(
            source, Path("main.py"), BuildContext(Path("src"), Path("out")),
        )
        self.assertEqual(transformed, source)

    def test_composes_with_all_bytecode_modules(self):
        source = """def adjust(value):
    if value < 0:
        return -value
    elif value < 5:
        return value + 3
    return value * 2

def total(values):
    result = 0
    for value in values:
        if value % 2:
            result += adjust(value)
        else:
            result -= adjust(value)
    return result

result = total(range(-3, 8))
"""
        original = {}
        exec(compile(source, "main.py", "exec"), original)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source_dir = root / "src"
            source_dir.mkdir()
            (source_dir / "main.py").write_text(source)
            output = root / "out"
            registry = Registry(
                Signature(), DeadBranch(), StateMachine(seed=7),
                CallDispatch(hops=8), CfgMut(seed=7), LoopObfuscate(),
            )
            build(source_dir, output, registry=registry)
            actual = runpy.run_path(str(output / "main.pyc"))
        self.assertEqual(actual["result"], original["result"])

    def test_rejects_invalid_settings(self):
        for kwargs in ({"probability": -0.1}, {"probability": 1.1},
                       {"junk_states": 33}, {"seed": "random"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                StateMachine(**kwargs)


if __name__ == "__main__":
    unittest.main()
