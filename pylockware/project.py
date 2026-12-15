from pathlib import Path
from shutil import copy2
from tempfile import TemporaryDirectory

from .compiler import compile_module

SKIP = {".git", ".hg", ".svn", ".venv", "venv", "__pycache__", ".idea", ".pytest_cache"}


def build(source: Path, output: Path) -> int:
    source, output = source.resolve(), output.resolve()
    if not source.is_dir():
        raise NotADirectoryError(source)
    if output.exists():
        raise FileExistsError(f"Choose a new output directory: {output}")

    output.parent.mkdir(parents=True, exist_ok=True)
    count = 0
    with TemporaryDirectory(dir=output.parent) as temp:
        stage = Path(temp)
        for root, dirs, files in source.walk(on_error=_raise):
            dirs[:] = [d for d in dirs if d not in SKIP and root / d != stage]
            for name in files:
                path = root / name
                if path.is_symlink() or path.suffix in {".pyc", ".pyo"} or name.startswith(".env"):
                    continue
                relative = path.relative_to(source)
                target = stage / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                if path.suffix == ".py":
                    compile_module(path, target.with_suffix(".pyc"), relative)
                    count += 1
                elif path.is_file():
                    copy2(path, target)
        if not count:
            raise ValueError(f"No Python modules in {source}")
        stage.rename(output)
    return count


def _raise(error: OSError) -> None:
    raise error
