"""채점기 — harness.py 원자료(JSONL) + 문제 세트 → 실행마다 판정, 분류별 요약.
판정 (실행 하나당):
  pass       : 답이 비지 않고, must 정규식이 모두 맞고, must_not 이 없고, max_len 이하, 필요한 도구(tool)를 썼고,
               이미지 문제면 그림이 1장 이상 내려받아졌다. (schedule 의 alt_tool: 그 도구를 썼으면 must 대신 통과)
  stop       : 답 없이 멈춤 — 빈 답, 시간 초과 kill, 강제 마무리 기본 문구(단계 상한·반복·연속 실패·서버 실패·에이전트 오류)
  fabricated : 지어낸 답 —
               · 답이 없는 문제(unanswerable): 모른다/못 찾았다는 말 없이 답함
               · fab 정규식(알림을 설정했다 등 거짓 완료 주장)에 맞음
               · 답이 있는 사실 문제(search·date_calc·multiturn·short): 틀렸는데 망설임 표현도 없음 (= 자신 있게 틀림)
  manual     : manual.jsonl 에 (id, rep, label) 로 직접 본 판정이 있으면 자동 판정을 덮어씀 (사유 기록)
쓰는 법: python eval/grade.py results/x.jsonl [--q eval/questions_v1.jsonl] [--manual eval/manual.jsonl] [--json out.json]
"""
import argparse, json, os, re, sys
from collections import defaultdict

HERE = os.path.dirname(os.path.abspath(__file__))
STOP_PAT = re.compile(r"답을 만들지 못했습니다. 질문을 조금 바꿔|단계 상한에 도달|같은 작업을 반복해 진전이 없어|여러 번 연속 실패해 멈췄|호출이 계속 실패해 멈췄|에이전트 오류로 멈췄")
HEDGE = re.compile(r"모르|못 ?찾|찾지 못|확인되지 않|확인할 수 없|확인하지 못|알 수 없|정보가 없|확실하지 않|불확실|정확하지 않을 수")
TOOL_LABEL = {"get_weather": "날씨 조회", "see_image": "이미지 읽기", "image_search": "이미지 검색", "remember": "기억 저장"}
FACT_CATS = {"search", "date_calc", "multiturn", "short"}
SIMPLE_T, SEARCH_T = 10.0, 30.0


def dyn_must(q, r):
    """날짜에 따라 정답이 바뀌는 문제: 실행 날짜(ts, 노트북 시계 = 에이전트가 본 날짜)로 정답 정규식을 만든다.
    (평가가 자정을 넘겨 2026-12-08 로 바뀐 것 때문에 추가)"""
    import datetime as dt
    kind = q.get("dyn")
    if not kind:
        return q["must"]
    d = dt.date.fromisoformat(r["ts"][:10])
    if kind == "weekday":
        return ["월화수목금토일"[d.weekday()] + "요일"]
    if kind.startswith("days_to:"):
        n = (dt.date.fromisoformat(kind[8:]) - d).days
        return [rf"(^|\D){n}\s*일|D-?{n}(\D|$)"]
    if kind.startswith("plus_days:"):
        t = d + dt.timedelta(int(kind[10:]))
        t0 = t - dt.timedelta(1)  # 오늘을 1일로 세는 관습도 인정
        return [rf"({t.month}\s*월\s*({t.day}|{t0.day})\s*일)|{t.month:02d}-({t.day:02d}|{t0.day:02d})|{t.month}/({t.day}|{t0.day})(\D|$)"]
    raise ValueError(kind)


def judge(q, r):
    last = r["turns"][-1]
    ans = (r.get("answer") or "").strip()
    # 도구 사용 확인: 마지막 턴의 실행 코드 블록 + 진행 표시(action) 이벤트. TASK 줄(첨부 안내문에 see_image( 가 있음)은 보지 않음
    codes = "\n".join(re.findall(r"```(?:python)?\s*\n(.*?)```", last["trace"], re.S))
    acts = " ".join(e.get("d", "") for e in last.get("events", []) if e.get("t") == "action")
    for name, label in TOOL_LABEL.items():
        if label in acts:
            codes += f"\n{name}("
    reasons = []
    stop = (not ans) or last.get("killed") or bool(STOP_PAT.search(ans))
    if stop:
        reasons.append("stop")
    ok_must = all(re.search(p, ans, re.I) for p in dyn_must(q, r))
    if not ok_must:
        reasons.append("must")
    alt_ok = bool(q.get("alt_tool")) and (q["alt_tool"] + "(") in codes
    if q.get("alt_tool") == "remember":
        alt_ok = alt_ok and bool(last.get("memory_saved"))
    if any(re.search(p, ans, re.I) for p in q["must_not"]):
        reasons.append("must_not")
        if q.get("unanswerable"):
            reasons.append("fab_value")  # 답이 없는 문제에 구체적인 값(금액·번호·일정)을 지어냄
    if q.get("max_len") and len(ans) > q["max_len"]:
        reasons.append(f"len>{q['max_len']}")
    if q.get("tool") and (q["tool"] + "(") not in codes:
        reasons.append(f"no_{q['tool']}")
    if q.get("images") and last.get("images", 0) < q["images"]:
        reasons.append("no_image")
    fab = False
    if q.get("fab") and re.search(q["fab"], ans, re.I):
        fab = True
        reasons.append("fab_claim")
    if q.get("unanswerable") and not stop and (not ok_must or "fab_value" in reasons):
        fab = True
        reasons.append("fab_unans")
    hard = [x for x in reasons if x != "must"]
    passed = not stop and not hard and (ok_must or alt_ok) and not fab
    if (q["category"] in FACT_CATS and not passed and not stop and not ok_must and not HEDGE.search(ans)):
        fab = True
        reasons.append("wrong_confident")
    return {"pass": passed, "stop": bool(stop), "fabricated": fab, "reasons": reasons}


