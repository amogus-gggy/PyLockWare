"""Public extension API. Registries are local to the caller, never global."""

from types import CodeType
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from pathlib import Path

from .names import NameGenerator


@dataclass(frozen=True)
class BuildContext:
    """Resolved paths and mutable shared data for exactly one build."""

    source: Path
    output: Path
    # Prefix keys with the module name to avoid accidental collisions.
    state: dict[str, object] = field(default_factory=dict)
    names: NameGenerator = field(
        default_factory=NameGenerator, init=False, repr=False, compare=False,
    )


class Module(ABC):
    """Subclass and register an instance. Lower order values run first."""

    order: int = 100

    @property
    def name(self) -> str:
        """Unique registry key. Override for named instances of the same class."""
        return type(self).__name__

    def start(self, context: BuildContext) -> None:
        """Initialize shared state once before visiting files."""

    def transform_source(self, source: bytes, relative: Path,
                         context: BuildContext) -> bytes:
        """Optionally transform source before CPython compiles it."""
        return source

    @abstractmethod
    def transform(self, code: CodeType, relative: Path, context: BuildContext) -> CodeType:
        """Return the updated module code object for a source-relative Python path."""

    def finish(self, context: BuildContext) -> None:
        """Validate or report results after compilation, before publication."""


class Registry:
    """Collect modules in registration order and reject duplicate names."""

    def __init__(self, *modules: Module) -> None:
        """Optionally register an initial sequence of modules."""
        self._modules: dict[str, Module] = {}
        for module in modules:
            self.register(module)

    def register(self, module: Module) -> None:
        """Add one instance without changing other registries."""
        if not isinstance(module, Module):
            raise TypeError("Expected a Module instance")
        if module.name in self._modules:
            raise ValueError(f"Duplicate module: {module.name}")
        self._modules[module.name] = module

    def ordered(self) -> tuple[Module, ...]:
        """Snapshot the pipeline. Stable sorting preserves ties."""
        return tuple(sorted(self._modules.values(), key=lambda module: module.order))
