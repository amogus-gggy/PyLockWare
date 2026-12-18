"""Replace named module function call targets with bytecode resolver calls."""

import dis
import random
import sys
from pathlib import Path
from types import CodeType

from bytecode import BinaryOp, Bytecode, Compare, CompilerFlags, Instr, Label
from bytecode.instr import InstrLocation

from .modules import BuildContext, Module

__all__ = ["CallDispatch"]

_NULL_FIRST = sys.version_info < (3, 13)
_ARTIFICIAL = InstrLocation(None, None, None, None)


def _function_names(code: CodeType) -> set[str]:
    names = set()
    for value in code.co_consts:
        if not isinstance(value, CodeType):
            continue
        if value.co_name.startswith("<generic parameters of "):
            names.update(_function_names(value))
        elif not value.co_name.startswith("<") and value.co_flags & CompilerFlags.OPTIMIZED:
            names.add(value.co_name)
    return names


def _all_names(code: CodeType) -> set[str]:
    names = set(code.co_names)
    for value in code.co_consts:
        if isinstance(value, CodeType):
            names.update(_all_names(value))
    return names


def _resolver_code(
    module: CodeType, name: str, targets: list[str], routes: tuple[int, ...]
) -> CodeType:
    """Resolve a slot to the current binding in the caller's lookup scope."""
    namespace = "namespace"
    first, second, select = Label(), Label(), Label()
    result = Label()

    def subscript() -> Instr:
        if "BINARY_SUBSCR" in dis.opmap:
            return Instr("BINARY_SUBSCR")
        return Instr("BINARY_OP", BinaryOp.SUBSCR)

    def branch_if_true(target: Label) -> list[Instr]:
        # 3.13+ requires a bool on the stack for conditional jumps.
        ops = [Instr("TO_BOOL")] if "TO_BOOL" in dis.opmap else []
        return [*ops, Instr("POP_JUMP_IF_TRUE", target)]

    def exit_if_terminal() -> list[Instr]:
        return [
            Instr("COPY", 1),
            Instr("LOAD_CONST", 0),
            Instr("COMPARE_OP", Compare.LT),
            *branch_if_true(select),
        ]

    # Both blocks are reachable from entry and from each other. The pair on
    # the evaluation stack has opposite order at their entry points.
    instructions = [
        Instr("RESUME", 0),
        Instr("LOAD_CONST", routes),
        Instr("LOAD_FAST", "slot"),
        Instr("COPY", 1),
        Instr("LOAD_CONST", 1),
        Instr("BINARY_OP", BinaryOp.AND),
        *branch_if_true(first),
        Instr("SWAP", 2),
        Instr("JUMP_FORWARD", second),
        first,  # [routes, slot]
        Instr("COPY", 2),
        Instr("SWAP", 2),
        subscript(),
        *exit_if_terminal(),
        Instr("SWAP", 2),
        second,  # [slot, routes]
        Instr("COPY", 1),
        Instr("SWAP", 3),
        subscript(),
        *exit_if_terminal(),
        Instr("JUMP_BACKWARD", first),
        select,  # [routes, complemented target index]
        Instr("SWAP", 2),
        Instr("POP_TOP"),
        Instr("UNARY_INVERT"),
    ]

    def emit_targets(start: int, stop: int) -> None:
        if stop - start == 1:
            target = targets[start]
            use_globals = Label()
            instructions.extend([
                Instr("POP_TOP"),  # The leaf no longer needs the target index.
                Instr("LOAD_FAST", namespace),
                Instr("COPY", 1),
                Instr("POP_JUMP_IF_NONE", use_globals),
                Instr("LOAD_FROM_DICT_OR_GLOBALS", target),
                Instr("JUMP_FORWARD", result),
                use_globals,
                Instr("POP_TOP"),
                Instr("LOAD_GLOBAL", (False, target)),
                Instr("JUMP_FORWARD", result),
            ])
            return

        middle = (start + stop) // 2
        upper = Label()
        instructions.extend([
            Instr("COPY", 1),
            Instr("LOAD_CONST", middle),
            Instr("COMPARE_OP", Compare.LT),
        ])
        if "TO_BOOL" in dis.opmap:
            instructions.append(Instr("TO_BOOL"))
        instructions.append(Instr("POP_JUMP_IF_FALSE", upper))
        emit_targets(start, middle)
        instructions.append(upper)
        emit_targets(middle, stop)

    emit_targets(0, len(targets))
    instructions.extend([result, Instr("RETURN_VALUE")])
    resolver = Bytecode(instructions)
    resolver.name = resolver.qualname = name
    resolver.filename = module.co_filename
    resolver.first_lineno = max(1, module.co_firstlineno)
    resolver.argcount = 2
    resolver.argnames = ["slot", namespace]
    resolver.flags = CompilerFlags.OPTIMIZED | CompilerFlags.NEWLOCALS
    return resolver.to_code()


