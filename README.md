# PyLockWare v3 alpha

Compile a Python project to standard CPython bytecode. Requires CPython 3.12+
and supports free-threaded builds. Build with the interpreter you will run.
Bytecode is version-specific and does not provide source confidentiality.

Install with `python -m pip install .`. For a project containing
`src/main.py` and its packages, run

```sh
pylockware build src -o dist
python dist/main.pyc
```

For a package with a __main__.py file, run `python -m package_name` inside dist.
Install third-party dependencies separately.

With no options, `python -m pylockware build` reads these defaults from the
current directory's pyproject.toml. CLI arguments override them.

```toml
[tool.pylockware]
project_path = "."
output_dir = "dist"
```

Use a new output directory for each build. The builder preserves relative
paths and copies other files as resources. Use a dedicated source tree and
review copied files before distribution. Symlinks, .env* files, stale bytecode
and common cache, VCS and virtual environment directories are skipped.
The v2 transformations, GUI and executable packaging have been removed.

Python API: `pylockware.build(Path("src"), Path("dist"))` returns the module count.
Run tests with `python -m unittest`.

## Module API

Each source file is compiled once. Extensions receive its top-level
`types.CodeType` and return a code object for the next extension. Nested
functions are not visited separately. Existing AST extensions must be
ported to this API. The builder uses the `bytecode` package for assembly.
Generated projects do not require it.

By default both the CLI and Python API run [Signature](pylockware/signature.py).
It inserts `__pylockware__ = "obfuscated by pylockware v3"` into each module
at bytecode entry, preserving docstrings and future imports. It skips modules that already store
that name at module level. This is a label only. Input files remain unchanged.

Use `pylockware build src -o dist --dead-branch` to add a conditional jump
to an unreachable `NOP` at each module's bytecode entry. The condition is
always false. In the Python API, enable it with `Registry(Signature(), DeadBranch())`,
importing `DeadBranch` from `pylockware`.

Use `pylockware build src -o dist --cfgmut` to add seeded control-flow
obfuscation to each code object, including nested functions and comprehensions.
It adds deterministic jump trampolines, unreachable branches, and extended
arguments. In the Python API, enable it with `Registry(Signature(), CfgMut())`,
importing `CfgMut` from `pylockware`. Its `seed`, `pad`, `bogus`, and `tramp`
options control repeatability and the frequency of each change.

Use `pylockware build src -o dist --state-machine` to flatten eligible
function-level `if` statements into randomized state dispatch loops. In the
Python API, enable it with `Registry(Signature(), StateMachine())`, importing
`StateMachine` from `pylockware`. Its `seed`, `probability`, and `junk_states`
options control repeatability, coverage, and unreachable dispatcher cases.
Functions that inspect their namespaces and branches containing `break` or
`continue` are left unchanged to preserve their behavior.

Use `pylockware build src -o dist --loop-obfuscate` to apply the bytecode
loop transform to modules and nested code objects. A standalone `await` or
`yield from` does not count as a loop. The transform preserves local slots, including
ones reserved by optimized-away assignments. Nested objects are processed
independently. Objects with 255 or more names use a valid unreachable
`NOP` branch and remain disassemblable with this extension alone. Smaller
objects retain the legacy invalid operand, which can break `dis` and
`inspect`. In the Python API, import
`LoopObfuscate` from `pylockware` and use `Registry(Signature(), LoopObfuscate())`.

Use `pylockware build src -o dist --call-dispatch` to route direct calls by name
to functions defined in the same module through a shared resolver. The resolver
returns the current callable before argument evaluation. Calls can originate in
module code, function bodies or class bodies. Attribute calls and calls through
local variables are outside this transform's scope.

The resolver and call-site changes are assembled directly from CPython instructions.
In the Python API, enable it with `Registry(Signature(), CallDispatch())` and set
`hops` to an integer from 1 to 8 to choose the number of table lookups.

Pass a registry to replace the defaults. An empty `Registry()` disables all
extensions. The following example includes the signature and reports how
many files were processed.

```python
from types import CodeType
from pathlib import Path
from pylockware import BuildContext, Module, Registry, Signature, build


class CountFiles(Module):
    order = 20  # Signature runs at 10.

    def start(self, context: BuildContext) -> None:
        context.state["CountFiles.paths"] = []

    def transform(self, code: CodeType, relative: Path, context: BuildContext) -> CodeType:
        context.state["CountFiles.paths"].append(relative)
        return code

    def finish(self, context: BuildContext) -> None:
        print(len(context.state["CountFiles.paths"]), "files compiled")


registry = Registry(Signature())
registry.register(CountFiles())
build(Path("src"), Path("dist"), registry=registry)
```

- Each build snapshots the registry and creates a fresh BuildContext.
  Its source and output are absolute paths. Store per-build data in state,
  since module instances can be reused across builds.
- Extensions can reserve a neutral identifier with `context.names.allocate(code)`.
  The generator uses one sequence across the build, checks existing identifiers
  in the module and its nested code objects, and keeps each allocation reserved.
- Names default to class names. Override the name property to register
  multiple instances. Duplicate names raise ValueError.
- Each phase runs in ascending order, preserving registration order for ties.
  All start hooks run once, then each Python file passes through all transforms
  in sequence. Each transform returns a CodeType for the next one.
- All finish hooks run once after successful compilation. The output directory
  is published only after they succeed. Exceptions abort the build and discard
  staged files. Only register trusted code.
