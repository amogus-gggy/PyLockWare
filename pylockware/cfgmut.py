# cfgmut.py — 3.12+
from __future__ import annotations
import dis, opcode, random
from dataclasses import dataclass
from types import CodeType
from bytecode import ConcreteBytecode
from bytecode.instr import InstrLocation
from .modules import Module

CACHES = getattr(opcode, "_inline_cache_entries", None) or dis._inline_cache_entries
JREL = set(dis.hasjrel)
PLAIN_FWD = {"JUMP_FORWARD"}
COND_FWD = {n for n in opcode.opmap
            if n.startswith(("POP_JUMP_FORWARD_IF_", "POP_JUMP_IF_"))}
POP_JUMP_FALSE = ("POP_JUMP_FORWARD_IF_FALSE" if "POP_JUMP_FORWARD_IF_FALSE" in opcode.opmap
                  else "POP_JUMP_IF_FALSE")
NO_LOCATION = InstrLocation(None, None, None, None)


@dataclass
class Item:
    op: int
    arg: object = 0          # int | label str
    label: str | None = None
    ext: int = 0             # минимум EXTENDED_ARG
    unit: int = 0
    val: int = 0
    old: int = -1            # исходный byte offset, -1 = новый

    location: InstrLocation = NO_LOCATION

    @property
    def caches(self): return CACHES[self.op]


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
    # The bytecode encoder takes sizes in bytes, including prefixes and caches.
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
        # Branches and exception boundaries refer to the first prefix.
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


def rebuild(code, items, units):
    m = {it.old // 2: it.unit for it in items if it.old >= 0}
    m[len(code.co_code) // 2] = units
    it, tbl = iter(code.co_exceptiontable), bytearray()
    try:
        while True:
            s = _rd(it); ln = _rd(it); t = _rd(it); dl = _rd(it)
            if not (s in m and s + ln in m and t in m and t < len(code.co_code) // 2):
                raise ValueError(f"exc entry не мапится: {s},{s+ln},{t}")
            tbl += (_wr(m[s], start=True) + _wr(m[s + ln] - m[s])
                    + _wr(m[t]) + _wr(dl))
    except StopIteration:
        pass
    return code.replace(co_code=emit(items, units), co_exceptiontable=bytes(tbl),
                        co_linetable=_line_table(code, items), co_stacksize=code.co_stacksize + 8)


class CfgMut(Module):
    order = 50

    def __init__(self, seed=0, pad=0.3, bogus=0.25, tramp=0.5):
        for name, value in (("pad", pad), ("bogus", bogus), ("tramp", tramp)):
            if not isinstance(value, (int, float)) or not 0 <= value <= 1:
                raise ValueError(f"{name} must be a probability between 0 and 1")
        self.seed, self.pad, self.bogus, self.tramp = seed, pad, bogus, tramp

    def transform(self, code, relative, context):
        rng = random.Random(f"{self.seed}:{relative}")

        def one(c):
            items = parse(c)
            if not items:
                return c
            resume = next((i for i, it in enumerate(items)
                           if opcode.opname[it.op] == "RESUME"), -1)
            transformed, trampolines, n = [], {}, 0
            for index, it in enumerate(items):
                if it.label in trampolines:
                    for jump in trampolines.pop(it.label):
                        jump.location = it.location
                        transformed.append(jump)
                # CPython looks immediately after YIELD_VALUE for RESUME
                # when forwarding throw() and close() to a subgenerator.
                if index <= resume or it.op == opcode.opmap["RESUME"]:
                    transformed.append(it)
                    continue
                if it.op in opcode.hasarg and rng.random() < self.pad:
                    it.ext = max(it.ext, rng.randint(1, 3))
                if it.op in JREL and opcode.opname[it.op] in PLAIN_FWD | COND_FWD \
                        and rng.random() < self.tramp:
                    lbl = f"T{n}"; n += 1
                    trampolines.setdefault(it.arg, []).append(
                        mk("JUMP_FORWARD", it.arg, lbl)
                    )
                    it.arg = lbl
                if c.co_consts and rng.random() < self.bogus:
                    dead = f"D{n}"; n += 1
                    it_new = [mk("LOAD_CONST", 0), mk("LOAD_CONST", 0), mk("IS_OP", 0),
                              mk(POP_JUMP_FALSE, dead)]
                    # Location gaps would emit duplicate sys.settrace line events.
                    for guard in it_new:
                        guard.location = it.location
                    transformed += it_new
                    exit_block = [mk("LOAD_CONST", 0), mk("POP_TOP"),
                                  mk("LOAD_CONST", 0), mk("RETURN_VALUE")]
                    exit_block[0].label = dead
                    # The constant-true condition leaves this block unreachable.
                    trampolines.setdefault(None, []).extend(exit_block)
                transformed.append(it)
            for block in trampolines.values():
                transformed.extend(block)
            items = transformed
            return rebuild(c, items, assemble(items))

        def walk(c):
            consts = tuple(walk(x) if isinstance(x, CodeType) else x for x in c.co_consts)
            if consts != c.co_consts:
                c = c.replace(co_consts=consts)
            return one(c)
        return walk(code)


# Keep the descriptive spelling available for callers that prefer it.
CfgObfuscate = CfgMut
