"""Compile once and pass the resulting CPython code through each extension."""

import importlib.util
import marshal
import py_compile
from pathlib import Path
from types import CodeType

from .modules import BuildContext, Module
from .loop_obfuscate import invalidate_markers


def compile_module(source: Path, target: Path, relative: Path,
                   context: BuildContext, modules: tuple[Module, ...]) -> None:
    """Run the pipeline, preserving source encoding and relative traceback paths."""
    raw = source.read_bytes()
    filename = relative.as_posix()
    try:
        for module in modules:
            raw = module.transform_source(raw, relative, context)
            if not isinstance(raw, bytes):
                raise TypeError(f"{module.name}.transform_source must return bytes")
        code = compile(raw, filename, "exec", dont_inherit=True)
        for module in modules:
            code = module.transform(code, relative, context)
            if not isinstance(code, CodeType):
                raise TypeError(f"{module.name} must return CodeType for {filename}")
    except SyntaxError as error:
        # Keep the error contract used by the CLI and existing callers.
        raise py_compile.PyCompileError(type(error), error, filename) from error

    markers: list[tuple[str, object]] = []
    sentinels = context.state.get("DeadBranch.sentinels", {})
    sentinel = sentinels.get(relative) if isinstance(sentinels, dict) else None
    if sentinel is not None:
        markers.append(("LOAD_NAME", sentinel))
    loop_markers = context.state.get("LoopObfuscate.markers", {})
    markers_for_file = (
        loop_markers.get(relative, ()) if isinstance(loop_markers, dict) else ()
    )
    markers.extend(markers_for_file)
    if markers:
        code = invalidate_markers(code, tuple(markers))

    # PEP 552 unchecked-hash header: magic, flags, eight-byte source hash.
    # py_compile only accepts files, so serialize the transformed code directly.
    header = importlib.util.MAGIC_NUMBER + (1).to_bytes(4, "little")
    target.write_bytes(header + importlib.util.source_hash(raw) + marshal.dumps(code))