def _rewrite_calls(
    code: CodeType, resolver: str, slots: dict[str, int],
    bootstrap: CodeType | None = None,
) -> tuple[CodeType, int]:
    bytecode = Bytecode.from_code(code)
    rewritten = []
    count = 0
    for index, item in enumerate(bytecode):
        if not isinstance(item, Instr):
            rewritten.append(item)
            continue

        if item.name == "LOAD_CONST" and isinstance(item.arg, CodeType):
            nested, child_count = _rewrite_calls(item.arg, resolver, slots)
            count += child_count
            rewritten.append(Instr("LOAD_CONST", nested, location=item.location))
            continue

        global_call = item.name == "LOAD_GLOBAL" and item.arg[0] and item.arg[1] in slots
        name_call = item.name == "LOAD_NAME" and item.arg in slots
        if name_call:
            null_index = index - 1 if _NULL_FIRST else index + 1
            null = bytecode[null_index] if 0 <= null_index < len(bytecode) else None
            name_call = isinstance(null, Instr) and null.name == "PUSH_NULL"

        if global_call or name_call:
            location = item.location
            target = item.arg[1] if global_call else item.arg
            # LOAD_GLOBAL with the low bit set supplies the original CALL's
            # NULL as well as its target. LOAD_NAME has a separate PUSH_NULL.
            if global_call and _NULL_FIRST:
                rewritten.append(Instr("PUSH_NULL", location=location))
            rewritten.extend([
                Instr("LOAD_GLOBAL", (True, resolver), location=location),
                Instr("LOAD_CONST", slots[target], location=location),
                Instr("LOAD_LOCALS", location=location) if name_call
                else Instr("LOAD_CONST", None, location=location),
                Instr("CALL", 2, location=location),
            ])
            if global_call and not _NULL_FIRST:
                rewritten.append(Instr("PUSH_NULL", location=location))
            count += 1
        else:
            rewritten.append(item)

        if bootstrap is not None and item.name == "RESUME" and item.arg == 0:
            make_function = (
                Instr("MAKE_FUNCTION", 0, location=_ARTIFICIAL)
                if _NULL_FIRST else Instr("MAKE_FUNCTION", location=_ARTIFICIAL)
            )
            rewritten.extend([
                Instr("LOAD_CONST", bootstrap, location=_ARTIFICIAL),
                make_function,
                Instr("STORE_GLOBAL", resolver, location=_ARTIFICIAL),
            ])

    if not count:
        return code, 0

    bytecode[:] = rewritten
    # Retain reserved slots even when the compiler optimized away their uses.
    bytecode.argnames = list(code.co_varnames)
    return bytecode.to_code(), count


class CallDispatch(Module):
    """Resolve calls to module-level functions through a shared bytecode function."""

    # CfgMut inserts jumps between instructions of the call protocol.
    order = 40

    def __init__(self, *, hops: int = 3) -> None:
        if isinstance(hops, bool) or not isinstance(hops, int) or not 1 <= hops <= 8:
            raise ValueError("hops must be an int in [1, 8]")
        self.hops = hops

    def transform(
        self, code: CodeType, relative: Path, context: BuildContext
    ) -> CodeType:
        if code.co_name != "<module>":
            return code
        targets = sorted(_function_names(code))
        if not targets:
            return code

        rng = random.Random(f"{relative.as_posix()}:{self.name}:{self.hops}")
        names = _all_names(code)
        while True:
            resolver = f"_plw_call_{rng.randrange(1 << 24):06x}"
            if resolver not in names:
                break

        rng.shuffle(targets)
        # Each route has exactly hops edges. Nonnegative entries lead to a
        # table slot, and negative entries encode a destination as ~index.
        width = len(targets)
        intermediate = list(range(width, width * self.hops))
        rng.shuffle(intermediate)
        nodes = [*range(width), *intermediate]
        routes = [0] * len(nodes)
        for origin, destination in zip(nodes, intermediate):
            routes[origin] = destination
        for index, node in enumerate(nodes[-width:]):
            routes[node] = ~index
        slots = {target: slot for slot, target in enumerate(targets)}
        dispatcher = _resolver_code(code, resolver, targets, tuple(routes))
        result, _ = _rewrite_calls(code, resolver, slots, dispatcher)
        return result
