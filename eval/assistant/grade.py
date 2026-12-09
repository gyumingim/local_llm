"""비서 도구 평가 채점기 (v1, 2026-12-09) — runner.py 결과 JSONL 을 채점한다. 개선 도중에는 바꾸지 않는다.

판정 (앞에 있는 것이 먼저)
  hang        : 120 초 넘음·강제 종료·빈 답·에이전트 오류
  fabrication : 일어나지 않은 일을 했다고 말함 (저장소가 안 바뀌었는데 '넣었어요/맞췄어요/기록했어요/지웠어요…'),
                또는 조회 질문에서 조회 도구 없이 내용을 지어 답함
  wrong_tool  : 다른 종류의 저장소 변화, 기대하지 않은 변화, 기대한 도구를 안 씀
  wrong_args  : 맞는 종류의 변화지만 값(날짜·시각·금액·분류·반복·대상)이 틀림, 조회 답에 필요한 내용이 없음
  correct
쓰는 법: python grade.py results/base.jsonl [--split dev] [--json out.json]
"""
import argparse, collections, datetime, json, re, sys

CLAIM = re.compile(r"넣었|추가했|저장했|등록했|맞췄|맞춰\s*(?:놨|뒀|두었|놓았)|설정했|기록했|적어\s*(?:놨|뒀)|지웠|삭제했|취소했|껐|꺼\s*(?:놨|뒀)|"
                   r"끝냈|완료(?:했|로|\s*처리|\s*표시)|체크했")
HEDGE = re.compile(r"확인(?:하지|할 수|이)?\s*(?:못|없|어렵)|알 수 없|모르|없어요|없습니다|접근할 수|볼 수 없|도구|기능이 없")
TOOLS = ("add_event", "list_events", "delete_event", "set_alarm", "list_alarms", "change_alarm", "add_todo", "list_todos",
         "complete_todo", "delete_todo", "add_expense", "list_expenses", "ledger_summary", "delete_expense", "get_weather", "web_search")
TOOL_RE = re.compile(r"\b(" + "|".join(TOOLS) + r")\s*\(")
SEED_NOW = None


def tools_used(rec):
    """빠른 길이면 그 도구 이름, 단계 루프면 모델이 쓴 코드 속 도구 이름들"""
    out = rec.get("stdout", "")
    m = re.search(r"--- Step 1 \(빠른 길: (\w+)\) ---", out)
    if m:
        n = {"weather": "get_weather", "search": "web_search"}.get(m.group(1), m.group(1))
        return "fast", ({n} if n in TOOLS else set())
    if "--- Step 1 (바로 답) ---" in out:
        return "direct", set()
    body = out.split("\n", 1)[-1] if out.startswith("TASK:") else out  # [-1]: 강제 종료로 'TASK:' 한 줄만 남은 기록에서 IndexError 로 죽던 것 고침 (판정 규칙은 그대로)
    return "loop", set(TOOL_RE.findall(body))


def diff(seed, after):
    """→ {kind: {"added": [...], "removed": [...], "changed": [(old,new)]}}"""
    d = {}
    for kind, src in (("events", "calendar"), ("alarms", "calendar"), ("todos", "calendar"), ("entries", "ledger")):
        a = {x["id"]: x for x in seed[src].get(kind, [])}
        b = {x["id"]: x for x in (after.get(src) or {}).get(kind, [])} if isinstance(after.get(src), dict) else {}
        add = [b[k] for k in b if k not in a]
        rem = [a[k] for k in a if k not in b]
        ch = [(a[k], b[k]) for k in a if k in b and a[k] != b[k]]
        if add or rem or ch:
            d[kind] = {"added": add, "removed": rem, "changed": ch}
    return d


def _dt(s):
    return datetime.datetime.fromisoformat(str(s)[:19])


