# 노트북에서 에이전트를 웹과 같은 방식(task 문장 + 첨부 안내)으로 돌리고 시간·출력을 남김
import json, os, subprocess, sys, time
A = os.path.expanduser(r"~\local_llm\agent")
PY = sys.executable
NEW = "\n\n[첨부 이미지 — 글자·문제는 ocr(path), 장면·그림 설명은 see_image(path, question) 로 읽어라]\n"
OLD = "\n\n[첨부 이미지 — see_image(path, question) 로 읽어라]\n"
runs = [("read_new", "codeact_agent.py", "이 사진 글자 읽어줘" + NEW + "uploads/ocrtest_mixed.png"),
        ("read_old", "codeact_agent_old.py", "이 사진 글자 읽어줘" + OLD + "uploads/ocrtest_mixed.png")]
for p in ["p1_equation", "p2_word", "p3_english_mc", "p4_percent", "p5_fraction", "p6_korean_mc"]:
    runs.append((p, "codeact_agent.py", "이 문제 풀어줘" + NEW + f"uploads/{p}.jpg"))
only = sys.argv[1:]
env = dict(os.environ, OLLAMA_HOST="http://localhost:11434", AGENT_MODEL="qwen3.5:9b", VISION_MODEL="qwen3.5:9b",
           PYTHONIOENCODING="utf-8", AGENT_JSON="1")
os.makedirs("agent_runs", exist_ok=True)
for name, script, task in runs:
    if only and name not in only:
        continue
    t = time.perf_counter()
    p = subprocess.run([PY, os.path.join(A, script), task], cwd=A, env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=900)
    dt = time.perf_counter() - t
    open(f"agent_runs/{name}.log", "w", encoding="utf-8").write(p.stdout + "\n--stderr--\n" + p.stderr)
    print(f"{name}: {dt:.0f}s rc={p.returncode}", flush=True)
