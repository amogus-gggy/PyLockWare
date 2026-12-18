"""Flatten eligible if statements into a seeded state dispatcher."""

from __future__ import annotations

import ast
import random
from pathlib import Path
from types import CodeType

from .modules import BuildContext, Module


_INTROSPECTION_NAMES = {
    "locals", "vars", "globals", "exec", "eval", "_getframe",
    "currentframe", "f_locals", "f_lineno", "f_lasti", "f_trace",
    "f_code", "settrace", "setprofile",
}


class _FlattenIfs(ast.NodeTransformer):
    def __init__(self, rng: random.Random, probability: float, junk_states: int):
        self.rng = rng
        self.probability = probability
        self.junk_states = junk_states
        self.used_names: list[set[str] | None] = []
        self.changed = False

    @staticmethod
    def _names(node: ast.AST) -> set[str]:
        names: set[str] = set()
        for item in ast.walk(node):
            if isinstance(item, ast.Name):
                names.add(item.id)
            elif isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                names.add(item.name)
            elif isinstance(item, ast.arg):
                names.add(item.arg)
        return names

    @staticmethod
    def _uses_introspection(node: ast.AST) -> bool:
        return any(
            (isinstance(item, ast.Name) and item.id in _INTROSPECTION_NAMES)
            or (isinstance(item, ast.Attribute) and item.attr in _INTROSPECTION_NAMES)
            for item in ast.walk(node)
        )

    @staticmethod
    def _has_loop_transfer(statements: list[ast.stmt]) -> bool:
        for statement in statements:
            for item in ast.walk(statement):
                if item is not statement and isinstance(
                    item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)
                ):
                    continue
                if isinstance(item, (ast.Break, ast.Continue)):
                    return True
        return False

    def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.AST:
        return self._visit_function(node)

    def visit_AsyncFunctionDef(self, node: ast.AsyncFunctionDef) -> ast.AST:
        return self._visit_function(node)

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef) -> ast.AST:
        blocked = self._uses_introspection(node)
        parent = self.used_names[-1] if self.used_names else None
        scope_names = self._names(node)
        self.used_names.append(None if blocked else scope_names)
        node = self.generic_visit(node)
        self.used_names.pop()
        if parent is not None:
            parent.update(scope_names)
        return node

    def visit_ClassDef(self, node: ast.ClassDef) -> ast.AST:
        # Class bodies have their own namespace; methods are handled separately.
        self.used_names.append(None)
        node = self.generic_visit(node)
        self.used_names.pop()
        return node

    def visit_If(self, node: ast.If) -> ast.AST | list[ast.stmt]:
        node = self.generic_visit(node)
        if (not self.used_names or self.used_names[-1] is None
                or self.rng.random() >= self.probability
                or self._has_loop_transfer(node.body + node.orelse)):
            return node

        used = self.used_names[-1]
        assert used is not None
        state_name = self._fresh_name(used)
        false_state = self.rng.randrange(1 << 20, 1 << 25)
        stride = self.rng.randrange(17, 1 << 12, 2)
        true_state = false_state + stride
        exit_state = self.rng.randrange(1 << 25, 1 << 26)
        mask = (1 << 27) - 1
        while exit_state in {false_state, true_state}:
            exit_state = self.rng.randrange(1 << 25, 1 << 26)

        state = ast.Name(id=state_name, ctx=ast.Load())

        def branch(state_id: int, body: list[ast.stmt]) -> ast.If:
            return ast.If(
                test=ast.Compare(
                    left=ast.Name(id=state_name, ctx=ast.Load()),
                    ops=[ast.Eq()], comparators=[ast.Constant(state_id)],
                ),
                body=[self._assign(state_name, ast.Constant(exit_state)), *body],
                orelse=[],
            )

        dispatcher = branch(false_state, node.orelse or [ast.Pass()])
        dispatcher.orelse = [branch(true_state, node.body)]

        junk_ids: set[int] = set()
        for _ in range(self.junk_states):
            junk_state = self.rng.randrange(1 << 20, 1 << 25)
            while junk_state in junk_ids or junk_state in {false_state, true_state}:
                junk_state = self.rng.randrange(1 << 20, 1 << 25)
            junk_ids.add(junk_state)
            junk = branch(
                junk_state,
                [ast.Expr(value=ast.BinOp(
                    left=ast.Constant(self.rng.randrange(10_000, 1_000_000)),
                    op=ast.BitXor(),
                    right=ast.Constant(self.rng.randrange(10_000, 1_000_000)),
                ))],
            )
            tail = dispatcher
            while tail.orelse and isinstance(tail.orelse[0], ast.If):
                tail = tail.orelse[0]
            tail.orelse = [junk]
        tail = dispatcher
        while tail.orelse and isinstance(tail.orelse[0], ast.If):
            tail = tail.orelse[0]
        tail.orelse = [self._assign(state_name, ast.Constant(exit_state))]

        # The test is evaluated once. Its truth value selects a randomized state;
        # the dispatcher executes one original branch and exits the synthetic loop.
        truth = ast.UnaryOp(op=ast.Not(), operand=ast.UnaryOp(
            op=ast.Not(), operand=node.test,
        ))
        state_value = ast.BinOp(
            left=ast.BinOp(left=truth, op=ast.Mult(), right=ast.Constant(stride)),
            op=ast.Add(), right=ast.Constant(false_state),
        )
        state_value = ast.BinOp(
            left=state_value, op=ast.BitAnd(), right=ast.Constant(mask),
        )
        setup = self._assign(state_name, state_value)
        loop = ast.While(
            test=ast.Compare(left=state, ops=[ast.NotEq()],
                             comparators=[ast.Constant(exit_state)]),
            body=[dispatcher], orelse=[],
        )
        self.changed = True
        return [ast.copy_location(setup, node), ast.copy_location(loop, node)]

    def _fresh_name(self, used: set[str]) -> str:
        while True:
            name = f"_sm_{self.rng.getrandbits(48):012x}"
            if name not in used:
                used.add(name)
                return name

    @staticmethod
    def _assign(name: str, value: ast.expr) -> ast.Assign:
        return ast.Assign(targets=[ast.Name(id=name, ctx=ast.Store())], value=value)


