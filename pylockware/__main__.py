import argparse
import py_compile
import tomllib
from pathlib import Path

from .project import build


def main() -> None:
    """Resolve CLI and project options, then run the default pipeline."""
    parser = argparse.ArgumentParser(prog="pylockware")
    parser.add_argument("command", choices=["build"])
    parser.add_argument("source", nargs="?", type=Path)
    parser.add_argument("-o", "--output-dir", type=Path)
    args = parser.parse_args()
    try:
        config = Path("pyproject.toml")
        settings = {}
        if config.is_file():
            with config.open("rb") as stream:
                settings = tomllib.load(stream).get("tool", {}).get("pylockware", {})
        source = args.source or Path(settings.get("project_path", "."))
        output = args.output_dir or Path(settings.get("output_dir", "dist"))
        count = build(source, output)
    except (OSError, ValueError, TypeError, py_compile.PyCompileError) as error:
        parser.error(str(error))
    print(f"Compiled {count} modules into {output}")


if __name__ == "__main__":
    main()
