"""Check Swift 6.2 async frame sizes in lowered LLVM IR (64-bit targets).

Port of flight-repro/{frames,size}.py. The compiler advertises a byte count in
the Tu descriptor. It must cover two pointers plus the aligned frame layout.
"""

from functools import cache
from pathlib import Path
import re
import shutil
import subprocess
import sys


def fields(body):
    start = depth = 0
    quoted = False
    for i, char in enumerate(body):
        if char == '"':
            quoted = not quoted
        if not quoted:
            if char in "<{[(":
                depth += 1
            elif char in ">}])":
                depth -= 1
            elif char == "," and depth == 0:
                yield body[start:i].strip()
                start = i + 1
    if body[start:].strip():
        yield body[start:].strip()


def frames(ir):
    types = dict(re.findall(r'^(%"[^"]+"|%[^ \n]+) = type (.*)', ir, re.M))

    @cache
    def layout(name):
        if name in ("ptr", "double"):
            return 8, 8
        if name == "float":
            return 4, 4
        if re.fullmatch(r"i\d+", name):
            size = 1 << (((int(name[1:]) + 7) // 8 - 1).bit_length())
            return size, min(size, 16)
        if name.startswith(("<{", "{")):
            packed = name[0] == "<"
            offset, align = 0, 1
            for field in fields(name[2:-2] if packed else name[1:-1]):
                size, a = layout(field)
                if packed:
                    a = 1
                offset = (offset + a - 1) // a * a + size
                align = max(align, a)
            return (offset + align - 1) // align * align, align
        if name.startswith(("[", "<")):
            n, element = name[1:-1].split(" x ", 1)
            size, align = layout(element)
            size *= int(n)
            return (size, size) if name[0] == "<" else (size, align)
        return layout(types[name])

    for symbol, declared in re.findall(r'^@"([^"]+)Tu" = .*?i32 (\d+) }>', ir, re.M):
        frame = '%"' + symbol + '.Frame"'
        if frame in types:
            yield symbol, int(declared), 16 + layout(frame)[0]


def check(path):
    checked = bad = 0
    for symbol, declared, needed in frames(path.read_text()):
        checked += 1
        if needed > declared:
            bad += 1
            name = symbol
            if shutil.which("swift-demangle"):
                name = subprocess.check_output(["swift-demangle", "-compact", symbol], text=True)
            print("  BAD declared", declared, "needs", needed, name.strip())
    print(path.name, "checked", checked, "bad", bad)
    return checked, bad


def main(paths):
    # Positive and negative controls. A 32-byte vector after a scalar needs padding.
    control = """
%"probe.Frame" = type { i8, <4 x double> }
@"probeTu" = global %swift.async_func_pointer <{ i32 0, i32 64 }>
"""
    if list(frames(control)) != [("probe", 64, 80)] or list(
        frames(control.replace("32 64", "32 80"))
    ) != [("probe", 80, 80)]:
        raise RuntimeError("frame checker failed controls")
    counts = [check(Path(path)) for path in paths]
    if not sum(n for n, _ in counts):
        raise SystemExit("No matching async frames")
    return int(any(bad for _, bad in counts))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
