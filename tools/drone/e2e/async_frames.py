"""Refuse a pilot whose async functions write or read past their own frame.

Swift 6.2 can advertise too few bytes for an async frame that holds aligned SIMD
values across an await. The caller allocates that count, so the last saved words
land in the next heap block. Any Linux x86-64 release binary with symbols can be
checked in seconds: python3 tools/drone/e2e/async_frames.py PILOT...

The descriptor `<function>Tu` holds the advertised size. In the function and its
resume points (TY: same context in r14, TQ: the finished child's context in r14,
whose first word is ours) this follows every copy of the context pointer and
compares each access at a known offset with that size. Accesses through computed
addresses are not followed, so a pass is not a proof. tools/drone/frames.py makes
the exact comparison on LLVM IR for the modules.
"""

import re
import struct
import subprocess
import sys
from pathlib import Path

WIDE = ["ax", "bx", "cx", "dx", "si", "di", "bp", "sp"]
REG = {}
for r in WIDE:
    REG["r" + r] = "r" + r, 8
    REG["e" + r] = "r" + r, 4
    REG[r] = "r" + r, 2
    REG[(r[0] if r[1] == "x" else r) + "l"] = "r" + r, 1
    REG[r[0] + "h"] = "r" + r, 1
for n in range(8, 16):
    for suffix, size in (("", 8), ("d", 4), ("w", 2), ("b", 1)):
        REG[f"r{n}{suffix}"] = f"r{n}", size
VOLATILE = ["rax", "rcx", "rdx", "rsi", "rdi", "r8", "r9", "r10", "r11", "r13"]
READS = ("cmp", "test", "ucomis", "comis", "vucomis", "vcomis", "push", "bt ", "ptest")
MEMORY = re.compile(r"^(-?0x[0-9a-f]+)?\(%(\w+)\)$")
CONTEXT = re.compile(r"T([YQ])\d+_$")


def operands(text):
    out, depth, start = [], 0, 0
    for i, c in enumerate(text):
        depth += (c == "(") - (c == ")")
        if c == "," and not depth:
            out.append(text[start:i])
            start = i + 1
    return [x.strip() for x in [*out, text[start:]] if x.strip()]


def width(op, args):
    sizes = []
    for a in args:
        if a[:4] in ("%xmm", "%ymm", "%zmm"):
            sizes.append({"x": 16, "y": 32, "z": 64}[a[1]])
        elif a[:1] == "%" and a[1:] in REG:
            sizes.append(REG[a[1:]][1])
    if op.startswith(("movz", "movs")) and len(op) == 6 and op[4] in "bwl":
        return {"b": 1, "w": 2, "l": 4}[op[4]]  # the memory side of an extension
    scalar = re.search(r"(ss|sd|lps|hps|lpd|hpd|d|q)$", op)
    if sizes and max(sizes) >= 16:
        if scalar and not op.endswith(("dqa", "dqu", "pd", "ps")):
            return 4 if scalar[1] in ("ss", "d") else 8
        if op.endswith(("lps", "hps", "lpd", "hpd")):
            return 8
        return (
            1
            if op.startswith(
                (
                    "pins",
                    "vpins",
                    "pextr",
                    "vpextr",
                    "vbroadcast",
                    "movddup",
                    "vinsert",
                    "vextract",
                    "pmov",
                    "vpmov",
                    "cvt",
                    "vcvt",
                )
            )
            else max(sizes)
        )
    if sizes:
        return min(sizes)
    return {"b": 1, "w": 2, "l": 4, "q": 8}.get(op[-1], 1)


