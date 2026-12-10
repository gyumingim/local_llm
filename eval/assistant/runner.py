"""비서 도구 평가 runner — 노트북에서 실행. 사용자의 진짜 data\\calendar.json·ledger.json 은 건드리지 않는다.

격리
- 에이전트 코드는 %USERPROFILE%\\llm_eval\\code_<tag>\\agent 복사본에서 돈다 (memory.json·skills.json 도 그 안).
  그래서 환경변수가 없어도 기본 저장 위치가 code_<tag>\\data 라 진짜 data 폴더에 닿지 않는다.
- CALENDAR_FILE·LEDGER_FILE 을 %USERPROFILE%\\llm_eval\\data_<tag>\\ 로 주고, 문제마다 seed.json 으로 다시 만든다.
- 시작 전·끝난 뒤 진짜 data 파일 md5 를 기록한다 (isolation.json).

시계 고정
- 에이전트를 이 파일의 --pin 모드로 띄운다: datetime.now / date.today / time.localtime() 를
  seed.json 의 now (2026-12-10 09:30) 에서 시작해 실제 흐른 시간만큼 가게 바꾼 뒤 codeact_agent.py 를 __main__ 으로 실행.
  (time.time 은 안 바꿈 — 시간 제한·잠금 파일 계산이 그대로 맞게)

쓰는 법: python runner.py --tag base --split dev --reps 3 [--ids D01,D02] [--questions questions_real.jsonl]
결과: llm_eval\\results\\<tag>.jsonl (이미 있는 (id, rep) 는 건너뜀)
"""
import argparse, datetime, hashlib, json, os, shutil, subprocess, sys, threading, time

HERE = os.path.dirname(os.path.abspath(__file__))
HOME = os.path.expandvars(r"%USERPROFILE%")
EVAL = os.path.join(HOME, "llm_eval")
REAL_DATA = os.path.join(HOME, "local_llm", "data")
TIMEOUT = 125  # 120 초 넘으면 채점에서 멈춤으로 봄


def pin_main():
    """--pin <now> <agent.py> <task> : 시계를 고정하고 에이전트 실행"""
    now_s, agent, task = sys.argv[2], sys.argv[3], sys.argv[4]
    for k in ("CALENDAR_FILE", "LEDGER_FILE"):  # 안전 장치: 평가 폴더가 아니면 실행하지 않음
        p = os.path.abspath(os.environ.get(k, ""))
        if not p.lower().startswith(os.path.abspath(EVAL).lower() + os.sep):
            print(f"\n=== RESULT ===\nISOLATION_GUARD {k}={p!r}")
            sys.exit(3)
    import datetime as D
    import time as T
    fixed = D.datetime.fromisoformat(now_s)
    t0 = T.time()
    real_dt = D.datetime

    class FDT(real_dt):
        @classmethod
        def now(cls, tz=None):
            v = fixed + D.timedelta(seconds=T.time() - t0)
            return cls(v.year, v.month, v.day, v.hour, v.minute, v.second, v.microsecond)

        @classmethod
        def today(cls):
            return cls.now()

    class FD(D.date):
        @classmethod
        def today(cls):
            v = fixed + D.timedelta(seconds=T.time() - t0)
            return cls(v.year, v.month, v.day)

    D.datetime, D.date = FDT, FD
    off = T.mktime(fixed.timetuple()) - t0
    _lt = T.localtime
    T.localtime = lambda secs=None: _lt(T.time() + off if secs is None else secs)
    sys.path.insert(0, os.path.dirname(os.path.abspath(agent)))
    sys.argv = [agent, task]
    import runpy
    runpy.run_path(agent, run_name="__main__")


def md5(p):
    try:
        return hashlib.md5(open(p, "rb").read()).hexdigest()
    except OSError:
        return None


def real_hashes():
    return {f: md5(os.path.join(REAL_DATA, f)) for f in ("calendar.json", "ledger.json")}


def write_seed(seed, cal, led):
    for p in (cal, led):
        for x in (p, p + ".lock"):
            if os.path.exists(x):
                os.remove(x)
    json.dump(seed["calendar"], open(cal, "w", encoding="utf-8"), ensure_ascii=False)
    json.dump(seed["ledger"], open(led, "w", encoding="utf-8"), ensure_ascii=False)


def read_json(p):
    try:
        return json.load(open(p, encoding="utf-8"))
    except Exception as e:
        return {"_error": str(e)}


