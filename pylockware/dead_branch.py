from pathlib import Path
from types import CodeType

from bytecode import Bytecode, Instr, Label
from bytecode.instr import InstrLocation

from .modules import BuildContext, Module

class DeadBranch(Module):
    order = 20

    def transform(self, code: CodeType, relative: Path, context: BuildContext) -> CodeType:
        instructions = Bytecode.from_code(code)
        entry = instructions[0]
        if not isinstance(entry, Instr) or entry.name != "RESUME":
            raise ValueError(f"Expected module entry RESUME in {relative}")

        dead = Label()
        original = Label()
        location = InstrLocation(None, None, None, None)
        instructions[1:1] = [
            Instr("LOAD_CONST", False, location=location),
            Instr("POP_JUMP_IF_TRUE", dead, location=location),
            Instr("JUMP_FORWARD", original, location=location),
            dead,
            
            Instr("LOAD_NAME", 99999999999, location=location),
            original,
        ]
        return instructions.to_code()
