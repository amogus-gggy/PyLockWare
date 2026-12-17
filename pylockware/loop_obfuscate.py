"""Hide compiled loops from bytecode decompilers."""

import dis
from pathlib import Path
from types import CodeType

from bytecode import Bytecode, Instr, Label
from bytecode.instr import InstrLocation

from .modules import BuildContext, Module


_SENTINEL = "\x00__pylockware_loop_obfuscation_dead__\x00"


def _contains_loop(code: CodeType) -> bool:
    """Return whether this code object contains a compiled loop edge."""
    instructions = list(dis.get_instructions(code))
    send_ends = {i.offset for i in instructions if i.opname == "END_SEND"}
    for instruction in instructions:
        if instruction.opname in {"FOR_ITER", "GET_ANEXT"}:
            return True
        # The SEND retry and CLEANUP_THROW paths also jump backwards
        # for a single await or yield from.
        if (instruction.opname == "JUMP_BACKWARD"
                and instruction.argval not in send_ends):
            return True
    return False


def _insert_loop_guard(code: CodeType) -> tuple[CodeType, tuple[str, str] | None]:
    """Preserve the complete fast-local layout, including unused slots."""

    abstract = Bytecode.from_code(code)
    # bytecode seeds the slot table from argnames. The signature itself is
    # defined by argcount, posonlyargcount, kwonlyargcount and the flags.
    abstract.argnames = list(code.co_varnames)
    resume = next((index for index, item in enumerate(abstract)
                   if isinstance(item, Instr) and item.name == "RESUME"), None)
    if resume is None:
        raise ValueError(f"Expected RESUME in loop code {code.co_name}")
    dead, original = Label(), Label()
    location = InstrLocation(None, None, None, None)
    # A full one-byte name table has no spare index for the legacy marker.
    # Keep the branch stack-neutral without referencing the name table.
    marker = None
    body = [Instr("NOP", location=location)]
    if len(code.co_names) < 255:
        name = _unique(_SENTINEL, code.co_names)
        marker = ("LOAD_NAME", name)
        body = [Instr("LOAD_NAME", name, location=location),
                Instr("POP_TOP", location=location)]
    abstract[resume + 1:resume + 1] = [
        Instr("LOAD_CONST", False, location=location),
        Instr("POP_JUMP_IF_TRUE", dead, location=location),
        Instr("JUMP_FORWARD", original, location=location),
        dead,
        *body,
        original,
    ]
    result = abstract.to_code()
    if (result.co_varnames != code.co_varnames or result.co_cellvars != code.co_cellvars
            or result.co_freevars != code.co_freevars):
        raise ValueError(f"Local slot layout changed in {code.co_qualname}")
    return result, marker


def _unique(prefix: str, pool: tuple[object, ...]) -> str:
    marker = prefix
    suffix = 0
    while marker in pool:
        suffix += 1
        marker = f"{prefix}{suffix}"
    return marker


def invalidate_markers(code: CodeType,
                       markers: tuple[tuple[str, object], ...]) -> CodeType:
    """Invalidate dead marker operands after all code transforms have run."""
    marker_set = set(markers)

    def walk(current: CodeType) -> CodeType:
        constants = tuple(
            walk(value) if isinstance(value, CodeType) else value
            for value in current.co_consts
        )
        if constants != current.co_consts:
            current = current.replace(co_consts=constants)
        bytecode = bytearray(current.co_code)
        changed = False
        for instruction in dis.get_instructions(current):
            if (instruction.opname, instruction.argval) in marker_set:
                # The marker is assigned a small operand first. 255 is outside
                # the selected table, so readers fail before reaching the loop.
                bytecode[instruction.offset + 1] = 255
                changed = True
        return current.replace(co_code=bytes(bytecode)) if changed else current

    return walk(code)


class LoopObfuscate(Module):
    """Apply the loop guard where the local layout can be preserved.

    The transform is bytecode-only. It leaves code without loops unchanged and
    recursively handles nested functions, generators, and comprehensions.
    """

    order = 90

    def transform(self, code: CodeType, relative: Path,
                  context: BuildContext) -> CodeType:
        markers: list[tuple[str, str]] = []

        def walk(current: CodeType) -> CodeType:
            constants = tuple(
                walk(value) if isinstance(value, CodeType) else value
                for value in current.co_consts
            )
            if constants != current.co_consts:
                current = current.replace(co_consts=constants)
            if _contains_loop(current):
                current, marker = _insert_loop_guard(current)
                if marker is not None:
                    markers.append(marker)
            return current

        result = walk(code)
        if markers:
            marker_map = context.state.setdefault("LoopObfuscate.markers", {})
            previous = marker_map.get(relative, ())
            marker_map[relative] = (*previous, *markers)
        return result
