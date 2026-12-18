"""cfgmut.py — CPython 3.12+

Проходы:
  pad   — лишний EXTENDED_ARG (дешёвый шум).
  tramp — трамплины на прямых переходах.
  state — скрытая local s, цепочка s=(a*s+c)&M и стражи (s&mask)^expect==0.
          Траектория s известна статически -> стражи всегда проходят, но
          удаление любого звена ломает все последующие (уход в dead-блок).
          Прямые переходы получают трамплин-компенсацию пропущенных звеньев.

state включается только если: нет co_exceptiontable, нет cellvars/freevars,
нет backward-переходов, только JUMP_FORWARD/POP_JUMP_IF_*, нет locals()/exec/…
Иначе — только pad/tramp. Это raising-cost: partial-evaluator всё ещё сворачивает
цепочку, но pattern-matcher/LLM её не снимает, не сломав логику.
"""
from __future__ import annotations
import dis, opcode, random
from dataclasses import dataclass
from types import CodeType
from bytecode import ConcreteBytecode
from bytecode.instr import InstrLocation
from .modules import Module

_raw_caches = getattr(opcode, "_inline_cache_entries", None)
if _raw_caches is None:
    _raw_caches = getattr(dis, "_inline_cache_entries", {})

def _ncache(op):
    if isinstance(_raw_caches, dict):
        return _raw_caches.get(op, 0)
    try:
        return _raw_caches[op]
    except (IndexError, TypeError):
        return 0

JREL = set(dis.hasjrel)
PLAIN_FWD = {"JUMP_FORWARD"}
COND_FWD = {n for n in opcode.opmap
            if n.startswith(("POP_JUMP_FORWARD_IF_", "POP_JUMP_IF_"))}
SIMPLE_FWD = PLAIN_FWD | COND_FWD
POP_JUMP_TRUE = ("POP_JUMP_FORWARD_IF_TRUE"
                 if "POP_JUMP_FORWARD_IF_TRUE" in opcode.opmap else "POP_JUMP_IF_TRUE")
NO_LOCATION = InstrLocation(None, None, None, None)
MASK64 = (1 << 64) - 1
_NB = {sym: i for i, (_, sym) in enumerate(getattr(opcode, "_nb_ops", []))}
if not _NB:
    _NB = {"+": 0, "&": 1, "*": 5, "^": 12}
_BAD_NAMES = {"locals", "vars", "exec", "eval", "_getframe", "f_locals"}


@dataclass
class Item:
    op: int
    arg: object = 0          # int | label str
    label: str | None = None
    ext: int = 0
    unit: int = 0
    val: int = 0
    old: int = -1
    location: InstrLocation = NO_LOCATION

    @property
    def caches(self):
        return _ncache(self.op)


def mk(name, arg=0, label=None, old=-1):
    return Item(opcode.opmap[name], arg, label, old=old)


def _rd(it):
    b = next(it); v = b & 63
    while b & 64:
        b = next(it); v = (v << 6) | (b & 63)
    return v


def _wr(v, start=False):
    g = [v & 63]; v >>= 6
    while v:
        g.append(v & 63); v >>= 6
    g.reverse()
    out = [x | (64 if i < len(g) - 1 else 0) for i, x in enumerate(g)]
    if start:
        out[0] |= 0x80
    return bytes(out)


def _line_table(code, items):
    locations = (
        (2 * it.unit, 2 * (it.ext + 1 + it.caches), code.co_firstlineno, it.location)
        for it in items
    )
    return ConcreteBytecode()._assemble_locations(code.co_firstlineno, locations)


def parse(code):
    items = []
    start = None
    for i in dis.get_instructions(code):
        if i.opname == "CACHE":
            continue
        if start is None:
            start = i.offset
        if i.opname == "EXTENDED_ARG":
            continue
        arg = f"L{i.argval}" if i.opcode in JREL else (i.arg or 0)
        location = InstrLocation(*i.positions) if i.positions else NO_LOCATION
        items.append(Item(i.opcode, arg, f"L{start}", old=start, location=location))
        start = None
    return items


