"""Allocate identifiers for extensions in a single build."""

from hashlib import blake2s
from itertools import count
from pathlib import Path
from types import CodeType
from unicodedata import normalize


class NameGenerator:
    """Reserve unique names from a build-wide sequence."""

    def __init__(self) -> None:
        self._issued: set[str] = set()
        self._sequence = count()

    def allocate(
        self, code: CodeType, relative: Path | None = None, *, prefix: str = "_"
    ) -> str:
        """Return and reserve a name absent from this module's code tree.

        The optional relative path is accepted for compatibility.
        """
        prefix = normalize("NFKC", prefix)
        if not prefix.isidentifier():
            raise ValueError("The name prefix must be a Python identifier")

        occupied: set[str] = set()
        pending = [code]
        while pending:
            current = pending.pop()
            occupied.update(
                current.co_names, current.co_varnames, current.co_cellvars, current.co_freevars
            )
            pending.extend(value for value in current.co_consts if isinstance(value, CodeType))

        while True:
            ordinal = str(next(self._sequence)).encode("ascii")
            suffix = blake2s(ordinal, digest_size=8).hexdigest()
            name = f"{prefix}{suffix}"
            if name not in occupied and name not in self._issued:
                self._issued.add(name)
                return name