class StateMachine(Module):
    """Turn selected function ``if`` statements into randomized dispatch loops.

    The source pass deliberately skips functions that inspect their local or
    global namespace and branches containing ``break`` or ``continue``.
    """

    order = 15

    def __init__(self, seed: int = 0, probability: float = 1.0, junk_states: int = 2):
        if not isinstance(seed, int):
            raise ValueError("seed must be an integer")
        if not isinstance(probability, (int, float)) or not 0 <= probability <= 1:
            raise ValueError("probability must be between 0 and 1")
        if not isinstance(junk_states, int) or not 0 <= junk_states <= 32:
            raise ValueError("junk_states must be an integer between 0 and 32")
        self.seed = seed
        self.probability = float(probability)
        self.junk_states = junk_states

    def transform_source(self, source: bytes, relative: Path,
                         context: BuildContext) -> bytes:
        tree = ast.parse(source, filename=relative.as_posix(), type_comments=True)
        if any(
            (isinstance(item, ast.Name) and item.id in {"settrace", "setprofile"})
            or (isinstance(item, ast.Attribute) and item.attr in {"settrace", "setprofile"})
            for item in ast.walk(tree)
        ):
            return source
        rng = random.Random(f"{self.seed}:{relative.as_posix()}")
        transformer = _FlattenIfs(rng, self.probability, self.junk_states)
        tree = transformer.visit(tree)
        if not transformer.changed:
            return source
        ast.fix_missing_locations(tree)
        return ast.unparse(tree).encode("utf-8")

    def transform(self, code: CodeType, relative: Path, context: BuildContext) -> CodeType:
        return code