def run_one(q, seed, code_dir, data_dir, ws):
    cal, led = os.path.join(data_dir, "calendar.json"), os.path.join(data_dir, "ledger.json")
    write_seed(seed, cal, led)
    for f in ("memory.json", "skills.json"):
        p = os.path.join(code_dir, "agent", f)
        if os.path.exists(p):
            os.remove(p)
    shutil.rmtree(ws, ignore_errors=True)
    os.makedirs(ws, exist_ok=True)
    env = {**os.environ, "AGENT_JSON": "1", "AGENT_MODEL": "qwen3.5:9b", "OLLAMA_HOST": "http://127.0.0.1:11434",
           "AGENT_HISTORY": "", "AGENT_INSTRUCTIONS": "", "AGENT_WORKSPACE": ws, "CALENDAR_FILE": cal, "LEDGER_FILE": led,
           "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1", "PYTHONUTF8": "1"}
    agent = os.path.join(code_dir, "agent", "codeact_agent.py")
    t0 = time.time()
    proc = subprocess.Popen([sys.executable, os.path.abspath(__file__), "--pin", seed["now"], agent, q["text"]], cwd=ws, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
    killed = {"v": False}

    def _kill():
        killed["v"] = True
        proc.kill()
    timer = threading.Timer(TIMEOUT, _kill)
    timer.start()
    lines, events, result, in_result, final = [], [], [], False, ""
    try:
        for line in proc.stdout:
            line = line.rstrip("\n")
            if line.startswith("\x1e"):
                try:
                    ev = json.loads(line[1:])
                except json.JSONDecodeError:
                    continue
                if ev.get("t") != "tok":
                    events.append({**ev, "_t": round(time.time() - t0, 2)})
                continue
            lines.append(line)
            if in_result:
                result.append(line)
            elif line.startswith("=== RESULT ==="):
                in_result = True
            elif line.startswith("FINAL:"):
                final = line[6:].strip()
        code = proc.wait()
    finally:
        timer.cancel()
    return {"elapsed": round(time.time() - t0, 2), "killed": killed["v"], "exit": code,
            "answer": "\n".join(result).strip() or final, "stdout": "\n".join(lines)[-12000:], "events": events[:200],
            "after": {"calendar": read_json(cal), "ledger": read_json(led)}}


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser()
    ap.add_argument("--tag", required=True)
    ap.add_argument("--split", default="dev")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--ids", default="")
    ap.add_argument("--code", default="", help="code_<x> 폴더 이름 (기본 code_<tag>)")
    ap.add_argument("--questions", default="questions.jsonl", help="문항 파일 (runner.py 옆, 기본 questions.jsonl)")
    a = ap.parse_args()
    seed = json.load(open(os.path.join(HERE, "seed.json"), encoding="utf-8"))
    qs = [json.loads(l) for l in open(os.path.join(HERE, a.questions), encoding="utf-8") if l.strip()]
    qs = [q for q in qs if a.split == "all" or q["split"] == a.split]
    if a.ids:
        want = set(a.ids.split(","))
        qs = [q for q in qs if q["id"] in want]
    code_dir = os.path.join(EVAL, a.code or f"code_{a.tag}")
    data_dir = os.path.join(EVAL, f"data_{a.tag}")
    ws = os.path.join(EVAL, f"ws_{a.tag}")
    os.makedirs(data_dir, exist_ok=True)
    os.makedirs(os.path.join(EVAL, "results"), exist_ok=True)
    out = os.path.join(EVAL, "results", f"{a.tag}.jsonl")
    done = set()
    if os.path.exists(out):
        for l in open(out, encoding="utf-8"):
            try:
                o = json.loads(l)
                done.add((o["id"], o["rep"]))
            except Exception:
                pass
    agent_md5 = hashlib.md5(open(os.path.join(code_dir, "agent", "codeact_agent.py"), "rb").read().replace(b"\r", b"")).hexdigest()
    iso = {"tag": a.tag, "before": real_hashes(), "before_at": datetime.datetime.now().isoformat(timespec="seconds")}
    print("real data md5 before", iso["before"], "agent md5", agent_md5, flush=True)
    n = 0
    total = len(qs) * a.reps
    for rep in range(a.reps):
        for q in qs:
            n += 1
            if (q["id"], rep) in done:
                continue
            started = datetime.datetime.now().isoformat(timespec="seconds")
            r = run_one(q, seed, code_dir, data_dir, ws)
            rec = {"tag": a.tag, "id": q["id"], "rep": rep, "split": q["split"], "category": q["category"], "text": q["text"],
                   "expect": q["expect"], "pinned_now": seed["now"], "started": started, "agent_md5": agent_md5, **r}
            with open(out, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
            print(f"[{n}/{total}] {q['id']} r{rep} {r['elapsed']}s {r['answer'][:60]!r}".replace("\n", " "), flush=True)
    iso["after"] = real_hashes()
    iso["after_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    iso["unchanged"] = iso["before"] == iso["after"]
    with open(os.path.join(EVAL, "results", f"{a.tag}.isolation.json"), "w", encoding="utf-8") as fh:
        json.dump(iso, fh, ensure_ascii=False, indent=1)
    print("ISOLATION", json.dumps(iso, ensure_ascii=False), flush=True)
    print("DONE", flush=True)


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "--pin":
        pin_main()
    else:
        main()