def step(op, args, state, access):
    """Follow context pointers (own, offset), a finished child and constants."""
    state = dict(state)

    def value(a):
        if a[:1] == "%" and a[1:] in REG:
            reg, size = REG[a[1:]]
            known = state.get(reg)
            return known if size == 8 or known and known[0] == "n" else None
        if re.fullmatch(r"\$-?0x[0-9a-f]+", a):
            return "n", int(a[1:], 16)
        if m := MEMORY.match(a):
            base = state.get(m[2])
            if base == ("child", 0) and not m[1]:
                return "own", 0
            if m[2] in ("rsp", "rbp"):
                return state.get(a)
        return None

    def put(a, known):
        if a[:1] == "%" and a[1:] in REG:
            reg = REG[a[1:]][0]
            state.pop(reg, None)
            if reg in ("rsp", "rbp"):
                for key in [k for k in state if k.endswith(f"(%{reg})")]:
                    del state[key]
            if known:
                state[reg] = known
        elif (m := MEMORY.match(a)) and m[2] in ("rsp", "rbp"):
            at, size = int(m[1] or "0", 16), width(op, args)
            for key in [k for k in state if k.endswith(f"(%{m[2]})")]:
                if abs(int(key.split("(")[0] or "0", 16) - at) < max(size, 8):
                    del state[key]
            if known and size == 8:
                state[a] = known

    if not op.startswith("lea") and not op.startswith("nop"):
        for a in args:
            m = MEMORY.match(a)
            if m and (base := state.get(m[2])) and base[0] == "own":
                write = a == args[-1] and len(args) > 1 and not op.startswith(READS)
                access((base[1] + int(m[1] or "0", 16), width(op, args), write))
    if op.startswith("call"):
        target = args[0] if args else ""
        if re.search(r"<(memcpy|memmove|memset|bzero)\b", target):
            size = state.get("rsi" if "bzero" in target else "rdx")
            sides = ("rdi",) if "set" in target or "bzero" in target else ("rdi", "rsi")
            for reg in sides if size and size[0] == "n" else ():
                if (base := state.get(reg)) and base[0] == "own":
                    access((base[1], size[1], reg == "rdi"))
        for reg in VOLATILE:
            state.pop(reg, None)
        return state
    if op.startswith(READS) or not args or op.startswith(("j", "nop")):
        if op.startswith(("cqto", "cltd")):
            state.pop("rdx", None)
        elif op in ("cltq", "cwtl"):
            state.pop("rax", None)
        elif op.startswith(("cpuid", "rdtsc", "syscall")):
            for reg in VOLATILE:
                state.pop(reg, None)
        return state
    last = args[-1]
    if op.startswith("rep") or "%es:" in last or "%ds:" in args[0]:
        for reg in ("rsi", "rdi", "rcx", "rax"):
            state.pop(reg, None)
        return state
    if op.startswith(("xchg", "xadd", "cmpxchg", "lock")):
        for a in args:
            put(a, None)
        state.pop("rax", None)
        return state
    if len(args) == 1 and op.startswith(("mul", "imul", "div", "idiv")):
        state.pop("rax", None)
        state.pop("rdx", None)
        return state
    known = None
    if op in ("mov", "movq", "movabs", "movl") and len(args) == 2:
        known = value(args[0])
    elif op.startswith("lea") and (m := MEMORY.match(args[0])):
        base = state.get(m[2])
        if base and base[0] == "own":
            known = "own", base[1] + int(m[1] or "0", 16)
    elif op.startswith(("add", "sub")) and len(args) == 2:
        a, b = value(args[0]), value(last)
        if a and b and a[0] == "n" and b[0] == "own":
            known = "own", b[1] + (a[1] if op.startswith("add") else -a[1])
    elif op.startswith("xor") and len(args) == 2 and args[0] == last:
        known = "n", 0
    put(last, known)
    return state


def follow(code, entry):
    """Yield known frame accesses in [(address, op, args)]. Facts must hold on every path."""
    at = {address: i for i, (address, _, _) in enumerate(code)}
    edges, orphans, indirect = [], set(), []
    for i, (_, op, args) in enumerate(code):
        out = []
        ends = op.startswith(("jmp", "ret", "ud2", "hlt"))
        if op.startswith("j"):
            target = re.match(r"([0-9a-f]+) ", (args[0] if args else "") + " ")
            if target and int(target[1], 16) in at:
                out.append(at[int(target[1], 16)])
            elif args and args[0].startswith("*"):
                indirect.append(i)
        if not ends and i + 1 < len(code):
            out.append(i + 1)
        edges.append(out)
    entered = {j for out in edges for j in out}
    orphans = {i for i in range(1, len(code)) if i not in entered}
    for i in indirect:  # jump tables only reach blocks nothing else names
        edges[i] += orphans
    states = {0: entry}
    todo = [0]
    while todo:
        i = todo.pop()
        _, op, args = code[i]
        after = step(op, args, states[i], [].append)
        for j in edges[i]:
            old = states.get(j)
            new = (
                after
                if old is None
                else {k: v for k, v in old.items() if after.get(k) == v}
            )
            if new != old:
                states[j] = new
                todo.append(j)
    for i, state in states.items():
        address, op, args = code[i]
        found = []
        step(op, args, state, found.append)
        for access in found:
            yield *access, address, f"{op} {','.join(args)}"


