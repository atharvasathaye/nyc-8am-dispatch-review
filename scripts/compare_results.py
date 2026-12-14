"""Compare two reliability.json files value by value (timings ignored).

    python scripts/compare_results.py committed.json fresh.json

Exits 1 and lists every difference beyond a relative tolerance of 1e-6."""
from __future__ import annotations

import json
import math
import sys

IGNORE = {"generated_in_seconds", "generated_at", "seconds", "latency_p50_s", "latency_max_s"}


def diff(a, b, path="", out=None, rel=1e-6):
    out = [] if out is None else out
    if isinstance(a, dict) and isinstance(b, dict):
        for k in sorted(set(a) | set(b)):
            if k in IGNORE:
                continue
            if k not in a or k not in b:
                out.append(f"{path}.{k}: only in {'fresh' if k not in a else 'committed'}")
            else:
                diff(a[k], b[k], f"{path}.{k}", out, rel)
    elif isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            out.append(f"{path}: {len(a)} vs {len(b)} items")
        for i, (x, y) in enumerate(zip(a, b)):
            diff(x, y, f"{path}[{i}]", out, rel)
    elif isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        if not (a == b or (math.isnan(a) and math.isnan(b)) or math.isclose(a, b, rel_tol=rel, abs_tol=1e-12)):
            out.append(f"{path}: {a} vs {b}")
    elif a != b:
        out.append(f"{path}: {a!r} vs {b!r}")
    return out


def main(argv=None) -> int:
    a, b = (json.load(open(p)) for p in (argv or sys.argv[1:]))
    d = diff(a, b)
    print(f"{len(d)} differences")
    for line in d[:200]:
        print(line)
    return 1 if d else 0


if __name__ == "__main__":
    raise SystemExit(main())
