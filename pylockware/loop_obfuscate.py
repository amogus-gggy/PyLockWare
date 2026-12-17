"""Hide compiled loops from bytecode decompilers."""

import dis
from pathlib import Path
from types import CodeType

from bytecode import Bytecode, Instr
from bytecode.instr import InstrLocation

from .modules import BuildContext, Module


_SENTINEL = "\x00__pylockware_loop_obfuscation_dead__\x00"


def _contains_loop(code: CodeType) -> bool:
    """Return whether this code object contains a compiled loop edge."""
    for instruction in dis.get_instructions(code):
        if instruction.opname == "FOR_ITER":
            return True
        if (instruction.opcode in dis.hasjrel
                and isinstance(instruction.argval, int)
                and instruction.argval <= instruction.offset):
            return True
    return False


def _append_loop_marker(code: CodeType) -> tuple[CodeType, str]:
    """Append unreachable bytecode and return its temporary name marker."""
    sentinel = _SENTINEL
    suffix = 0
    while sentinel in code.co_names:
        suffix += 1
        sentinel = f"{_SENTINEL}{suffix}"

    abstract = Bytecode.from_code(code)
    abstract.append(Instr(
        "LOAD_NAME", sentinel,
        location=InstrLocation(None, None, None, None),
    ))
    obfuscated = abstract.to_code()

    # Keep the marker valid until compile_module has applied any other
    # bytecode transforms, including DeadBranch's own disassembly patch.
    if not obfuscated.co_names or obfuscated.co_names[-1] != sentinel:
        raise ValueError("Could not append loop-obfuscation sentinel")
    return obfuscated, sentinel


def invalidate_markers(code: CodeType, markers: tuple[str, ...]) -> CodeType:
    """Remove the final sentinel names after all code transforms have run."""
    marker_set = set(markers)

    def walk(current: CodeType) -> CodeType:
        constants = tuple(
            walk(value) if isinstance(value, CodeType) else value
            for value in current.co_consts
        )
        if constants != current.co_consts:
            current = current.replace(co_consts=constants)
        while current.co_names and current.co_names[-1] in marker_set:
            current = current.replace(co_names=current.co_names[:-1])
        if marker_set.intersection(current.co_names):
            raise ValueError("Loop-obfuscation sentinel is not the final name")
        return current

    return walk(code)


class LoopObfuscate(Module):
    """Make loop-bearing code objects undecodable by normal decompilers.

    The transform is bytecode-only. It leaves code without loops unchanged and
    recursively handles nested functions, generators, and comprehensions.
    The extra instruction follows the code object's terminal return, so normal
    execution is unchanged; bytecode readers encounter its invalid name index.
    """

    order = 90

    def transform(self, code: CodeType, relative: Path,
                  context: BuildContext) -> CodeType:
        markers = []

        def walk(current: CodeType) -> CodeType:
            constants = tuple(
                walk(value) if isinstance(value, CodeType) else value
                for value in current.co_consts
            )
            if constants != current.co_consts:
                current = current.replace(co_consts=constants)
            if _contains_loop(current):
                current, marker = _append_loop_marker(current)
                markers.append(marker)
            return current

        result = walk(code)
        if markers:
            marker_map = context.state.setdefault("LoopObfuscate.markers", {})
            previous = marker_map.get(relative, ())
            marker_map[relative] = (*previous, *markers)
        return result
