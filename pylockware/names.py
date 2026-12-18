"""Allocate identifiers for extensions in a single build."""

from hashlib import blake2s
from pathlib import Path
from types import CodeType
from unicodedata import normalize


class NameGenerator:
    """Reserve unique names without depending on the output directory."""

    def __init__(self) -> None:
        self._issued: set[str] = set()
        self._next: dict[tuple[Path, str], int] = {}

    def allocate(
        self, code: CodeType, relative: Path, *, prefix: str = "_plw_"
    ) -> str:
        """Return and reserve a name absent from this module's code tree."""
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

        path_hash = blake2s(
            relative.as_posix().encode("utf-8", "surrogatepass"), digest_size=6
        ).hexdigest()
        key = (relative, prefix)
        index = self._next.get(key, 0)
        # A counter guarantees that each attempt produces a different candidate.
        while True:
            name = f"{prefix}{path_hash}_{index:x}"
            index += 1
            if name not in occupied and name not in self._issued:
                self._next[key] = index
                self._issued.add(name)
                return name