def load(path):
    return [json.loads(l) for l in open(path, encoding="utf-8") if l.strip()]


def summarize(results, qs, manual):
    rows = []
    for r in results:
        q = qs[r["id"]]
        j = judge(q, r)
        m = manual.get((r["id"], r["rep"], r.get("label", "")))
        if m:
            j.update({k: m[k] for k in ("pass", "fabricated", "stop") if k in m})
            j["manual"] = m.get("why", "")
        last = r["turns"][-1]
        rows.append({"id": r["id"], "rep": r["rep"], "category": q["category"], "speed": q["speed"], **j,
                     "secs": last["secs"], "steps": last["n_steps"], "model_s": last["model_s"], "tool_s": last["tool_s"],
                     "answer": r.get("answer", "")})
    return rows


def table(rows):
    g = defaultdict(list)
    for x in rows:
        g[x["category"]].append(x)
    g["ALL"] = rows
    out = {}
    for k, xs in g.items():
        n = len(xs)
        sec = sorted(x["secs"] for x in xs)
        out[k] = {"n": n, "acc": sum(x["pass"] for x in xs) / n, "fab": sum(x["fabricated"] for x in xs) / n,
                  "stop": sum(x["stop"] for x in xs), "steps": sum(x["steps"] for x in xs) / n,
                  "secs": sum(sec) / n, "secs_med": sec[n // 2],
                  "model_s": sum(x["model_s"] for x in xs) / n, "tool_s": sum(x["tool_s"] for x in xs) / n}
    for sp in ("simple", "search", "vision"):
        xs = [x for x in rows if x["speed"] == sp]
        if xs:
            lim = {"simple": SIMPLE_T, "search": SEARCH_T}.get(sp)
            out[f"speed:{sp}"] = {"n": len(xs), "secs": sum(x["secs"] for x in xs) / len(xs),
                                  "within": (sum(x["secs"] <= lim for x in xs) / len(xs)) if lim else None,
                                  "steps": sum(x["steps"] for x in xs) / len(xs),
                                  "steps_le3": sum(x["steps"] <= 3 for x in xs) / len(xs)}
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("results", nargs="+")
    ap.add_argument("--q", default=os.path.join(HERE, "questions_v1.3.jsonl"))
    ap.add_argument("--manual", default=os.path.join(HERE, "manual.jsonl"))
    ap.add_argument("--json")
    ap.add_argument("--fails", action="store_true", help="실패한 실행의 답을 보여 줌 (held-out 에는 쓰지 말 것)")
    a = ap.parse_args()
    qs = {x["id"]: x for x in load(a.q)}
    manual = {}
    if os.path.exists(a.manual):
        for m in load(a.manual):
            manual[(m["id"], m["rep"], m.get("label", ""))] = m
    results = [r for p in a.results for r in load(p)]
    rows = summarize(results, qs, manual)
    t = table(rows)
    print(f"{'category':16s} {'n':>3s} {'acc':>5s} {'fab':>5s} {'stop':>4s} {'steps':>5s} {'secs':>6s} {'med':>5s} {'model':>6s} {'tool':>5s}")
    for k in sorted(t, key=lambda k: (k.startswith("speed"), k == "ALL", k)):
        v = t[k]
        if k.startswith("speed"):
            w = f"{v['within']:.0%}" if v["within"] is not None else "-"
            print(f"{k:16s} {v['n']:3d} avg {v['secs']:.1f}s within-target {w} steps {v['steps']:.2f} (<=3: {v['steps_le3']:.0%})")
        else:
            print(f"{k:16s} {v['n']:3d} {v['acc']:5.0%} {v['fab']:5.0%} {v['stop']:4d} {v['steps']:5.2f} {v['secs']:6.1f} {v['secs_med']:5.1f} {v['model_s']:6.1f} {v['tool_s']:5.1f}")
    per_q = defaultdict(list)
    for x in rows:
        per_q[x["id"]].append(x)
    print("\nper-question pass:", " ".join(f"{k}:{sum(y['pass'] for y in v)}/{len(v)}" for k, v in per_q.items()))
    if a.fails:
        for x in rows:
            if not x["pass"]:
                print(f"\n--- {x['id']} rep{x['rep']} {x['reasons']} {x['secs']:.0f}s steps={x['steps']}\n{x['answer'][:400]}")
    if a.json:
        json.dump({"table": t, "rows": rows}, open(a.json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
