"""Bytecode-only dispatch for calls to module-level functions."""

from __future__ import annotations

import dis
import inspect
import random
import sys
from pathlib import Path
from types import CodeType

from bytecode import Bytecode, CompilerFlags, Instr, Label

from .modules import BuildContext, Module

__all__ = ["CallDispatch"]


def _named_code(code: CodeType) -> dict[str, CodeType]:
    """Return module-level function code objects, excluding class bodies."""
    functions: dict[str, CodeType] = {}
    for value in code.co_consts:
        if not isinstance(value, CodeType) or value.co_name.startswith("<"):
            continue
        if "__qualname__" in value.co_names and "__module__" in value.co_names:
            continue
        functions[value.co_name] = value
    return functions


def _referenced_names(code: CodeType) -> set[str]:
    """Collect global/name lookups from a module and all nested code objects."""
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


def _free_names(
    code: CodeType, rng: random.Random, hops: int
) -> tuple[tuple[str, ...], str, str]:
    """Choose hidden module globals that do not collide with user names."""
    taken = set(code.co_names) | _referenced_names(code) | set(_named_code(code))
    names: list[str] = []
    for role in [*(f"t{i}" for i in range(hops)), "call", "wrap"]:
        candidate = f"_plw_{role}_{rng.randrange(0x10000, 0xFFFFFF):x}"
        while candidate in taken:
            candidate = f"_plw_{role}_{rng.randrange(0x10000, 0xFFFFFF):x}"
        taken.add(candidate)
        names.append(candidate)
    return tuple(names[:hops]), names[hops], names[hops + 1]


def _make_code(
    *,
    name: str,
    filename: str,
    first_lineno: int,
    argcount: int,
    argnames: list[str],
    flags: CompilerFlags,
    instructions: list,
) -> CodeType:
    """Assemble a code object directly from instructions and metadata."""
    bytecode = Bytecode(instructions)
    bytecode.name = name
    bytecode.qualname = name
    bytecode.filename = filename
    bytecode.first_lineno = max(1, first_lineno)
    bytecode.argcount = argcount
    bytecode.posonlyargcount = 0
    bytecode.kwonlyargcount = 0
    bytecode.argnames = argnames
    bytecode.flags = flags
    return bytecode.to_code()


def _make_function_instruction() -> Instr:
    """Return the MAKE_FUNCTION form accepted by this CPython version."""
    try:
        return Instr("MAKE_FUNCTION", 0)
    except ValueError:  # Python 3.13 removed its zero-valued operand.
        return Instr("MAKE_FUNCTION")


def _dispatcher_code(
    *,
    filename: str,
    first_lineno: int,
    dispatcher_name: str,
    tables: tuple[str, ...],
) -> CodeType:
    """Build ``dispatch(token, args, kwargs)`` without Python source text."""
    lookup = [
        *(Instr("LOAD_GLOBAL", (False, table)) for table in reversed(tables)),
        Instr("LOAD_FAST", "token"),
        *(Instr("BINARY_SUBSCR") for _ in tables),
    ]
    call_prefix = (
        [*lookup, Instr("PUSH_NULL")]
        if sys.version_info >= (3, 13)
        else [Instr("PUSH_NULL"), *lookup]
    )
    instructions = [
        Instr("RESUME", 0),
        *call_prefix,
        Instr("LOAD_FAST", "args"),
        Instr("BUILD_MAP", 0),
        Instr("LOAD_FAST", "kwargs"),
        Instr("DICT_MERGE", 1),
        Instr("CALL_FUNCTION_EX", 1),
        Instr("RETURN_VALUE"),
    ]
    flags = CompilerFlags.OPTIMIZED | CompilerFlags.NEWLOCALS
    return _make_code(
        name=dispatcher_name,
        filename=filename,
        first_lineno=first_lineno,
        argcount=3,
        argnames=["token", "args", "kwargs"],
        flags=flags,
        instructions=instructions,
    )


