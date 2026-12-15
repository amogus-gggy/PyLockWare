"""Insert a dead branch at the entry of a compiled module."""

from pathlib import Path
from types import CodeType

from bytecode import Bytecode, Instr, Label
from bytecode.instr import InstrLocation

from .modules import BuildContext, Module


class DeadBranch(Module):
    """Add a conditional jump to an unreachable NOP."""

    order = 20

    def transform(self, code: CodeType, relative: Path, context: BuildContext) -> CodeType:
        instructions = Bytecode.from_code(code)
        entry = instructions[0]
        if not isinstance(entry, Instr) or entry.name != "RESUME":
            raise ValueError(f"Expected module entry RESUME in {relative}")

        dead = Label()
        original = Label()
        location = InstrLocation(None, None, None, None)
        # Insert before existing labels and exception regions. Since the
        # condition is always false, execution jumps directly to the body.
        instructions[1:1] = [
            Instr("LOAD_CONST", False, location=location),
            Instr("POP_JUMP_IF_TRUE", dead, location=location),
            Instr("JUMP_FORWARD", original, location=location),
            dead,
            Instr("NOP", location=location),
            original,
        ]
        return instructions.to_code()