def assemble(items):
    labels = {it.label: k for k, it in enumerate(items) if it.label}
    for _ in range(64):
        u = 0
        for it in items:
            it.unit = u; u += it.ext + 1 + it.caches
        grew = False
        for it in items:
            if it.op in JREL:
                t = items[labels[it.arg]]
                base = it.unit + it.ext + 1 + it.caches
                d = t.unit - base
                back = "BACKWARD" in opcode.opname[it.op]
                v = -d if back else d
                if v < 0:
                    raise ValueError(f"jump direction flipped @ {it.label}")
            else:
                v = it.arg
            it.val = v
            need = max(0, (v.bit_length() + 7) // 8 - 1)
            if need > it.ext:
                it.ext = need; grew = True
        if not grew:
            return u
    raise ValueError("layout did not converge")


def emit(items, units):
    out = bytearray()
    for it in items:
        for k in range(it.ext, 0, -1):
            out += bytes((opcode.EXTENDED_ARG, (it.val >> (8 * k)) & 0xFF))
        out += bytes((it.op, it.val & 0xFF))
        out += b"\x00\x00" * it.caches
    assert len(out) == units * 2
    return bytes(out)


def _max_stack(items):
    depth = mx = 0
    for it in items:
        arg = it.arg if (it.op in opcode.hasarg and isinstance(it.arg, int)) else None
        try:
            eff = dis.stack_effect(it.op, arg)
        except Exception:
            eff = 0
        depth += eff
        mx = max(mx, depth)
        depth = max(depth, 0)
    return mx


def rebuild(code, items, units, consts=None, varnames=None):
    m = {it.old // 2: it.unit for it in items if it.old >= 0}
    m[len(code.co_code) // 2] = units
    it, tbl = iter(code.co_exceptiontable), bytearray()
    try:
        while True:
            s = _rd(it); ln = _rd(it); t = _rd(it); dl = _rd(it)
            if not (s in m and s + ln in m and t in m and t < len(code.co_code) // 2):
                raise ValueError(f"exc entry не мапится: {s},{s + ln},{t}")
            tbl += (_wr(m[s], start=True) + _wr(m[s + ln] - m[s])
                    + _wr(m[t]) + _wr(dl))
    except StopIteration:
        pass
    kw = dict(co_code=emit(items, units), co_exceptiontable=bytes(tbl),
              co_linetable=_line_table(code, items),
              co_stacksize=max(code.co_stacksize, _max_stack(items)))
    if consts is not None:
        kw["co_consts"] = tuple(consts)
    if varnames is not None:
        kw["co_varnames"] = tuple(varnames)
        kw["co_nlocals"] = len(varnames)
    return code.replace(**kw)


def _affine_items(A, C, si, const):
    if A == 1 and C == 0:
        return []
    return [mk("LOAD_FAST", si), mk("LOAD_CONST", const(A)), mk("BINARY_OP", _NB["*"]),
            mk("LOAD_CONST", const(C)), mk("BINARY_OP", _NB["+"]),
            mk("LOAD_CONST", const(MASK64)), mk("BINARY_OP", _NB["&"]),
            mk("STORE_FAST", si)]


def _compose(guards, src, tgt):
    A, C = 1, 0
    for gidx, a, c in guards:
        if src < gidx < tgt:
            A = (A * a) & MASK64
            C = (C * a + c) & MASK64
    return A, C


class CfgMut(Module):
    order = 50

    def __init__(self, seed=0, pad=0.3, bogus=0.25, tramp=0.5):
        for name, value in (("pad", pad), ("bogus", bogus), ("tramp", tramp)):
            if not isinstance(value, (int, float)) or not 0 <= value <= 1:
                raise ValueError(f"{name} must be a probability between 0 and 1")
        self.seed, self.pad, self.bogus, self.tramp = seed, pad, bogus, tramp

    def transform(self, code, relative, context):
        rng = random.Random(f"{self.seed}:{relative}")
        opmap, opname = opcode.opmap, opcode.opname

        def one(c):
            items = parse(c)
            if not items:
                return c
            resume = next((i for i, it in enumerate(items)
                           if opname[it.op] == "RESUME"), -1)
            state = (
                resume >= 0
                and not c.co_exceptiontable
                and not c.co_cellvars and not c.co_freevars
                and not (set(c.co_names) & _BAD_NAMES)
                and not any("BACKWARD" in opname[it.op] for it in items if it.op in JREL)
                and all(opname[it.op] in SIMPLE_FWD for it in items if it.op in JREL)
            )

            consts = list(c.co_consts)
            cmap = {}

            def const(v):
                key = (type(v), v)
                if key in cmap:
                    return cmap[key]
                for i, x in enumerate(consts):
                    if type(x) is type(v) and x == v:
                        cmap[key] = i
                        return i
                consts.append(v)
                cmap[key] = i = len(consts) - 1
                return i

            if state:
                si = len(c.co_varnames)
                name = "_cfg_s"
                while name in c.co_varnames:
                    name += "_"
                varnames = list(c.co_varnames) + [name]
                traj = rng.getrandbits(64)
                s0 = traj
            else:
                si, varnames, traj, s0 = 0, None, 0, 0

            targets = {it.arg for it in items if it.op in JREL}
            transformed, trampolines, dead, guards, n = [], {}, [], [], 0

            def emit_new(seq, loc):
                for x in seq:
                    x.location = loc
                    transformed.append(x)

            for index, it in enumerate(items):
                if it.label in trampolines:
                    # The normal fallthrough path must skip the out-of-line
                    # trampolines inserted at this target. Explicit branches
                    # enter their own labeled trampoline and jump back here.
                    bypass = mk("JUMP_FORWARD", it.label)
                    emit_new([bypass], it.location)
                    tgt_idx = len(transformed)
                    for entry in trampolines.pop(it.label):
                        seq = (_affine_items(*_compose(guards, entry["src"], tgt_idx),
                                             si, const) if state else [])
                        if seq:
                            # The incoming branch must enter before the state
                            # compensation, not at the final trampoline jump.
                            seq[0].label = entry["jump"].label
                            entry["jump"].label = None
                        seq.append(entry["jump"])
                        emit_new(seq, it.location)

                if index <= resume or it.op == opmap["RESUME"]:
                    transformed.append(it)
                    if state and index == resume:
                        emit_new([mk("LOAD_CONST", const(s0)), mk("STORE_FAST", si)],
                                 it.location)
                    continue

                if it.op in opcode.hasarg and rng.random() < self.pad:
                    it.ext = max(it.ext, rng.randint(1, 3))

                is_fwd = it.op in JREL and opname[it.op] in SIMPLE_FWD
                if is_fwd and (state or rng.random() < self.tramp):
                    lbl = f"T{n}"; n += 1
                    jump = mk("JUMP_FORWARD", it.arg, lbl)
                    trampolines.setdefault(it.arg, []).append(
                        {"jump": jump, "src": len(transformed)})
                    it.arg = lbl

                if state and it.label not in targets and rng.random() < self.bogus:
                    a = rng.getrandbits(64) | 1
                    cc = rng.getrandbits(64)
                    traj = (a * traj + cc) & MASK64
                    mask = rng.getrandbits(64) | 1
                    expect = traj & mask
                    dl = f"D{n}"; n += 1
                    gidx = len(transformed)
                    emit_new([
                        mk("LOAD_FAST", si), mk("LOAD_CONST", const(a)),
                        mk("BINARY_OP", _NB["*"]),
                        mk("LOAD_CONST", const(cc)), mk("BINARY_OP", _NB["+"]),
                        mk("LOAD_CONST", const(MASK64)), mk("BINARY_OP", _NB["&"]),
                        mk("STORE_FAST", si),
                        mk("LOAD_FAST", si), mk("LOAD_CONST", const(mask)),
                        mk("BINARY_OP", _NB["&"]),
                        mk("LOAD_CONST", const(expect)), mk("BINARY_OP", _NB["^"]),
                        mk(POP_JUMP_TRUE, dl),
                    ], it.location)
                    guards.append((gidx, a, cc))
                    db = [mk("LOAD_CONST", const(None)), mk("RETURN_VALUE")]
                    db[0].label = dl
                    dead.append(db)

                transformed.append(it)

            for entries in trampolines.values():
                for e in entries:
                    transformed.append(e["jump"])
            for db in dead:
                transformed.extend(db)

            return rebuild(c, transformed, assemble(transformed),
                           consts=consts if state else None,
                           varnames=varnames if state else None)

        def walk(c):
            consts = tuple(walk(x) if isinstance(x, CodeType) else x for x in c.co_consts)
            if consts != c.co_consts:
                c = c.replace(co_consts=consts)
            return one(c)

        return walk(code)


CfgObfuscate = CfgMut
