"""기준선 vs 최종, 분류별 표 (markdown). python eval/compare.py base.jsonl final.jsonl"""
import sys, os, json
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import grade
qs = {x["id"]: x for x in grade.load(os.path.join(grade.HERE, "questions_v1.3.jsonl"))}
man = {}
if os.path.exists(os.path.join(grade.HERE, "manual.jsonl")):
    for m in grade.load(os.path.join(grade.HERE, "manual.jsonl")):
        man[(m["id"], m["rep"], m.get("label", ""))] = m
tb = grade.table(grade.summarize(grade.load(sys.argv[1]), qs, man))
tf = grade.table(grade.summarize(grade.load(sys.argv[2]), qs, man))
print("| 분류 | n | 정답률 기준→최종 | 지어냄 기준→최종 | 단계 기준→최종 | 평균초 기준→최종 |")
print("|---|---|---|---|---|---|")
for k in sorted(k for k in tb if not k.startswith("speed")):
    b, f = tb[k], tf.get(k)
    if not f: continue
    print(f"| {k} | {b['n']} | {b['acc']:.0%} → {f['acc']:.0%} | {b['fab']:.0%} → {f['fab']:.0%} | {b['steps']:.1f} → {f['steps']:.1f} | {b['secs']:.1f} → {f['secs']:.1f} |")
for k in ("speed:simple", "speed:search", "speed:vision"):
    if k in tb and k in tf:
        b, f = tb[k], tf[k]
        w = (lambda v: f"{v:.0%}" if v is not None else "-")
        print(f"| {k} (목표 안 비율) | {b['n']} | {w(b['within'])} → {w(f['within'])} | | ≤3단계 {b['steps_le3']:.0%} → {f['steps_le3']:.0%} | {b['secs']:.1f} → {f['secs']:.1f} |")
print(f"\n멈춤: {tb['ALL']['stop']} → {tf['ALL']['stop']}")
