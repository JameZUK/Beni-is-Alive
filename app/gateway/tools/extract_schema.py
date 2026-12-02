#!/usr/bin/env python3
"""extract_schema.py - rebuild the md.protocol.* protobuf schema registry from the Mondo app's
Dart AOT snapshot (static only; no device, no network).

Inputs (read-only):
  re_work/artifacts/apk/libapp.so           Dart AOT code (arm64)
  re_work/artifacts/blutter_out/pp.txt      blutter object-pool dump
  re_work/secure4/native/op_catalog.txt     native op table (topic, dir, kind, reply, timeout)
  docs/zenoh_keyexprs_live.txt              key expressions Beni declared on a live session
Output:
  app/gateway/beni/schema/registry.json

Method (details in docs/schema_extraction.md):
  * Every generated message class has a lazily-built `static final BuilderInfo _i`. Its builder
    function allocates a BuilderInfo, calls the constructor with (name, createEmptyInstance closure,
    package: PackageName("md.protocol.<pkg>")) and then calls one BuilderInfo add-method per field.
  * Builders = functions that load one of the md.protocol.* PackageName pool objects. The call that
    receives that object on its outgoing stack is the constructor.
  * A builder is straight-line code; a tiny symbolic simulator tracks registers (pool loads,
    immediates, frame locals) and outgoing stack slots and records every call with its arguments.
  * Field-adding methods take (typeArgs, this, tag, name, X) on the stack. X is either the
    PbFieldType (unboxed int) or the sub-message builder closure; in the latter case the PbFieldType
    is a constant inside the method body (0x200000 = OM, 0x200002 = PM) and is read from there.
  * Message-typed fields are resolved through the obfuscated class in the `() => <cls>` closure /
    TypeArguments, mapped back to a message name via each builder's own createEmptyInstance closure.
  * Every scalar's PbFieldType is cross-checked against the Dart TypeArguments of the call (<int>,
    <Int64>, <List<int>>, <String>, <double>, <bool>); any mismatch (e.g. a Smi-tagging misread) is
    reported in meta.problems.
  * max_len: the app's value-class constructors throw ArgumentError(<field>, "长度必须为 N") for
    fixed-size buffers; those (field, N) pairs are attributed to messages by field-name sets.
  * Topics: op-table entries are mapped to wrapper messages by naming convention; the data message
    is then taken from the wrapper's field 2 (structural, not by name).
Usage: python3 app/gateway/tools/extract_schema.py [--out PATH] [-v]
"""
import collections
import json
import os
import re
import sys

import capstone
import numpy as np

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
SO = os.path.join(ROOT, "re_work/artifacts/apk/libapp.so")
PP = os.path.join(ROOT, "re_work/artifacts/blutter_out/pp.txt")
OPS = os.path.join(ROOT, "re_work/secure4/native/op_catalog.txt")
LIVE = os.path.join(ROOT, "docs/zenoh_keyexprs_live.txt")
OUT = os.path.join(ROOT, "app/gateway/beni/schema/registry.json")

PROLOGUE = 0xA9BF79FD            # stp x29, x30, [x15, #-0x10]!   (Dart AOT frame entry)
REG_PP, REG_NULL, REG_FP, REG_SP = "x27", "x22", "x29", "x15"

# Dart protobuf PbFieldType bits (package:protobuf src/protobuf/field_type.dart)
REQUIRED, REPEATED, PACKED = 0x1, 0x2, 0x4
BASE_TYPES = [
    (0x10, "bool"), (0x20, "bytes"), (0x40, "string"), (0x80, "double"), (0x100, "float"),
    (0x200, "enum"), (0x400, "group"), (0x800, "int32"), (0x1000, "int64"), (0x2000, "sint32"),
    (0x4000, "sint64"), (0x8000, "uint32"), (0x10000, "uint64"), (0x20000, "fixed32"),
    (0x40000, "fixed64"), (0x80000, "sfixed32"), (0x100000, "sfixed64"), (0x200000, "message"),
    (0x400000, "map"),
]
# Dart type a field of each wire type must carry (cross-check against the call's TypeArguments)
DART_TYPE = {"bool": "bool", "bytes": "List<int>", "string": "String", "double": "double",
             "float": "double", "int32": "int", "uint32": "int", "sint32": "int", "fixed32": "int",
             "sfixed32": "int", "int64": "Int64", "uint64": "Int64", "sint64": "Int64",
             "fixed64": "Int64", "sfixed64": "Int64"}

