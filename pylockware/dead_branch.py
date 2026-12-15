"""Insert a dead branch at the entry of a compiled module."""

from pathlib import Path
from types import CodeType

from bytecode import Bytecode, Instr, Label
from bytecode.instr import InstrLocation

from .modules import BuildContext, Module


class DeadBranch(Module):
    """Add a conditional jump to an unreachable instruction that breaks dis."""

    order = 20

    def transform(self, code: CodeType, relative: Path, context: BuildContext) -> CodeType:
        instructions = Bytecode.from_code(code)
        entry = instructions[0]
        if not isinstance(entry, Instr) or entry.name != "RESUME":
            raise ValueError(f"Expected module entry RESUME in {relative}")

        dead = Label()
        original = Label()
        location = InstrLocation(None, None, None, None)

        # Индекс заведомо за пределами co_names → dis.dis() упадёт с IndexError.
        # 255 безопасно почти для любого модуля; для гигантских модулей
        # увеличиваем индекс, чтобы он точно не попал в таблицу имён.
        bad_index = 255
        if len(code.co_names) >= bad_index:
            bad_index = len(code.co_names) + 1000

        instructions[1:1] = [
            Instr("LOAD_CONST", False, location=location),
            Instr("POP_JUMP_IF_TRUE", dead, location=location),
            Instr("JUMP_FORWARD", original, location=location),
            dead,
            # Валидный опкод, но arg — сырой int, которого нет в co_names.
            # bytecode.to_code() соберёт, а dis.dis() рухнет на co_names[arg].
            Instr("LOAD_NAME", bad_index, location=location),
            original,
        ]
        return instructions.to_code()
