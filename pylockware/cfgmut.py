# cfgmut.py — 3.12+
from __future__ import annotations
import dis, opcode, random
from dataclasses import dataclass
from types import CodeType
from api import BuildContext, Module

CACHES = getattr(opcode, "_inline_cache_entries", None) or dis._inline_cache_entries
JREL = set(dis.hasjrel)
PLAIN_FWD = {"JUMP_FORWARD"}
COND_FWD = {n for n in opcode.opmap if n.startswith("POP_JUMP_FORWARD_IF_")}
SKIP = {"CACHE", "EXTENDED_ARG"}


@dataclass
class Item:
    op: int
    arg: object = 0          # int | label str
    label: str | None = None
    ext: int = 0             # минимум EXTENDED_ARG
    unit: int = 0
    val: int = 0
    old: int = -1            # исходный byte offset, -1 = новый

    @property
    def caches(self): return CACHES[self.op]


def mk(name, arg=0, label=None, old=-1):
    return Item(opcode.opmap[name], arg, label, old=old)


def _rd(it):
    b = next(it); v = b & 63
    while b & 64:
        b = next(it); v = (v << 6) | (b & 63)
    return v


def _wr(v):
    g = [v & 63]; v >>= 6
    while v:
        g.append(v & 63); v >>= 6
    g.reverse()
    return bytes(x | (64 if i < len(g) - 1 else 0) for i, x in enumerate(g))


def _none_table(units):
    out = bytearray()
    while units > 0:
        n = min(units, 8); out.append(0x80 | (15 << 3) | (n - 1)); units -= n
    return bytes(out)


def parse(code):
    items = []
    for i in dis.get_instructions(code):
        if i.opname in SKIP:
            continue
        arg = f"L{i.argval}" if i.opcode in JREL else (i.arg or 0)
        items.append(Item(i.opcode, arg, f"L{i.offset}", old=i.offset))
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
                if v <= 0:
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
    first_new = next((it.unit for it in items if it.old < 0), units)
    m[len(code.co_code) // 2] = first_new
    ins = {i.offset // 2 for i in dis.get_instructions(code) if i.opname not in SKIP}
    it, tbl = iter(code.co_exceptiontable), bytearray()
    try:
        while True:
            s = _rd(it); ln = _rd(it); t = _rd(it); dl = _rd(it)
            if not (s in m and s + ln in m and t in ins):
                raise ValueError(f"exc entry не мапится: {s},{s+ln},{t}")
            tbl += _wr(m[s]) + _wr(m[s + ln] - m[s]) + _wr(m[t]) + _wr(dl)
    except StopIteration:
        pass
    return code.replace(co_code=emit(items, units), co_exceptiontable=bytes(tbl),
                        co_linetable=_none_table(units), co_stacksize=code.co_stacksize + 8)


class CfgObfuscate(Module):
    order = 50

    def __init__(self, seed=0, pad=0.3, bogus=0.25, tramp=0.5):
        self.seed, self.pad, self.bogus, self.tramp = seed, pad, bogus, tramp

    def transform(self, code, relative, context):
        rng = random.Random(f"{self.seed}:{relative}")

        def one(c):
            items = parse(c)
            if not items:
                return c
            tail, n = [], 0
            for it in items:
                if it.old == 0:                      # RESUME не трогаем
                    continue
                if rng.random() < self.pad:
                    it.ext = max(it.ext, rng.randint(1, 4))
                if it.op in JREL and opcode.opname[it.op] in PLAIN_FWD | COND_FWD \
                        and rng.random() < self.tramp:
                    lbl = f"T{n}"; n += 1
                    tail.append(mk(opcode.opname[it.op], it.arg, lbl))
                    it.arg = lbl
                if rng.random() < self.bogus:
                    dead = f"D{n}"; n += 1
                    it_new = [mk("LOAD_CONST", 0), mk("LOAD_CONST", 0), mk("IS_OP", 0),
                              mk("POP_JUMP_FORWARD_IF_FALSE", dead)]
                    tail += [mk("LOAD_CONST", 0), mk("POP_TOP"),
                             mk("LOAD_CONST", 0), mk("RETURN_VALUE")]
                    tail[0 - len(tail)].label = dead
                    items[items.index(it):items.index(it)] = it_new
            items += tail
            return rebuild(c, items, assemble(items))

        def walk(c):
            consts = tuple(walk(x) if isinstance(x, CodeType) else x for x in c.co_consts)
            if consts != c.co_consts:
                c = c.replace(co_consts=consts)
            return one(c)
        return walk(code)
