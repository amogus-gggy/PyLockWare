from pathlib import Path
from types import CodeType

from bytecode import Bytecode, ConcreteInstr, Instr, Label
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

        concrete = abstract.to_concrete_bytecode()
        sentinel_idx = list(concrete.names).index(sentinel)

        for instr in concrete:
            if (
                isinstance(instr, ConcreteInstr)
                and instr.name == "LOAD_NAME"
                and instr.arg == sentinel_idx
            ):
                instr.arg = 255
                break

        return concrete.to_code()
