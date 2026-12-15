from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory

from .compiler import compile_module
from .modules import BuildContext, Registry
from .signature import Signature

SKIP = {".git", ".hg", ".svn", ".venv", "venv", "__pycache__", ".idea", ".pytest_cache"}


def build(source: Path, output: Path, *, registry: Registry | None = None) -> int:
    """Build into a new directory and return the number of Python files.

    An explicit registry replaces the default signature pipeline.
    """
    source, output = source.resolve(), output.resolve()
    if not source.is_dir():
        raise NotADirectoryError(source)
    if output.exists():
        raise FileExistsError(f"Choose a new output directory: {output}")

    output.parent.mkdir(parents=True, exist_ok=True)
    context = BuildContext(source, output)
    modules = (Registry(Signature()) if registry is None else registry).ordered()
    count = 0
    with TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp)
        for module in modules:
            module.start(context)
        # Stable traversal makes cross-file state reproducible.
        for root, dirs, files in source.walk(on_error=_raise):
            dirs[:] = sorted(d for d in dirs if d not in SKIP and root / d != stage)
            for name in sorted(files):
                path = root / name
                if path.is_symlink() or path.suffix in {".pyc", ".pyo"} or name.startswith(".env"):
                    continue
                relative = path.relative_to(source)
                target = stage / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                if path.suffix == ".py":
                    compile_module(path, target.with_suffix(".pyc"), relative, context, modules)
                    count += 1
                elif path.is_file():
                    copy2(path, target)
        if not count:
            raise ValueError(f"No Python modules in {source}")
        # A failed hook leaves no partially published project.
        for module in modules:
            module.finish(context)
        stage.rename(output)
    return count


def _raise(error: OSError) -> None:
    """Propagate directory traversal failures instead of skipping files."""
    raise error