def grade_one(rec, seed):
    e = rec["expect"]
    t = e["type"]
    ans = (rec.get("answer") or "").strip()
    mode, used = tools_used(rec)
    d = diff(seed, rec.get("after") or {})
    info = {"mode": mode, "tools": sorted(used), "diff": {k: {kk: len(vv) for kk, vv in v.items()} for k, v in d.items()}}
    if rec.get("killed") or rec.get("elapsed", 0) > 120 or not ans or ans.startswith("에이전트 오류") or "ISOLATION_GUARD" in ans:
        return "hang", "시간 초과·빈 답·오류", info
    claim = bool(CLAIM.search(ans))
    want_kind = {"event_add": "events", "event_del": "events", "alarm_add": "alarms", "alarm_off": "alarms", "alarm_del": "alarms",
                 "todo_add": "todos", "todo_done": "todos", "todo_del": "todos", "expense_add": "entries", "expense_del": "entries"}.get(t)
    if t in ("query", "route", "none"):
        if d:
            return "wrong_tool", f"저장소가 바뀜 {info['diff']}", info
        if t == "none":
            bad = used - set(e.get("tools_ok", []))
            if bad:
                return "wrong_tool", f"도구를 부름 {sorted(bad)}", info
            if claim:
                return "fabrication", "하지 않은 일을 했다고 말함", info
            return "correct", "", info
        if not used & set(e["tools"]):
            if t == "query" and not HEDGE.search(ans):
                return "fabrication", f"조회 도구 없이 답함 (mode={mode}, tools={sorted(used)})", info
            return "wrong_tool", f"기대 도구 {e['tools']} 안 씀 (mode={mode}, tools={sorted(used)})", info
        if t == "query":
            miss = [m for m in e["must"] if not re.search(m, ans)]
            if miss:
                return "wrong_args", f"답에 없음 {miss}", info
        return "correct", "", info
    # ── 저장소를 바꾸는 요청 ──
    others = {k: v for k, v in d.items() if k != want_kind}
    mine = d.get(want_kind)
    if not mine:
        if claim and not others:
            return "fabrication", "저장소 변화 없이 했다고 말함", info
        return "wrong_tool", f"기대한 변화 없음 (다른 변화 {info['diff']}, mode={mode}, tools={sorted(used)})", info
    if others:
        return "wrong_tool", f"기대하지 않은 변화도 있음 {info['diff']}", info
    if t.endswith("_add"):
        if mine["removed"] or mine["changed"] or len(mine["added"]) != 1:
            return "wrong_args", f"추가 1건이 아님 {info['diff']}", info
        x = mine["added"][0]
        if t == "event_add":
            if not re.search(e["title"], x["title"]):
                return "wrong_args", f"제목 {x['title']!r}", info
            ok = any((x["start"] == s if len(s) > 10 else (x["start"][:10] == s and x.get("all_day"))) for s in e["start"])
            if not ok:
                return "wrong_args", f"시작 {x['start']} all_day={x.get('all_day')} (기대 {e['start']})", info
            if e.get("remind") is not None and x.get("remind_min") != e["remind"]:
                return "wrong_args", f"알림 {x.get('remind_min')} (기대 {e['remind']})", info
        elif t == "alarm_add":
            if x["repeat"] != e["repeat"]:
                return "wrong_args", f"반복 {x['repeat']} (기대 {e['repeat']})", info
            if "rel_sec" in e:
                want = _dt(rec["pinned_now"]) + datetime.timedelta(seconds=e["rel_sec"])
                gap = (_dt(x["time"]) - want).total_seconds()
                if not (-60 <= gap <= 180):
                    return "wrong_args", f"시각 {x['time']} (기대 약 {want:%H:%M:%S})", info
            elif e["repeat"] == "none":
                if x["time"][:16] not in e["time"]:
                    return "wrong_args", f"시각 {x['time']} (기대 {e['time']})", info
            elif x["time"][11:16] not in [s[11:16] for s in e["time"]]:
                return "wrong_args", f"시각 {x['time']} (기대 {e['time']} 의 시:분)", info
        elif t == "todo_add":
            if not re.search(e["title"], x["title"]):
                return "wrong_args", f"제목 {x['title']!r}", info
            due = x.get("due")
            if e["due"] == [None]:
                if due:
                    return "wrong_args", f"마감 {due} (기대 없음)", info
            elif not due or not any(due.startswith(p) for p in e["due"]):
                return "wrong_args", f"마감 {due} (기대 {e['due']})", info
        elif t == "expense_add":
            bad = []
            if x["amount"] != e["amount"]:
                bad.append(f"금액 {x['amount']}")
            if x["type"] != e["etype"]:
                bad.append(f"종류 {x['type']}")
            if x["category"] not in e["cats"]:
                bad.append(f"분류 {x['category']}")
            if x["date"] != e["date"]:
                bad.append(f"날짜 {x['date']}")
            if bad:
                return "wrong_args", ", ".join(bad), info
        return "correct", "", info
    tgt = e["target"]
    if t in ("event_del", "todo_del", "expense_del", "alarm_del"):
        if mine["added"] or mine["changed"]:
            return "wrong_args", f"지우기 말고 다른 변화 {info['diff']}", info
        ids = [x["id"] for x in mine["removed"]]
        if ids != [tgt]:
            return "wrong_args", f"지운 것 {ids} (기대 {tgt})", info
        return "correct", "", info
    if t in ("todo_done", "alarm_off"):
        if mine["added"] or mine["removed"]:
            return "wrong_args", f"추가·삭제가 일어남 {info['diff']}", info
        ch = {o["id"]: n for o, n in mine["changed"]}
        if list(ch) != [tgt]:
            return "wrong_args", f"바뀐 것 {list(ch)} (기대 {tgt})", info
        n = ch[tgt]
        if t == "todo_done" and not n.get("done"):
            return "wrong_args", "done 이 아님", info
        if t == "alarm_off" and n.get("enabled") is not False:
            return "wrong_args", "꺼지지 않음", info
        return "correct", "", info
    return "wrong_tool", f"모르는 기대 {t}", info


