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


def _insert_loop_guard(code: CodeType) -> tuple[CodeType, tuple[str, str]]:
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
    marker = _unique(_SENTINEL, code.co_consts)
    # Keep three NOPs next to the marker as room for EXTENDED_ARG prefixes.
    # invalidate_markers uses them when the constant table has no free 8-bit
    # index, so the marker stays invalid even in code with large name tables.
    body = [
        *(Instr("NOP", location=location) for _ in range(3)),
        Instr("LOAD_CONST", marker, location=location),
        Instr("POP_TOP", location=location),
    ]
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
    return result, ("LOAD_CONST", marker)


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
        instructions = list(dis.get_instructions(current))
        by_offset = {instruction.offset: instruction for instruction in instructions}
        bytecode = bytearray(current.co_code)
        changed = False
        for instruction in instructions:
            if (instruction.opname, instruction.argval) in marker_set:
                if instruction.opname == "LOAD_CONST" and len(current.co_consts) > 255:
                    # Index 255 can still be valid in a full 256-entry table.
                    # Turn the adjacent placeholders into enough prefixes for
                    # a maximal 32-bit operand, which is outside the table.
                    prefix_instructions = []
                    offset = instruction.offset - 2
                    while offset in by_offset:
                        previous = by_offset[offset]
                        if previous.opname not in {"EXTENDED_ARG", "NOP"}:
                            break
                        prefix_instructions.append(previous)
                        offset -= 2

                    existing = [item for item in prefix_instructions
                                if item.opname == "EXTENDED_ARG"]
                    if len(existing) > 3:
                        raise ValueError(
                            f"Too many argument prefixes in {current.co_qualname}"
                        )
                    needed = max(0, 3 - len(existing))
                    placeholders = [item for item in prefix_instructions
                                    if item.opname == "NOP"]
                    if len(placeholders) < needed:
                        raise ValueError(
                            f"Could not invalidate loop marker in {current.co_qualname}"
                        )
                    prefixes = [item.offset for item in existing]
                    prefixes.extend(item.offset for item in placeholders[:needed])
                    prefixes.sort()
                    if len(prefixes) != 3:
                        raise ValueError(
                            f"Could not invalidate loop marker in {current.co_qualname}"
                        )
                    # Keep the value below the signed 32-bit boundary. On
                    # CPython 3.12, 0xFFFFFFFF is decoded as -1 and can index
                    # the last constant instead of failing.
                    for index, prefix_offset in enumerate(prefixes):
                        bytecode[prefix_offset] = dis.opmap["EXTENDED_ARG"]
                        bytecode[prefix_offset + 1] = 127 if index == 0 else 255
                    bytecode[instruction.offset + 1] = 255
                else:
                    # With at most 255 constants, index 255 is out of range.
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
                markers.append(marker)
            return current

        result = walk(code)
        if markers:
            marker_map = context.state.setdefault("LoopObfuscate.markers", {})
            previous = marker_map.get(relative, ())
            marker_map[relative] = (*previous, *markers)
        return result
