"""Runtime coverage for the control-flow mutation extension."""

import runpy
import tempfile
import unittest
from pathlib import Path

from pylockware import CfgMut, Registry, Signature, build


SOURCE = '''"""module docs"""
from __future__ import annotations

def work(x):
    try:
        if x > 2:
            return [i * 2 for i in range(x)]
        return 10 // x
    except ZeroDivisionError:
        return 99

async def fetch(x):
    return x + 1

result = [work(i) for i in range(5)]
'''


class CfgMutTests(unittest.TestCase):
    def test_build_executes_nested_code_and_exception_handlers(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "src"
            source.mkdir()
            (source / "main.py").write_text(SOURCE)
            output = root / "out"

            build(source, output, registry=Registry(Signature(), CfgMut(
                seed=17, pad=0.6, bogus=0.6, tramp=0.7
            )))

            namespace = runpy.run_path(str(output / "main.pyc"))
            self.assertEqual(namespace["result"], [99, 10, 5, [0, 2, 4], [0, 2, 4, 6]])
            self.assertEqual(namespace["work"](0), 99)
            self.assertEqual(namespace["__doc__"], "module docs")
            self.assertEqual(namespace["__pylockware__"], Signature.value)

    def test_seed_and_relative_path_make_output_repeatable(self):
        code = compile(SOURCE, "main.py", "exec")
        from pylockware.modules import BuildContext

        context = BuildContext(Path("src"), Path("out"))
        first = CfgMut(seed=3).transform(code, Path("main.py"), context)
        second = CfgMut(seed=3).transform(code, Path("main.py"), context)
        self.assertEqual(first.co_code, second.co_code)
        self.assertEqual(first.co_exceptiontable, second.co_exceptiontable)

    def test_branch_trampolines_run_state_compensation(self):
        source = """def work(x):
    if (x + 1) == 1:
        x = x + 3
    else:
        x = x * 0
    x = x + 1
    if (x + 3) == 4:
        x = x + 3
    else:
        x = x * 3
    return x
result = [work(x) for x in range(-2, 3)]
"""
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            input_dir = root / "src"
            input_dir.mkdir()
            (input_dir / "main.py").write_text(source)

            build(input_dir, root / "out", registry=Registry(CfgMut(
                seed=0, pad=1, bogus=1, tramp=1
            )))
            namespace = runpy.run_path(str(root / "out" / "main.pyc"))

        self.assertEqual(namespace["result"], [4, 4, 12, 4, 4])

    def test_rejects_invalid_probabilities(self):
        for kwargs in ({"pad": -0.1}, {"bogus": 1.1}, {"tramp": "often"}):
            with self.subTest(kwargs=kwargs), self.assertRaises(ValueError):
                CfgMut(**kwargs)


if __name__ == "__main__":
    unittest.main()