def _wrapper_code(
    *,
    filename: str,
    function_code: CodeType,
    function_name: str,
    dispatcher_name: str,
    token: int,
) -> CodeType:
    """Build a forwarding wrapper with native sync/coroutine/generator flags."""
    flags = (
        CompilerFlags.OPTIMIZED
        | CompilerFlags.NEWLOCALS
        | CompilerFlags.VARARGS
        | CompilerFlags.VARKEYWORDS
    )
    instructions = [
        Instr("RESUME", 0),
        Instr("LOAD_GLOBAL", (True, dispatcher_name)),
        Instr("LOAD_CONST", token),
        Instr("LOAD_FAST", "args"),
        Instr("LOAD_FAST", "kwargs"),
        Instr("CALL", 3),
        Instr("RETURN_VALUE"),
    ]
    yield_operand = 1 if sys.version_info >= (3, 13) else 2

    if function_code.co_flags & inspect.CO_COROUTINE:
        flags |= CompilerFlags.COROUTINE
        end, start = Label(), Label()
        instructions = [
            Instr("RETURN_GENERATOR"),
            Instr("POP_TOP"),
            Instr("RESUME", 0),
            Instr("LOAD_GLOBAL", (True, dispatcher_name)),
            Instr("LOAD_CONST", token),
            Instr("LOAD_FAST", "args"),
            Instr("LOAD_FAST", "kwargs"),
            Instr("CALL", 3),
            Instr("GET_AWAITABLE", 0),
            Instr("LOAD_CONST", None),
            start,
            Instr("SEND", end),
            Instr("YIELD_VALUE", yield_operand),
            Instr("RESUME", 3),
            Instr("JUMP_BACKWARD_NO_INTERRUPT", start),
            end,
            Instr("END_SEND"),
            Instr("RETURN_VALUE"),
        ]
    elif function_code.co_flags & inspect.CO_GENERATOR:
        flags |= CompilerFlags.GENERATOR
        end, start = Label(), Label()
        instructions = [
            Instr("RETURN_GENERATOR"),
            Instr("POP_TOP"),
            Instr("RESUME", 0),
            Instr("LOAD_GLOBAL", (True, dispatcher_name)),
            Instr("LOAD_CONST", token),
            Instr("LOAD_FAST", "args"),
            Instr("LOAD_FAST", "kwargs"),
            Instr("CALL", 3),
            Instr("GET_YIELD_FROM_ITER"),
            Instr("LOAD_CONST", None),
            start,
            Instr("SEND", end),
            Instr("YIELD_VALUE", yield_operand),
            Instr("RESUME", 2),
            Instr("JUMP_BACKWARD_NO_INTERRUPT", start),
            end,
            Instr("END_SEND"),
            Instr("POP_TOP"),
            Instr("LOAD_CONST", None),
            Instr("RETURN_VALUE"),
        ]

    return _make_code(
        name=function_name,
        filename=filename,
        first_lineno=function_code.co_firstlineno,
        argcount=0,
        argnames=["args", "kwargs"],
        flags=flags,
        instructions=instructions,
    )


def _set_wrapper_metadata(wrapper_name: str, function_name: str) -> list:
    """Copy the observable function metadata without importing functools."""
    instructions = [
        Instr("LOAD_NAME", function_name),
        Instr("LOAD_NAME", wrapper_name),
        Instr("STORE_ATTR", "__wrapped__"),
    ]
    for attribute in (
        "__defaults__",
        "__kwdefaults__",
        "__annotations__",
        "__doc__",
        "__module__",
        "__qualname__",
    ):
        instructions.extend(
            [
                Instr("LOAD_NAME", function_name),
                Instr("LOAD_ATTR", (False, attribute)),
                Instr("LOAD_NAME", wrapper_name),
                Instr("STORE_ATTR", attribute),
            ]
        )
    instructions.extend(
        [
            Instr("BUILD_MAP", 0),
            Instr("LOAD_NAME", function_name),
            Instr("LOAD_ATTR", (False, "__dict__")),
            Instr("DICT_UPDATE", 1),
            Instr("LOAD_NAME", wrapper_name),
            Instr("STORE_ATTR", "__dict__"),
        ]
    )
    return instructions


