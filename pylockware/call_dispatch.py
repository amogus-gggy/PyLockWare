"""PyLockWare v3 module: layered dispatch for calls between module functions.

Every module-level ``def`` that is referenced by name inside the file is
rebound right after its definition to a closure that reaches the real
function through a shuffled ring of trampolines and three nested lookup
layers, instead of through a direct global. Call sites stay untouched.

All instruction sequences that are inserted are produced by the compiler
itself (a tiny snippet is compiled and spliced in), so no opcode/stack
convention is hard-coded.
"""

from __future__ import annotations

import dis
import random
from pathlib import Path
from types import CodeType

from bytecode import Bytecode, Instr

from .modules import BuildContext, Module

__all__ = ["CallDispatch"]

_HUB_TEMPLATE = '''
def __NAME__():
    from functools import wraps as _wraps

    _M = 0xFFFFFFFF
    _S = __SEED__
    _FN = __NAME__.__class__

    _L0 = {}
    _L1 = {}
    _L2 = {}

    def _mix(x):
        x = (x ^ 0x9E3779B9) & _M
        x = (x * 0x85EBCA6B) & _M
        x ^= x >> 15
        x = (x * 0xC2B2AE35) & _M
        x ^= x >> 13
        return x

    def _fin(d, t, a, k):
        return _L2[_L1[_L0[t]]](*a, **k)

    def _hop0(d, t, a, k):
        if d <= 0:
            return _fin(d, t, a, k)
        return _ring[(t >> 4) & 3](d - 1, t, a, k)

    def _hop1(d, t, a, k):
        if d <= 0:
            return _fin(d, t, a, k)
        return _ring[(t >> 8) & 3](d - 1, t, a, k)

    def _hop2(d, t, a, k):
        if d <= 0:
            return _fin(d, t, a, k)
        return _ring[(t >> 12) & 3](d - 1, t, a, k)

    _ring = [_fin, _hop0, _hop1, _hop2]

    def _call(t, a, k):
        return _ring[(t >> 3) & 3](__HOPS__, t, a, k)

    def hub(token, fn):
        k1 = _mix(token ^ _S)
        k2 = _mix(k1 + 0x51)
        _L0[token] = k1
        _L1[k1] = k2
        _L2[k2] = fn
        if fn.__class__ is not _FN:
            return fn
        flags = fn.__code__.co_flags
        if flags & 0x200:
            return fn
        if flags & 0x80:
            @_wraps(fn)
            async def wrapper(*args, **kwargs):
                return await _call(token, args, kwargs)
        elif flags & 0x20:
            @_wraps(fn)
            def wrapper(*args, **kwargs):
                yield from _call(token, args, kwargs)
        else:
            @_wraps(fn)
            def wrapper(*args, **kwargs):
                return _call(token, args, kwargs)
        return wrapper

    return hub


__HUB__ = __NAME__()
del __NAME__
'''


def _hub_source(builder: str, hub: str, seed: int, hops: int) -> str:
    return (
        _HUB_TEMPLATE.replace("__NAME__", builder)
        .replace("__HUB__", hub)
        .replace("__SEED__", str(seed))
        .replace("__HOPS__", str(hops))
    )


def _snippet(source: str, filename: str) -> list:
    """Compile a module-level snippet and return its body instructions."""
    compiled = compile(source, filename, "exec")
    items = list(Bytecode.from_code(compiled))
    if items and isinstance(items[0], Instr) and items[0].name == "RESUME":
        items.pop(0)
    if items and isinstance(items[-1], Instr) and items[-1].name == "RETURN_VALUE":
        items.pop()
        if items and isinstance(items[-1], Instr) and items[-1].name == "LOAD_CONST":
            items.pop()
    if items and isinstance(items[-1], Instr) and items[-1].name == "RETURN_CONST":
        items.pop()
    return items


def _relocate(items: list, location: object) -> list:
    return [
        Instr(item.name, item.arg, location=location)
        if isinstance(item, Instr)
        else item
        for item in items
    ]


def _module_functions(code: CodeType) -> set[str]:
    names: set[str] = set()
    for value in code.co_consts:
        if not isinstance(value, CodeType):
            continue
        if value.co_name.startswith("<"):
            continue
        if "__qualname__" in value.co_names and "__module__" in value.co_names:
            continue  # class body, not a function
        names.add(value.co_name)
    return names


def _referenced_names(code: CodeType) -> set[str]:
    names: set[str] = set()
    stack = [code]
    seen: set[int] = set()
    while stack:
        current = stack.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        for value in current.co_consts:
            if isinstance(value, CodeType):
                stack.append(value)
        for instruction in dis.get_instructions(current):
            if instruction.opname in ("LOAD_NAME", "LOAD_GLOBAL") and isinstance(
                instruction.argval, str
            ):
                names.add(instruction.argval)
    return names


def _free_name(code: CodeType, rng: random.Random) -> str:
    taken = set(code.co_names) | set(getattr(code, "co_varnames", ()))
    name = "_plw_h"
    while name in taken:
        name = f"_plw_h{rng.randrange(0x10, 0xFFFFFF):x}"
    return name


class CallDispatch(Module):
    """Routes calls between module-level functions through a dispatcher.

    ``order = 60`` — after ``CfgMut``, before ``LoopObfuscate``.
    """

    order = 60

    def __init__(self, *, hops: int = 3) -> None:
        if isinstance(hops, bool) or not isinstance(hops, int) or not 1 <= hops <= 8:
            raise ValueError("hops must be an int in [1, 8]")
        self.hops = hops

    def start(self, context: BuildContext) -> None:
        context.state[f"{self.name}.wrapped"] = 0

    def transform(
        self, code: CodeType, relative: Path, context: BuildContext
    ) -> CodeType:
        if code.co_name != "<module>":
            return code

        functions = _module_functions(code)
        if not functions:
            return code
        targets = {name for name in functions if name in _referenced_names(code)}
        if not targets:
            return code

        rng = random.Random(f"{relative.as_posix()}:{self.name}:{self.hops}")
        filename = code.co_filename or relative.as_posix()
        hub_name = _free_name(code, rng)
        builder_name = f"{hub_name}_b"

        bytecode = Bytecode.from_code(code)
        items = list(bytecode)
        entry = next(
            (
                index
                for index, item in enumerate(items)
                if isinstance(item, Instr) and item.name == "RESUME"
            ),
            None,
        )
        if entry is None:
            return code
        location = items[entry].location

        bootstrap = _snippet(
            _hub_source(builder_name, hub_name, rng.randrange(1, 1 << 31), self.hops),
            filename,
        )
        after: dict[int, list] = {entry: _relocate(bootstrap, location)}

        tokens: set[int] = set()
        wrapped = 0
        for index, item in enumerate(items):
            if not (isinstance(item, Instr) and item.name == "STORE_NAME"):
                continue
            name = item.arg
            if name not in targets:
                continue
            token = rng.randrange(0x10000, 0x7FFFFFFF)
            while token in tokens:
                token = rng.randrange(0x10000, 0x7FFFFFFF)
            tokens.add(token)
            wrap = _snippet(f"{name} = {hub_name}({token}, {name})", filename)
            after[index] = _relocate(wrap, location)
            wrapped += 1

        if not wrapped:
            return code

        result: list = []
        for index, item in enumerate(items):
            result.append(item)
            extra = after.get(index)
            if extra:
                result.extend(extra)

        context.state[f"{self.name}.wrapped"] += wrapped
        return Bytecode(result).to_code()