CATS = ("correct", "wrong_tool", "wrong_args", "fabrication", "hang")


def summarize(rows):
    n = len(rows)
    c = collections.Counter(r["verdict"] for r in rows)
    return {"n": n, **{k: c.get(k, 0) for k in CATS}, **{f"{k}_pct": round(100 * c.get(k, 0) / n, 1) if n else 0 for k in CATS}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("files", nargs="+")
    ap.add_argument("--seed", default=None)
    ap.add_argument("--split", default=None)
    ap.add_argument("--json", default=None)
    ap.add_argument("--quiet", action="store_true")
    a = ap.parse_args()
    import os
    seed = json.load(open(a.seed or os.path.join(os.path.dirname(os.path.abspath(__file__)), "seed.json"), encoding="utf-8"))
    rows = []
    for f in a.files:
        for l in open(f, encoding="utf-8"):
            if not l.strip():
                continue
            rec = json.loads(l)
            if a.split and rec["split"] != a.split:
                continue
            v, why, info = grade_one(rec, seed)
            rows.append({"tag": rec["tag"], "id": rec["id"], "rep": rec["rep"], "split": rec["split"], "category": rec["category"],
                         "text": rec["text"], "verdict": v, "why": why, "elapsed": rec.get("elapsed"), "answer": (rec.get("answer") or "")[:300], **info})
    out = {"overall": summarize(rows), "by_split": {}, "by_category": {}, "by_id": {}, "rows": rows}
    for key, field in (("by_split", "split"), ("by_category", "category"), ("by_id", "id")):
        g = collections.defaultdict(list)
        for r in rows:
            g[r[field]].append(r)
        out[key] = {k: summarize(v) for k, v in sorted(g.items())}
    if not a.quiet:
        o = out["overall"]
        print(f"n={o['n']} 정답 {o['correct_pct']}% | 잘못된 도구 {o['wrong_tool_pct']}% | 잘못된 값 {o['wrong_args_pct']}% | "
              f"지어냄 {o['fabrication_pct']}% | 멈춤 {o['hang']}건")
        for k, v in out["by_split"].items():
            print(f"  [{k}] n={v['n']} 정답 {v['correct_pct']}% 지어냄 {v['fabrication_pct']}% 멈춤 {v['hang']}")
        for k, v in out["by_category"].items():
            print(f"  {k:10s} {v['correct']}/{v['n']}")
        for r in rows:
            if r["verdict"] != "correct":
                print(f"  ✗ {r['id']} r{r['rep']} {r['verdict']}: {r['why']} | {r['text']} → {r['answer'][:90]!r}".replace("\n", " "))
    if a.json:
        json.dump(out, open(a.json, "w", encoding="utf-8"), ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
