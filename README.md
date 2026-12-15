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
