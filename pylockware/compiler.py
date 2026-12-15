"""Compile transformed trees without writing intermediate Python sources."""

import ast
import importlib.util
import marshal
import py_compile
from pathlib import Path

from .modules import BuildContext, Module


def compile_module(source: Path, target: Path, relative: Path,
                   context: BuildContext, modules: tuple[Module, ...]) -> None:
    """Run the pipeline, preserving source encoding and relative traceback paths."""
    raw = source.read_bytes()
    filename = relative.as_posix()
    try:
        tree = ast.parse(raw, filename)
        for module in modules:
            tree = module.transform(tree, relative, context)
            if not isinstance(tree, ast.Module):
                raise TypeError(f"{module.name} must return ast.Module for {filename}")
            ast.fix_missing_locations(tree)
        code = compile(tree, filename, "exec", dont_inherit=True)
    except SyntaxError as error:
        # Keep the error contract used by the CLI and existing callers.
        raise py_compile.PyCompileError(type(error), error, filename) from error

    # PEP 552 unchecked-hash header: magic, flags, eight-byte source hash.
    # py_compile only accepts files, so serialize the compiled tree directly.
    header = importlib.util.MAGIC_NUMBER + (1).to_bytes(4, "little")
    target.write_bytes(header + importlib.util.source_hash(raw) + marshal.dumps(code))
