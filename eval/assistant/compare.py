"""두 채점 결과(grade.py --json) 비교표 — python compare.py base.grade.json new.grade.json [--split dev]"""
import json, sys

a, b = json.load(open(sys.argv[1], encoding="utf-8")), json.load(open(sys.argv[2], encoding="utf-8"))
split = sys.argv[sys.argv.index("--split") + 1] if "--split" in sys.argv else None


def rows(g):
    return [r for r in g["rows"] if not split or r["split"] == split]


def pct(rs, v):
    return round(100 * sum(r["verdict"] == v for r in rs) / len(rs), 1) if rs else 0


ra, rb = rows(a), rows(b)
for v in ("correct", "wrong_tool", "wrong_args", "fabrication", "hang"):
    print(f"{v:12s} {pct(ra, v):5.1f}% -> {pct(rb, v):5.1f}%")
ids = sorted({r["id"] for r in ra} | {r["id"] for r in rb})
for i in ids:
    ca = sum(r["verdict"] == "correct" for r in ra if r["id"] == i)
    cb = sum(r["verdict"] == "correct" for r in rb if r["id"] == i)
    na = sum(1 for r in ra if r["id"] == i)
    nb = sum(1 for r in rb if r["id"] == i)
    if ca * nb != cb * na:
        print(f"  {i}: {ca}/{na} -> {cb}/{nb}")