def sizes(binary):
    data = binary.read_bytes()
    if data[:6] != b"\x7fELF\x02\x01" or data[18:20] != b"\x3e\x00":
        raise ValueError(f"{binary}: expected a Linux x86-64 binary")
    table, (entry, count) = (
        struct.unpack_from("<Q", data, 40)[0],
        struct.unpack_from("<HH", data, 58),
    )
    sections = [
        struct.unpack_from("<IIQQQQ", data, table + i * entry) for i in range(count)
    ]
    frames = {}
    for row in run("nm", binary):
        parts = row.split()
        if len(parts) != 3 or not parts[2].endswith("Tu"):
            continue
        address = int(parts[0], 16)
        for _, kind, flags, start, offset, size in sections:
            if (
                flags & 2
                and kind != 8
                and start <= address
                and address + 8 <= start + size
            ):
                frames[parts[2][:-2]] = struct.unpack_from(
                    "<I", data, offset + address - start + 4
                )[0]
                break
    return frames


def run(*command):
    """Stream a binutils report. A failed tool must never look like a clean pilot."""
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as proc:
        yield from proc.stdout
    if proc.returncode:
        raise ValueError(f"{command[0]} failed")


def functions(lines):
    name, code = None, []
    for line in lines:
        if line.endswith(">:\n"):
            if name:
                yield name, code
            name, code = line.split("<", 1)[1][:-3], []
        elif name and (m := re.match(r" +([0-9a-f]+):\t(.*)", line)):
            text = re.sub(
                r"^(notrack|bnd|lock|data16|cs) +", "", m[2].split("#")[0].strip()
            )
            op, _, rest = text.partition(" ")
            if rest and op not in ("(bad)",):
                args = (
                    [rest.strip()] if op.startswith(("call", "j")) else operands(rest)
                )
            else:
                args = []
            code.append((int(m[1], 16), op, args))
    if name:
        yield name, code


def faults(lines, frames):
    """Return the accesses outside a frame and the number compared."""
    bad, compared = [], 0
    for name, code in functions(lines):
        resume = CONTEXT.search(name)
        key = CONTEXT.sub("", name)
        size = frames.get(key)
        if size is None or not code:
            continue
        own = ("child", 0) if resume and resume[1] == "Q" else ("own", 0)
        for offset, n, *rest in follow(code, {"r14": own}):
            compared += 1
            if offset + n > size:
                bad.append((key, size, offset, n, *rest))
    return bad, compared


def check(binary):
    """Raise on a pilot that leaves a frame, or one that cannot be checked."""
    binary = Path(binary)
    frames = sizes(binary)
    bad, compared = faults(run("objdump", "-d", "--no-show-raw-insn", binary), frames)
    if not compared:
        raise ValueError(f"{binary}: no async frame found. Keep the symbols.")
    for key, size, offset, n, write, address, text in bad:
        print(
            f"{key}: {size} bytes, {'write' if write else 'read'} of {n} at {offset} ({address:x}: {text})"
        )
    summary = f"{binary.name}: {len(frames)} async frames, {compared} accesses, {len(bad)} outside"
    if bad:
        raise ValueError(
            summary
            + ". Keep SIMD values and large structs out of async functions (a class or a synchronous step)."
        )
    return summary


if __name__ == "__main__":
    failed = False
    for path in sys.argv[1:]:
        try:
            print(check(path))
        except ValueError as error:
            print("FAIL", error)
            failed = True
    sys.exit(failed or len(sys.argv) < 2)
