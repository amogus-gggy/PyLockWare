from pathlib import Path
from types import CodeType

from bytecode import Bytecode, Instr, Label
from bytecode.instr import InstrLocation

from .modules import BuildContext, Module


class DeadBranch(Module):
    order = 20

    def transform(self, code: CodeType, relative: Path, context: BuildContext) -> CodeType:
        abstract = Bytecode.from_code(code)
        first = abstract[0]
        if not isinstance(first, Instr) or first.name != "RESUME":
            raise ValueError(f"Expected RESUME in {relative}")

        location = InstrLocation(None, None, None, None)
        sentinel = "\x00__dead_branch__\x00"
        dead = Label()
        original = Label()

        abstract[1:1] = [
            Instr("LOAD_CONST", False, location=location),
            Instr("POP_JUMP_IF_TRUE", dead, location=location),
            Instr("JUMP_FORWARD", original, location=location),
            dead,
            Instr("LOAD_NAME", sentinel, location=location),
            original,
        ]

        context.state.setdefault("DeadBranch.sentinels", {})[relative] = sentinel
        return abstract.to_code()
