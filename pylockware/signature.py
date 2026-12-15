"""Example module that adds a string to each compiled module's globals."""

from pathlib import Path
from types import CodeType

from bytecode import Bytecode, Instr

from .modules import BuildContext, Module


class Signature(Module):
    """Add a private marker without changing exports from wildcard imports."""

    order = 10
    variable = "__pylockware__"
    value = "obfuscated by pylockware v3"

    def transform(self, code: CodeType, relative: Path, context: BuildContext) -> CodeType:
        """Insert the marker once, leaving existing module bindings alone."""
        instructions = Bytecode.from_code(code)
        if any(
            isinstance(op, Instr)
            and op.name in {"STORE_NAME", "STORE_GLOBAL"}
            and op.arg == self.variable
            for op in instructions
        ):
            return code

        # Keep CPython's entry instruction first. Insert before any labels
        # or protected regions so loops never repeat the assignment.
        entry = instructions[0]
        if not isinstance(entry, Instr) or entry.name != "RESUME":
            raise ValueError(f"Expected module entry RESUME in {relative}")
        instructions[1:1] = [
            Instr("LOAD_CONST", self.value, location=entry.location),
            Instr("STORE_NAME", self.variable, location=entry.location),
        ]
        # The assembler updates jump offsets, stack size and exception tables.
        return instructions.to_code()
