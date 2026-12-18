import argparse
import py_compile
import tomllib
from pathlib import Path

from .cfgmut import CfgMut
from .call_dispatch import CallDispatch
from .dead_branch import DeadBranch
from .loop_obfuscate import LoopObfuscate
from .modules import Registry
from .project import build
from .signature import Signature
from .state_machine import StateMachine


def main() -> None:
    """Resolve CLI and project options, then build the project."""
    parser = argparse.ArgumentParser(prog="pylockware")
    parser.add_argument("command", choices=["build"])
    parser.add_argument("source", nargs="?", type=Path)
    parser.add_argument("-o", "--output-dir", type=Path)
    parser.add_argument("--dead-branch", action="store_true",
                        help="Insert a dead branch at each module's bytecode entry")
    parser.add_argument("--cfgmut", action="store_true",
                        help="Obfuscate control flow in compiled code objects")
    parser.add_argument("--state-machine", action="store_true",
                        help="Flatten eligible function branches into state dispatchers")
    parser.add_argument("--loop-obfuscate", action="store_true",
                        help="Prevent decompilers from recognizing compiled loops")
    parser.add_argument("--call-dispatch", action="store_true",
                        help="Route module function calls through generated dispatch tables")
    args = parser.parse_args()
    try:
        config = Path("pyproject.toml")
        settings = {}
        if config.is_file():
            with config.open("rb") as stream:
                settings = tomllib.load(stream).get("tool", {}).get("pylockware", {})
        source = args.source or Path(settings.get("project_path", "."))
        output = args.output_dir or Path(settings.get("output_dir", "dist"))
        transforms = [Signature()]
        if args.dead_branch:
            transforms.append(DeadBranch())
        if args.cfgmut:
            transforms.append(CfgMut())
        if args.state_machine:
            transforms.append(StateMachine())
        if args.loop_obfuscate:
            transforms.append(LoopObfuscate())
        if args.call_dispatch:
            transforms.append(CallDispatch())
        registry = Registry(*transforms) if (
            args.dead_branch or args.cfgmut or args.state_machine
            or args.loop_obfuscate or args.call_dispatch
        ) else None
        count = build(source, output, registry=registry)
    except (OSError, ValueError, TypeError, py_compile.PyCompileError) as error:
        parser.error(str(error))
    print(f"Compiled {count} modules into {output}")


if __name__ == "__main__":
    main()
