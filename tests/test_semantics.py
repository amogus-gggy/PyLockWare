"""Compare the published bytecode with unmodified CPython semantics."""

import runpy
import tempfile
import unittest
from pathlib import Path

from pylockware import CfgMut, LoopObfuscate, Registry, build


class SemanticsTests(unittest.TestCase):
    def compare(self, source):
        reference = {}
        exec(compile(source, "main.py", "exec"), reference)
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            src = root / "src"
            src.mkdir()
            (src / "main.py").write_text(source)
            for name, modules in (
                ("loop", [LoopObfuscate()]),
                ("cfg", [CfgMut()]),
                ("both", [CfgMut(), LoopObfuscate()]),
                ("dense", [CfgMut(pad=1, bogus=1, tramp=1)]),
            ):
                with self.subTest(pipeline=name):
                    build(src, root / name, registry=Registry(*modules))
                    actual = runpy.run_path(str(root / name / "main.pyc"))
                    self.assertEqual(actual["result"], reference["result"])

    def test_delegation(self):
        self.compare("""
def sub():
    try:
        yield 1
    except ValueError:
        yield 2
def g():
    yield from sub()
async def wait(x):
    return await x
x = g()
result = next(x), x.gi_yieldfrom is not None, x.throw(ValueError)
result += (g.__code__.co_names, wait.__code__.co_names)
""")

    def test_extended_loop(self):
        self.compare("result = 0\nfor x in [0, 1]:\n" + "    result += 1\n" * 100)

    def test_extended_exception_boundary(self):
        assignments = "".join(f"a{i} = {i}\n" for i in range(260))
        self.compare(assignments + """
try:
    a260 = 260
    result = a260 // 0
except ZeroDivisionError:
    result = a260
""")

    def test_local_slots(self):
        self.compare("""
def f():
    if False:
        unused = 1
    for i in [1]:
        pass
    exec('unused=42')
    return 'unused' in locals()
result = f(), f.__code__.co_varnames
""")

    def test_large_tables(self):
        body = "".join(f"    a{i} = {i}\n" for i in range(260))
        body += "".join(f"    if a0: print(g{i})\n" for i in range(260))
        self.compare("def f():\n" + body + """
    for x in [1]:
        pass
    return x
result = f()
""")

    def test_loop_transform_preserves_slots_at_name_boundary(self):
        for count in (254, 255, 256, 512):
            with self.subTest(names=count), tempfile.TemporaryDirectory() as temp:
                root = Path(temp)
                src = root / "src"
                src.mkdir()
                names = "".join(f"            g{i}\n" for i in range(count))
                source = """def outer(value):
    def f(arg, /, *args, flag=False, **kwargs):
        if False:
            unused = 1
        if flag:
""" + names + """
        for i in args:
            arg += i
        return lambda: (arg, value, kwargs)
    return f
f = outer(7)
"""
                reference = {}
                exec(compile(source, "main.py", "exec"), reference)
                before = reference["f"].__code__
                self.assertEqual(len(before.co_names), count)
                (src / "main.py").write_text(source)
                build(src, root / "out", registry=Registry(LoopObfuscate()))
                f = runpy.run_path(str(root / "out/main.pyc"))["f"]
                after = f.__code__
                self.assertNotEqual(before.co_code, after.co_code)
                self.assertEqual(before.co_varnames, after.co_varnames)
                self.assertEqual(before.co_freevars, after.co_freevars)
                self.assertEqual(before.co_cellvars, after.co_cellvars)
                self.assertEqual(f(1, 2, 3, x=4)(), (6, 7, {"x": 4}))

    def test_lines(self):
        self.compare("""
import sys
events = []
def trace(frame, event, arg):
    if event == 'line' and frame.f_code is f.__code__:
        events.append(frame.f_lineno)
    return trace
def f():
    for i in [1, 2]:
        events.append(sys._getframe().f_lineno)
    return 1 // 0
previous = sys.gettrace()
try:
    sys.settrace(trace)
    f()
except ZeroDivisionError as exc:
    result = events, exc.__traceback__.tb_next.tb_lineno
finally:
    sys.settrace(previous)
""")