LEN_RX = re.compile(r'^String: "长度必须为 (\d+)"$')     # app value-class ctors: "length must be N"


# ---------------------------------------------------------------------------------------------
def load_pool(path=PP):
    pool, cur = {}, None
    rx = re.compile(r"^\[pp\+0x([0-9a-fA-F]+)\]\s*(.*)$")
    with open(path, errors="replace") as fh:
        lines = fh.readlines()
    for line in lines:
        m = rx.match(line)
        if m:
            cur = int(m.group(1), 16)
            pool[cur] = m.group(2).strip()
        elif cur is not None and len(pool[cur]) < 400:
            pool[cur] += " " + line.strip()
    return pool


def _rx(pattern, desc):
    m = re.match(pattern, desc or "")
    return m.group(1) if m else None


def pool_string(desc):
    return _rx(r'String: "(.*)"$', desc)


def pool_closure_class(desc):
    return _rx(r"Closure: \(\) => (\w+) from Function", desc)


def pool_typeargs(desc):
    return _rx(r"TypeArguments: <(.*)>$", desc)


def pool_argdesc(desc):
    return _rx(r"List\(\d+\) \[(.*)\]$", desc)


class Binary:
    def __init__(self, path=SO):
        with open(path, "rb") as fh:
            self.B = fh.read()
        self.w = np.frombuffer(self.B, dtype="<u4")
        self.prologues = np.nonzero(self.w == PROLOGUE)[0]
        self.md = capstone.Cs(capstone.CS_ARCH_ARM64, capstone.CS_MODE_ARM)

    def func_start(self, addr):
        k = np.searchsorted(self.prologues, addr // 4, side="right") - 1
        return int(self.prologues[k]) * 4

    def func_end(self, start):
        k = np.searchsorted(self.prologues, start // 4, side="right")
        return int(self.prologues[k]) * 4

    def pool_xrefs(self, off):
        """Code addresses that load pool entry `off` (ldr [x27,#off] or add x27,#hi,lsl#12 + ldr)."""
        w, hits = self.w, []
        if off < 0x8000 and off % 8 == 0:
            pat = 0xF9400000 | ((off // 8) << 10) | (27 << 5)
            hits += [int(i) * 4 for i in np.nonzero((w & 0xFFFFFFE0) == pat)[0]]
        hi, lo = off >> 12, off & 0xFFF
        if hi and lo % 8 == 0:
            addpat = 0x91400000 | (hi << 10) | (27 << 5)
            for i in np.nonzero((w & 0xFFFFFFE0) == addpat)[0]:
                rd = int(w[i]) & 31
                ldrpat = 0xF9400000 | ((lo // 8) << 10) | (rd << 5)
                for j in range(i + 1, min(i + 5, len(w))):
                    if (int(w[j]) & 0xFFFFFFE0) == ldrpat:
                        hits.append(int(j) * 4)
                        break
        return sorted(hits)

    def insns(self, start):
        return list(self.md.disasm(self.B[start:self.func_end(start)], start))


# ---------------------------------------------------------------------------------------------
def parse_imm(s):
    s = s.strip().lstrip("#")
    return int(s, 16) if s.lower().startswith(("0x", "-0x")) else int(s)


MEM = re.compile(r"\[(x\d+)(?:, #(-?0x[0-9a-f]+|-?\d+))?\]")


def simulate(insns):
    """Straight-line symbolic simulation of a builder up to its first `ret`.
    Values: ('imm', n) ('pp', off) ('null',) ('fp', off) ('ret', i) ('unk', addr).
    Returns the calls: [{'addr', 'target', 'regs': {...}, 'stack': {sp_off: value}}]."""
    regs, stack, frame, pages, calls = {}, {}, {}, {}, []
    for ins in insns:
        mn, op = ins.mnemonic, ins.op_str
        ops = [o.strip() for o in re.split(r",(?![^\[]*\])", op)]
        if mn == "ret":
            break
        if mn == "b" or mn.startswith("b.") or mn in ("cbz", "cbnz", "tbz", "tbnz", "cmp", "cmn", "tst"):
            continue
        if mn == "bl":
            calls.append({"addr": ins.address, "target": parse_imm(ops[0]),
                          "regs": dict(regs), "stack": dict(stack)})
            regs, stack, pages = {"x0": ("ret", len(calls) - 1)}, {}, {}
            continue
        m = re.fullmatch(r"(x\d+), x27, #(0x[0-9a-f]+|\d+), lsl #12", op)
        if mn == "add" and m:
            pages[m.group(1)] = parse_imm(m.group(2)) << 12
            regs.pop(m.group(1), None)
            continue
        if mn in ("ldr", "ldur") and len(ops) == 2:
            m = MEM.fullmatch(ops[1])
            if m:
                base, off, dst = m.group(1), parse_imm(m.group(2)) if m.group(2) else 0, ops[0]
                if base == REG_PP:
                    regs[dst] = ("pp", off)
                elif base in pages:
                    regs[dst] = ("pp", pages[base] + off)
                elif base == REG_FP:
                    regs[dst] = frame.get(off, ("fp", off))
                else:
                    regs[dst] = ("unk", ins.address)
                pages.pop(dst, None)
                continue
        if mn in ("str", "stur", "stp") and ops:
            m = MEM.fullmatch(ops[-1])
            if m and m.group(1) in (REG_SP, REG_FP):
                off = parse_imm(m.group(2)) if m.group(2) else 0
                tgt = stack if m.group(1) == REG_SP else frame
                for k, s in enumerate(ops[:-1]):
                    if s in (REG_NULL, "w22"):
                        v = ("null",)
                    elif s in ("xzr", "wzr"):
                        v = ("imm", 0)
                    else:
                        v = regs.get("x" + s[1:], ("unk", ins.address))
                    tgt[off + 8 * k] = v
                continue
        if mn == "movk" and len(ops) >= 2:
            dst = "x" + ops[0][1:]
            m = re.fullmatch(r"#(0x[0-9a-f]+|\d+)(?:, lsl #(\d+))?", ", ".join(ops[1:]))
            prev = regs.get(dst)
            if m and prev and prev[0] == "imm":
                sh = int(m.group(2) or 0)
                regs[dst] = ("imm", (prev[1] & ~(0xFFFF << sh)) | (parse_imm(m.group(1)) << sh))
            else:
                regs[dst] = ("unk", ins.address)
            continue
        if mn == "mov" and len(ops) == 2:
            dst, src = "x" + ops[0][1:], ops[1]
            if src.startswith("#"):
                regs[dst] = ("imm", parse_imm(src))
            elif src in (REG_NULL, "w22"):
                regs[dst] = ("null",)
            elif src in ("xzr", "wzr"):
                regs[dst] = ("imm", 0)
            else:
                regs[dst] = regs.get("x" + src[1:], ("unk", ins.address))
            pages.pop(dst, None)
            continue
        if ops and re.fullmatch(r"[xw]\d+", ops[0]):       # any other register write invalidates
            d = "x" + ops[0][1:]
            regs[d] = ("unk", ins.address)
            pages.pop(d, None)
    return calls


def method_fixed_type(binr, target):
    """PbFieldType constant materialised (mov/movk) inside an add-method body, if any."""
    vals, regs = [], {}
    for ins in binr.insns(target):
        mn, op = ins.mnemonic, ins.op_str
        m = re.fullmatch(r"(x\d+), #(0x[0-9a-f]+|\d+)", op)
        if mn == "mov" and m:
            regs[m.group(1)] = parse_imm(m.group(2))
        m = re.fullmatch(r"(x\d+), #(0x[0-9a-f]+|\d+), lsl #(\d+)", op)
        if mn == "movk" and m and m.group(1) in regs:
            regs[m.group(1)] |= parse_imm(m.group(2)) << int(m.group(3))
        if mn == "bl":
            vals += [v for v in regs.values() if v & 0x200000 and not v & ~0x7FFFFF]
            regs = {}
        if mn == "ret":
            break
    return vals[-1] if vals else None


def field_type_name(ft):
    base = [n for bit, n in BASE_TYPES if ft & bit]
    return base[0] if len(base) == 1 else "?0x%x" % ft


# ---------------------------------------------------------------------------------------------
def extract_messages(binr, pool):
    pkg_rx = re.compile(r'^Obj!\w+@\w+ : \{ off_8: "(md\.protocol\.[a-z_]+)" \}$')
    packages = {off: pkg_rx.match(d).group(1) for off, d in pool.items() if pkg_rx.match(d)}
    builders = {}                                           # func start -> package pool off
    for off in packages:
        for a in binr.pool_xrefs(off):
            builders.setdefault(binr.func_start(a), off)
    problems, raw, cls2msg, ctors = [], {}, {}, collections.Counter()
    for f in sorted(builders):
        calls = simulate(binr.insns(f))
        ci = [i for i, c in enumerate(calls) if ("pp", builders[f]) in c["stack"].values()]
        if not ci:
            problems.append("builder 0x%x: no constructor call found" % f)
            continue
        c0 = calls[ci[0]]
        ctors[c0["target"]] += 1
        x2, x3 = c0["regs"].get("x2", ("?",)), c0["regs"].get("x3", ("?",))
        name = pool_string(pool.get(x2[1])) if x2[0] == "pp" else None
        own_cls = pool_closure_class(pool.get(x3[1])) if x3[0] == "pp" else None
        if not name:
            problems.append("builder 0x%x: message name unresolved" % f)
            continue
        this = c0["regs"].get("x1")                         # the freshly allocated BuilderInfo
        fields = []
        for c in calls[ci[0] + 1:]:
            st, r4 = c["stack"], c["regs"].get("x4", ("?",))
            if not all(k in st for k in (0x0, 0x8, 0x10, 0x18)) or st[0x18] != this:
                problems.append("%s: call 0x%x at 0x%x has an unexpected argument layout" % (name, c["target"], c["addr"]))
                continue
            tag, fname, x, targs = st[0x10], st[0x8], st[0x0], st.get(0x20)
            fields.append({"method": c["target"], "addr": c["addr"],
                           "argdesc": pool_argdesc(pool.get(r4[1])) if r4[0] == "pp" else None,
                           "tag": tag[1] if tag[0] == "imm" else None,
                           "name": pool_string(pool.get(fname[1])) if fname[0] == "pp" else None,
                           "targs": pool_typeargs(pool.get(targs[1])) if targs and targs[0] == "pp" else None,
                           "x": x})
        if name in raw:
            problems.append("message %s built twice (0x%x, 0x%x)" % (name, raw[name]["func"], f))
        raw[name] = {"func": f, "package": packages[builders[f]], "cls": own_cls, "fields": fields}
        if own_cls:
            if own_cls in cls2msg:
                problems.append("class %s maps to both %s and %s" % (own_cls, cls2msg[own_cls], name))
            cls2msg[own_cls] = name
    method_kind = {t: method_fixed_type(binr, t)
                   for t in sorted({fl["method"] for m in raw.values() for fl in m["fields"]})}
    messages = {}
    for name, m in sorted(raw.items()):
        out = []
        for fl in m["fields"]:
            fixed, x, sub = method_kind[fl["method"]], fl["x"], None
            if fixed is not None:
                ft = fixed
                sub = pool_closure_class(pool.get(x[1])) if x[0] == "pp" else None
            elif x[0] == "imm":
                ft = x[1]
            else:
                problems.append("%s.%s: field type is not an immediate (%r)" % (name, fl["name"], x))
                continue
            tname = field_type_name(ft)
            rec = {"tag": fl["tag"], "name": fl["name"], "type": tname, "repeated": bool(ft & REPEATED),
                   "message": None, "enum": None, "packed": bool(ft & PACKED), "pbtype": ft}
            if ft & REQUIRED:
                rec["required"] = True
            if tname == "message":
                if sub and fl["targs"] and sub != fl["targs"]:
                    problems.append("%s.%s: closure class %s != TypeArguments <%s>" % (name, fl["name"], sub, fl["targs"]))
                sub = sub or fl["targs"]
                rec["message"] = cls2msg.get(sub)
                if not rec["message"]:
                    problems.append("%s.%s: sub-message class %s unresolved" % (name, fl["name"], sub))
                    rec["message_class"] = sub
            elif DART_TYPE.get(tname) and fl["targs"] != DART_TYPE[tname]:
                problems.append("%s.%s: %s field but TypeArguments <%s>" % (name, fl["name"], tname, fl["targs"]))
            if fl["argdesc"] != "0x1, 0x4, 0x4, 0x4, Null":
                problems.append("%s.%s: unusual arguments descriptor [%s]" % (name, fl["name"], fl["argdesc"]))
            if fl["tag"] is None or not fl["name"]:
                problems.append("%s: field at 0x%x has an unresolved tag/name" % (name, fl["addr"]))
            out.append(rec)
        tags = [r["tag"] for r in out]
        if len(tags) != len(set(tags)):
            problems.append("%s: duplicate tags %r" % (name, tags))
        messages[name] = {"package": m["package"], "builder": "0x%x" % m["func"], "dart_class": m["cls"],
                          "fields": sorted(out, key=lambda r: r["tag"] or 0)}
    if len(ctors) != 1:
        problems.append("more than one constructor target: %r" % dict(ctors))
    return messages, method_kind, ctors.most_common(1)[0][0], problems


# ---------------------------------------------------------------------------------------------
def pool_loads(binr, start, end):
    """Pool offsets loaded by the instructions in [start, end)."""
    pages, out = {}, []
    for ins in binr.md.disasm(binr.B[start:end], start):
        m = re.fullmatch(r"(x\d+), x27, #(0x[0-9a-f]+|\d+), lsl #12", ins.op_str)
        if ins.mnemonic == "add" and m:
            pages[m.group(1)] = parse_imm(m.group(2)) << 12
            continue
        m = re.fullmatch(r"(x\d+), \[(x\d+)(?:, #(0x[0-9a-f]+|\d+))?\]", ins.op_str)
        if ins.mnemonic == "ldr" and m:
            off = parse_imm(m.group(3)) if m.group(3) else 0
            if m.group(2) == REG_PP:
                out.append(off)
            elif m.group(2) in pages:
                out.append(pages[m.group(2)] + off)
    return out


def is_bl(binr, addr):
    return (int(binr.w[addr // 4]) & 0xFC000000) == 0x94000000


def extract_len_checks(binr, pool):
    """[(func, field, N)] for every `throw ArgumentError(<field>, "长度必须为 N")` in the app: the app's
    value-class constructors use these to require fixed-size byte buffers. The pair is read from the
    window between the ArgumentError allocation call and the throw call around the string load."""
    lens = {off: int(LEN_RX.match(d).group(1)) for off, d in pool.items() if LEN_RX.match(d)}
    sites = []
    for off, n in lens.items():
        for a in binr.pool_xrefs(off):
            lo = a
            while lo > a - 0x60 and not is_bl(binr, lo - 4):
                lo -= 4
            hi = a
            while hi < a + 0x60 and not is_bl(binr, hi):
                hi += 4
            strs = [pool_string(pool.get(o)) for o in pool_loads(binr, lo, hi)]
            names = [s for s in strs if s and not s.startswith("长度")]
            if len(names) == 1 and is_bl(binr, lo - 4):          # window opened by the alloc call
                sites.append((binr.func_start(a), names[0], n))
    return sites


def attribute_max_len(messages, sites):
    """Attach max_len to bytes/string fields. A ctor (set S of checked names) votes for every message
    whose bytes/string field names include S. Rule: a unique exact-set match wins; otherwise all votes
    must agree. Conflicts are reported, never guessed."""
    bf = {n: {f["name"] for f in m["fields"] if f["type"] in ("bytes", "string")} for n, m in messages.items()}
    by_func = collections.defaultdict(lambda: collections.defaultdict(set))
    for f, name, n in sites:
        by_func[f][name].add(n)
    votes, notes = collections.defaultdict(list), []
    for f, d in sorted(by_func.items()):
        if any(len(v) > 1 for v in d.values()):
            notes.append("ctor 0x%x checks one name with two lengths %r - ignored" % (f, dict(d)))
            continue
        d = {k: min(v) for k, v in d.items()}
        S = set(d)
        sup = [m for m, s in bf.items() if S <= s]
        exact = [m for m in sup if bf[m] == S]
        for m in sup:
            for k, n in d.items():
                votes[(m, k)].append((n, f, exact == [m]))
    fields = {(m, f["name"]): f for m, msg in messages.items() for f in msg["fields"]}
    for (m, k), vs in sorted(votes.items()):
        ex = sorted({n for n, _, e in vs if e})
        allv = sorted({n for n, _, _ in vs})
        if len(ex) == 1:
            val, how = ex[0], "exact"
        elif not ex and len(allv) == 1:
            val, how = allv[0], "consensus"
        else:
            notes.append("%s.%s: app ctors disagree %s - no max_len" % (m, k, allv))
            continue
        fields[(m, k)]["max_len"] = val
        fields[(m, k)]["max_len_src"] = "%s:%s" % (how, ",".join(sorted({"0x%x" % f for n, f, _ in vs if n == val})))
    return notes


# ---------------------------------------------------------------------------------------------
def native_ops(path=OPS):
    """5-word entries [topic, dirword, kind, reply_topic|0, timeout_ms] (same walk as
    scripts/beni/beni_cmd_catalog.py). dirword: low 32 bits = direction (1 app->dev, 0 dev->app),
    high 32 bits = a per-topic flag (set on most status streams and on the two one-way ops)."""
    toks = []
    with open(path) as fh:
        lines = fh.readlines()
    for line in lines:
        parts = re.findall(r"'[^']*'|0x[0-9a-f]+", line.split(":", 1)[1] if ":" in line else line)
        toks += [p.strip("'") if p.startswith("'") else int(p, 16) for p in parts]
    entries = []
    for i in range(0, len(toks) - 4, 5):
        topic, d, kind, reply, tmo = toks[i:i + 5]
        if not isinstance(topic, str) or not re.fullmatch(r"(/[a-z0-9_]+){3,}", topic):
            continue                                       # the dump runs past the table
        entries.append({"topic": topic, "dir": d & 0xFFFFFFFF, "flag": d >> 32, "kind": kind,
                        "reply": reply if isinstance(reply, str) else None,
                        "timeout_ms": tmo if isinstance(tmo, int) and tmo else None})
    return entries


def camel(s):
    return "".join(p[:1].upper() + p[1:] for p in re.split(r"[/_]", s) if p)


SUFFIXES = ("req", "rsp", "ack", "cmd", "oneway", "request", "response")


def split_suffix(path):
    for s in SUFFIXES:
        if path.endswith("_" + s):
            return path[: -len(s) - 1], s
    return path, None


def resolve_wrapper(topic, msgs):
    """'/cmd/common/get_version_req' -> ('CommonGetVersionReq', 'exact'), or (None, [tried names])."""
    cls, rest = topic.split("/", 2)[1:]
    name = rest.split("/", 1)[1]
    rules = [(camel(rest), "exact"), ("Device" + camel(rest), "Device-prefix")]
    if cls == "cmd" and split_suffix(rest)[1] is None:
        rules.append((camel(rest) + "Cmd", "Cmd-suffix"))
    rules.append((camel(name), "group-dropped"))
    if cls == "status":
        rules.append((camel(name) + "Status", "group-dropped+Status"))
    for n, rule in rules:
        if n in msgs:
            return n, rule
    return None, [n for n, _ in rules]


def data_of(messages, wrapper):
    """The <Name>Data message carried in field 2 of a standard {1 header, 2 data} wrapper."""
    f = [x for x in messages[wrapper]["fields"] if x["tag"] == 2 and x["name"] == "data"]
    return f[0]["message"] if f else None


def map_topics(messages, ops, live):
    msgs, unresolved = set(messages), []
    replies = {e["reply"] for e in ops if e["reply"]}

    def resolve(topic, where):
        w, rule = resolve_wrapper(topic, msgs)
        if not w:
            unresolved.append("%s (%s): no message in the app (tried %s)" % (topic, where, "/".join(rule)))
            return None, None, None
        d = data_of(messages, w)
        if not d:
            unresolved.append("%s: wrapper %s has no data field" % (topic, w))
        return w, d, rule

    commands, streams, device_requests = {}, {}, {}
    for e in ops:
        cls, rest = e["topic"].split("/", 2)[1:]
        if e["dir"] == 1:
            # same key convention as scripts/beni/beni_cmd_catalog.py / beni/catalog_native.json
            key = re.sub(r"_(req|cmd|ack)$", "", rest) if cls == "cmd" else cls + "/" + rest
            req, req_data, r1 = resolve(e["topic"], "request")
            rsp = rsp_data = r2 = None
            if e["reply"]:
                rsp, rsp_data, r2 = resolve(e["reply"], "response")
            ent = {"req_topic": "app" + e["topic"], "rsp_topic": ("device" + e["reply"]) if e["reply"] else None,
                   "timeout_ms": e["timeout_ms"], "req": req, "req_data": req_data, "rsp": rsp, "rsp_data": rsp_data,
                   "kind": e["kind"], "flag": e["flag"],
                   "rsp_live": (("device" + e["reply"]) in live) if e["reply"] else None,
                   "match": [r for r in (r1, r2) if r]}
            if key in commands:
                unresolved.append("duplicate command key %s" % key)
            commands[key] = ent
        elif cls in ("status", "data"):
            w, d, r = resolve(e["topic"], "stream")
            streams[cls + "/" + rest] = {"topic": "device" + e["topic"], "message": w, "data": d,
                                         "flag": e["flag"], "live": ("device" + e["topic"]) in live,
                                         "in_op_table": True, "match": r if w else None}
        elif cls == "cmd" and e["topic"] not in replies:      # device-initiated request
            w, d, r = resolve(e["topic"], "device request")
            stem = split_suffix(rest)[0]
            ans = [x for x in ops if x["dir"] == 1 and x["topic"].startswith("/cmd/" + stem + "_")
                   and split_suffix(x["topic"])[1] in ("rsp", "response", "ack")]
            device_requests[rest] = {"topic": "device" + e["topic"], "message": w, "data": d,
                                     "reply_topic": ("app" + ans[0]["topic"]) if ans else None,
                                     "reply_command": (ans[0]["topic"][len("/cmd/"):]) if ans else None,
                                     "live": ("device" + e["topic"]) in live}
    for t in sorted(live):                                    # live streams missing from the op table
        if t.startswith(("device/status/", "device/data/")) and t[len("device"):].split("/", 2)[1:] and \
                t[len("device/"):] not in streams:
            w, d, r = resolve(t[len("device"):], "live stream")
            streams[t[len("device/"):]] = {"topic": t, "message": w, "data": d, "flag": None, "live": True,
                                          "in_op_table": False, "match": r if w else None}
    return commands, streams, device_requests, unresolved


# ---------------------------------------------------------------------------------------------
def main():
    out = sys.argv[sys.argv.index("--out") + 1] if "--out" in sys.argv else OUT
    pool, binr = load_pool(), Binary()
    messages, method_kind, ctor, problems = extract_messages(binr, pool)
    len_sites = extract_len_checks(binr, pool)
    len_notes = attribute_max_len(messages, len_sites)
    ops = native_ops()
    with open(LIVE) as fh:
        live = {l.strip() for l in fh if "/" in l}
    commands, streams, devreq, unresolved = map_topics(messages, ops, live)
    used = {v for c in list(commands.values()) + list(streams.values()) + list(devreq.values())
            for k, v in c.items() if k in ("req", "req_data", "rsp", "rsp_data", "message", "data") and v}
    reg = {"version": 1, "package": "md.protocol.cmd",
           "packages": sorted({m["package"] for m in messages.values()}),
           "messages": messages, "enums": {}, "commands": commands, "streams": streams,
           "device_requests": devreq,
           "meta": {"source": "static: re_work/artifacts/apk/libapp.so + blutter pp.txt; "
                              "re_work/secure4/native/op_catalog.txt; docs/zenoh_keyexprs_live.txt",
                    "generator": "app/gateway/tools/extract_schema.py",
                    "builder_ctor": "0x%x" % ctor,
                    "add_methods": {"0x%x" % t: (None if v is None else "0x%x" % v) for t, v in method_kind.items()},
                    "len_check_sites": len(len_sites),
                    "problems": problems, "unresolved": unresolved, "max_len_notes": len_notes,
                    "messages_not_bound_to_a_topic": sorted(
                        n for n in messages if n not in used and not any(
                            f["message"] == n for m in messages.values() for f in m["fields"]))}}
    os.makedirs(os.path.dirname(out), exist_ok=True)
    with open(out, "w") as fh:
        json.dump(reg, fh, indent=1, ensure_ascii=False)
        fh.write("\n")
    nf = sum(len(m["fields"]) for m in messages.values())
    nml = sum(1 for m in messages.values() for f in m["fields"] if "max_len" in f)
    ok_c = sum(1 for c in commands.values() if c["req"] and (c["rsp"] or not c["rsp_topic"]))
    ok_s = sum(1 for s in streams.values() if s["message"])
    print("messages %d (fields %d, max_len %d)  commands %d/%d  streams %d/%d  device_requests %d  "
          "problems %d  unresolved %d -> %s" % (len(messages), nf, nml, ok_c, len(commands), ok_s, len(streams),
                                                len(devreq), len(problems), len(unresolved), os.path.relpath(out, ROOT)))
    if "-v" in sys.argv:
        for p in problems + unresolved + len_notes:
            print("  ", p)


if __name__ == "__main__":
    main()
