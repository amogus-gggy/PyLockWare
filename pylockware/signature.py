"""Example module that adds a string to each compiled module's globals."""

import ast
import dis
from pathlib import Path

from .modules import BuildContext, Module


class Signature(Module):
    """Add a private marker without changing exports from wildcard imports."""

    order = 10
    variable = "__pylockware__"
    value = "obfuscated by pylockware v3"

    def transform(self, tree: ast.Module, relative: Path, context: BuildContext) -> ast.Module:
        """Keep the original docstring, future imports and line numbers intact."""
        # Never shadow an existing binding, including imports and definitions.
        # A read alone (e.g. print(__pylockware__)) should see the marker.
        code = compile(tree, relative.as_posix(), "exec", dont_inherit=True)
        if self.variable in code.co_names and any(
            op.opname in {"STORE_NAME", "STORE_GLOBAL"} and op.argval == self.variable
            for op in dis.get_instructions(code)
        ):
            return tree

        index = int(ast.get_docstring(tree) is not None)
        while index < len(tree.body):
            statement = tree.body[index]
            if not isinstance(statement, ast.ImportFrom) or statement.module != "__future__":
                break
            index += 1

        marker = ast.Assign(
            targets=[ast.Name(id=self.variable, ctx=ast.Store())],
            value=ast.Constant(value=self.value),
        )
        if index:
            ast.copy_location(marker, tree.body[index - 1])
        tree.body.insert(index, ast.fix_missing_locations(marker))
        return tree
