"""SearXNG 측정 비교 (2026-12-08): 같은 문항만 골라 2라운드 최종(ddgs 시기)과 SearXNG 실행을 같은 채점(grade.py v1.3)으로 비교.
쓰는 법: python eval/sx_compare.py  (결과를 표준 출력으로, --json 으로 파일)"""
import argparse, json, os, re, statistics, sys
from collections import Counter
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import grade

IDS = "S1,S2,S3,S4,S5,S6,S7,S8,S9,I1,I2,I3,H1,H2,H3,H7,U1,U2,U5,MT1,H10".split(",")
CORE = set("S1,S2,S3,S4,S5,S6,S7,S8,S9,I1,I2,I3,H1,H2,H3,H7".split(","))


def stats(rows, results):
    n = len(rows)
    sec = [x["secs"] for x in rows]
    tr = " ".join(t["trace"] for r in results for t in r["turns"])
    return {"n": n, "acc": sum(x["pass"] for x in rows) / n, "fab": sum(x["fabricated"] for x in rows) / n,
            "stop": sum(x["stop"] for x in rows), "avg_s": sum(sec) / n, "med_s": statistics.median(sec),
            "within30": sum(s <= 30 for s in sec) / n, "steps": sum(x["steps"] for x in rows) / n,
            "tool_s": sum(x["tool_s"] for x in rows) / n, "model_s": sum(x["model_s"] for x in rows) / n,
            "search_error": tr.count("search error:"), "exec_timeout": tr.count("execution timed out"),
            "ddgs_no_results": tr.count("No results found")}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--before", nargs="+", default=[os.path.join(HERE, "results", "r2d_flow.jsonl"), os.path.join(HERE, "results", "r2_final_heldout.jsonl")])
    ap.add_argument("--after", default=os.path.join(HERE, "results", "sx_search.jsonl"))
    ap.add_argument("--json")
    a = ap.parse_args()
    qs = {x["id"]: x for x in grade.load(os.path.join(HERE, "questions_v1.3.jsonl"))}
    manual = {}
    for m in grade.load(os.path.join(HERE, "manual.jsonl")):
        manual[(m["id"], m["rep"], m.get("label", ""))] = m
    out = {}
    for name, files in (("before_ddgs", a.before), ("after_searxng", [a.after])):
        res = [r for p in files for r in grade.load(p) if r["id"] in IDS]
        for mode, man in (("manual", manual), ("auto", {})):
            rows = grade.summarize(res, qs, man)
            for sub, keep in (("all21", None), ("core16", CORE)):
                rr = [x for x in rows if keep is None or x["id"] in keep]
                rs = [r for r in res if keep is None or r["id"] in keep]
                out[f"{name}|{mode}|{sub}"] = stats(rr, rs)
            out[f"{name}|{mode}|perq"] = {i: f"{sum(x['pass'] for x in rows if x['id']==i)}/{sum(1 for x in rows if x['id']==i)}" for i in IDS}
        # 백엔드 사용 (AGENT_DEBUG 줄)
        dbg = Counter(m for r in res for t in r["turns"] for m in re.findall(r"\[debug\] (\w+): (\w+) (\d+)", t["trace"]) and
                      [f"{k}:{b}:{'0' if c=='0' else '>0'}" for k, b, c in re.findall(r"\[debug\] (\w+): (\w+) (\d+)", t["trace"])])
        out[f"{name}|backend"] = dict(dbg)
        out[f"{name}|searxng_err"] = sum(t["trace"].count("searxng:") for r in res for t in r["turns"])
        out[f"{name}|ts"] = [min(r["ts"] for r in res), max(r["ts"] for r in res)]
    for k, v in out.items():
        print(k, json.dumps(v, ensure_ascii=False))
    if a.json:
        json.dump(out, open(a.json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
