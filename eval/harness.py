"""평가 하네스 — 노트북에서 실행. 문제마다 에이전트를 웹 백엔드와 같은 방식(AGENT_JSON=1 하위 프로세스)으로 돌리고
원자료(답·단계·시간·전체 기록)를 JSONL 로 남긴다. 채점은 grade.py 가 따로 한다 (원자료는 그대로 보존).

시간 재기: 에이전트 코드를 고치지 않고, 에이전트가 내보내는 이벤트(\\x1e JSON 줄)가 도착한 시각으로 잰다.
  step 이벤트 → 모델 호출 시작, gen_done → 모델 응답 끝, 그다음 step(또는 프로세스 끝)까지 = 도구 실행 시간.
  finalizing → 단계 상한·반복 등으로 강제 마무리 호출 (그 뒤 프로세스 끝까지 = 마무리 모델 시간).

웹 백엔드(web/backend/main.py)·프런트(App.jsx)와 같게 맞춘 것:
  - env: AGENT_JSON=1, AGENT_MODEL, VISION_MODEL, OLLAMA_HOST, AGENT_HISTORY, AGENT_WORKSPACE, PYTHONUTF8 등
  - 첨부 이미지: task 뒤에 "[첨부 이미지 — see_image(path, question) 로 읽어라]\\n<path>"
  - 이전 대화: "나: ...\\nAI: ..." 최근 6개, 각 500자
  - 답: "=== RESULT ===" 아래 전부, 없으면 마지막 "FINAL:" 줄
쓰는 법 (노트북):
  python harness.py --q questions_v1.jsonl --split dev --reps 3 --out results\\x.jsonl --commit abc123 [--ids S1,D2]
이미 out 에 있는 (id, rep) 는 건너뛴다 → 연결이 끊겨도 같은 명령으로 이어서 돌릴 수 있다.
"""
import argparse, json, os, shutil, subprocess, sys, threading, time, datetime

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                     # %USERPROFILE%\local_llm_eval
AGENT = os.path.join(ROOT, "agent", "codeact_agent.py")
MEMORY = os.path.join(ROOT, "agent", "memory.json")   # 평가용 복사본의 파일 (사용자 웹 채팅의 local_llmgent\memory.json 과 다름)
SKILLS = os.path.join(ROOT, "agent", "skills.json")
WS = os.path.join(ROOT, "ws")
TURN_TIMEOUT = 600


def reset_state(q):
    """문제마다 깨끗한 상태: memory.json 지움, workspace 비우고 첨부 그림만 넣음"""
    for f in (MEMORY, SKILLS):
        if os.path.exists(f):
            os.remove(f)
    if os.path.isdir(WS):
        shutil.rmtree(WS, ignore_errors=True)
    os.makedirs(os.path.join(WS, "uploads"), exist_ok=True)
    if q.get("attach"):
        shutil.copy(os.path.join(HERE, "assets", os.path.basename(q["attach"])), os.path.join(WS, q["attach"]))


