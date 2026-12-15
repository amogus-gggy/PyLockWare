import py_compile
from pathlib import Path


def compile_module(source: Path, target: Path, relative: Path) -> None:
    py_compile.compile(
        str(source),
        cfile=str(target),
        dfile=relative.as_posix(),
        doraise=True,
        invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH,
    )