class CallDispatch(Module):
    """Routes referenced module-level function calls through bytecode tables.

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

        functions = _named_code(code)
        targets = {
            name
            for name, function_code in functions.items()
            if name in _referenced_names(code)
            and not function_code.co_flags & inspect.CO_ASYNC_GENERATOR
        }
        if not targets:
            return code

        rng = random.Random(f"{relative.as_posix()}:{self.name}:{self.hops}")
        tables, dispatcher_name, wrapper_name = _free_names(code, rng, self.hops)
        filename = code.co_filename or relative.as_posix()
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

        dispatcher = _dispatcher_code(
            filename=filename,
            first_lineno=code.co_firstlineno,
            dispatcher_name=dispatcher_name,
            tables=tables,
        )
        bootstrap = [
            *(
                instruction
                for table in tables
                for instruction in (
                    Instr("BUILD_MAP", 0),
                    Instr("STORE_NAME", table),
                )
            ),
            Instr("LOAD_CONST", dispatcher),
            _make_function_instruction(),
            Instr("STORE_NAME", dispatcher_name),
        ]
        after: dict[int, list] = {entry: bootstrap}

        tokens: set[int] = set()
        keys: set[int] = set()
        wrapped = 0
        for store_index, item in enumerate(items):
            if not (isinstance(item, Instr) and item.name == "STORE_NAME"):
                continue
            function_name = item.arg
            function_code = functions.get(function_name)
            if function_name not in targets or function_code is None:
                continue

            token = rng.randrange(0x10000, 0x7FFFFFFF)
            while token in tokens or token in keys:
                token = rng.randrange(0x10000, 0x7FFFFFFF)
            tokens.add(token)
            chain = [token]
            for _ in range(self.hops - 1):
                key = rng.randrange(0x10000, 0x7FFFFFFF)
                while key in tokens or key in keys:
                    key = rng.randrange(0x10000, 0x7FFFFFFF)
                keys.add(key)
                chain.append(key)

            wrapper = _wrapper_code(
                filename=filename,
                function_code=function_code,
                function_name=function_name,
                dispatcher_name=dispatcher_name,
                token=token,
            )
            skip_wrapper = Label()
            extra = []
            extra.extend(
                [
                    Instr("LOAD_NAME", function_name),
                    Instr("LOAD_ATTR", (False, "__class__")),
                    Instr("LOAD_NAME", dispatcher_name),
                    Instr("LOAD_ATTR", (False, "__class__")),
                    Instr("IS_OP", 0),
                    Instr("POP_JUMP_IF_FALSE", skip_wrapper),
                ]
            )
            for table_index, table in enumerate(tables):
                # Each table maps one random key to the next hop or function.
                value = (
                    [Instr("LOAD_CONST", chain[table_index + 1])]
                    if table_index + 1 < self.hops
                    else [Instr("LOAD_NAME", function_name)]
                )
                extra.extend(
                    [
                        *value,
                        Instr("LOAD_NAME", table),
                        Instr("LOAD_CONST", chain[table_index]),
                        Instr("STORE_SUBSCR"),
                    ]
                )
            extra.extend(
                [
                    Instr("LOAD_CONST", wrapper),
                    _make_function_instruction(),
                    Instr("STORE_NAME", wrapper_name),
                    *_set_wrapper_metadata(wrapper_name, function_name),
                    Instr("LOAD_NAME", wrapper_name),
                    Instr("STORE_NAME", function_name),
                    Instr("DELETE_NAME", wrapper_name),
                    skip_wrapper,
                ]
            )
            after[store_index] = extra
            wrapped += 1

        if not wrapped:
            return code

        result: list = []
        for index, item in enumerate(items):
            result.append(item)
            result.extend(after.get(index, ()))

        bytecode[:] = result
        context.state[f"{self.name}.wrapped"] += wrapped
        return bytecode.to_code()