def run_turn(task, history, env_base):
    env = {**env_base, "AGENT_HISTORY": history}
    t0 = time.time()
    proc = subprocess.Popen([sys.executable, AGENT, task], cwd=WS, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
    killed = {"v": False}

    def _kill():
        killed["v"] = True
        proc.kill()
    timer = threading.Timer(TURN_TIMEOUT, _kill)
    timer.start()
    events, lines, result, final, in_result = [], [], [], "", False
    first_tok = None
    try:
        for line in proc.stdout:
            now = time.time() - t0
            line = line.rstrip("\n")
            if line.startswith("\x1e"):
                try:
                    ev = json.loads(line[1:])
                except json.JSONDecodeError:
                    continue
                if ev.get("t") == "tok":
                    if first_tok is None:
                        first_tok = now
                    continue  # 토큰은 너무 많음 → 기록하지 않음 (내용은 Step 출력에 있음)
                ev["_t"] = round(now, 3)
                events.append(ev)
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
    total = time.time() - t0
    answer = "\n".join(result).strip() or final
    # 단계별 시간
    steps, cur, finalizing_t = [], None, None
    for ev in events:
        t = ev.get("t")
        if t == "step":
            if cur:
                cur["tool_s"] = round(ev["_t"] - cur.get("_gen_end", ev["_t"]), 3)
                steps.append(cur)
            cur = {"n": ev["n"], "_start": ev["_t"]}
        elif t == "gen_done" and cur is not None and "_gen_end" not in cur:
            cur["_gen_end"] = ev["_t"]
            cur["model_s"] = round(ev["_t"] - cur["_start"], 3)
        elif t == "action" and cur is not None:
            cur["action"] = ev.get("d")
        elif t == "finalizing":
            finalizing_t = ev["_t"]
    if cur:
        end = finalizing_t if finalizing_t is not None else total
        if "_gen_end" in cur:
            cur["tool_s"] = round(end - cur["_gen_end"], 3)
        steps.append(cur)
    for s in steps:
        s.pop("_start", None); s.pop("_gen_end", None)
    return {
        "task": task, "history": history, "answer": answer, "exit": code, "killed": killed["v"],
        "secs": round(total, 3), "first_token_s": round(first_tok, 3) if first_tok is not None else None,
        "startup_s": events[0]["_t"] if events else None,
        "n_steps": len(steps), "steps": steps,
        "model_s": round(sum(s.get("model_s", 0) for s in steps), 3),
        "tool_s": round(sum(s.get("tool_s", 0) for s in steps), 3),
        "finalize_s": round(total - finalizing_t, 3) if finalizing_t is not None else None,
        "finalized": finalizing_t is not None,
        "images": sum(1 for e in events if e.get("t") == "caption"),
        "memory_saved": [e.get("text") for e in events if e.get("t") == "memory"],
        "events": [e for e in events if e.get("t") not in ("step", "gen_done")],
        "trace": "\n".join(lines),
    }


def main():
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser()
    ap.add_argument("--q", required=True)
    ap.add_argument("--split", default="dev")
    ap.add_argument("--reps", type=int, default=3)
    ap.add_argument("--out", required=True)
    ap.add_argument("--commit", default="unknown")
    ap.add_argument("--label", default="")
    ap.add_argument("--ids", default="")
    ap.add_argument("--env", action="append", default=[], help="KEY=VALUE (모델 설정 실험용)")
    a = ap.parse_args()
    qs = [json.loads(l) for l in open(a.q, encoding="utf-8") if l.strip()]
    qs = [x for x in qs if a.split == "all" or x["split"] == a.split]
    if a.ids:
        want = set(a.ids.split(","))
        qs = [x for x in qs if x["id"] in want]
    done = set()
    if os.path.exists(a.out):
        for l in open(a.out, encoding="utf-8"):
            try:
                r = json.loads(l)
                done.add((r["id"], r["rep"]))
            except Exception:
                pass
    env_base = {**os.environ, "AGENT_JSON": "1", "AGENT_MODEL": os.environ.get("AGENT_MODEL", "qwen3.5:9b"),
                "VISION_MODEL": os.environ.get("VISION_MODEL", "qwen3.5:9b"),
                "OLLAMA_HOST": os.environ.get("OLLAMA_HOST", "http://localhost:11434"),
                "AGENT_WORKSPACE": WS, "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1", "MPLBACKEND": "Agg", "PYTHONUTF8": "1"}
    for k in ("AGENT_INSTRUCTIONS", "AGENT_ATTACH", "AGENT_MAX_STEPS", "AGENT_HISTORY", "AGENT_NUM_CTX", "AGENT_TIMEOUT"):
        env_base.pop(k, None)  # 노트북에 남은 환경 변수가 섞이지 않게 (설정 실험은 --env 로만)
    for kv in a.env:
        k, v = kv.split("=", 1)
        env_base[k] = v
    qver = os.path.basename(a.q)
    todo = [(rep, x) for rep in range(a.reps) for x in qs if (x["id"], rep) not in done]  # 반복을 바깥에: 1회차 전체 → 2회차
    print(f"todo {len(todo)} runs", flush=True)
    for i, (rep, x) in enumerate(todo, 1):
        reset_state(x)
        turns, hist_msgs = [], []
        for ti, text in enumerate(x["turns"]):
            task = text
            if x.get("attach") and ti == 0:
                task += "\n\n[첨부 이미지 — see_image(path, question) 로 읽어라]\n" + x["attach"]
            hist = "\n".join(f"{r}: {m[:500]}" for r, m in hist_msgs[-6:]) if (x.get("history", True) and ti > 0) else ""
            r = run_turn(task, hist, env_base)
            turns.append(r)
            hist_msgs += [("나", text), ("AI", r["answer"])]
        last = turns[-1]
        rec = {"ts": datetime.datetime.now().isoformat(timespec="seconds"), "commit": a.commit, "label": a.label,
               "qset": qver, "model": env_base["AGENT_MODEL"], "vision_model": env_base["VISION_MODEL"],
               "env_extra": a.env, "id": x["id"], "split": x["split"], "category": x["category"], "rep": rep,
               "answer": last["answer"], "secs_last": last["secs"], "secs_all": round(sum(t["secs"] for t in turns), 3),
               "n_steps_last": last["n_steps"], "turns": turns}
        with open(a.out, "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        print(f"[{i}/{len(todo)}] {x['id']} rep{rep} {last['secs']:.1f}s steps={last['n_steps']} ans={last['answer'][:80]!r}", flush=True)
    print("DONE", flush=True)


if __name__ == "__main__":
    main()
