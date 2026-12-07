# 같은 7장으로 옛 방식(see_image, 비전 LLM) 측정 — bench.py 와 같은 결과 형식
import json, os, sys, time
sys.path.insert(0, os.path.expanduser(r"~\local_llm\agent"))
os.environ.setdefault("OLLAMA_HOST", "http://localhost:11434"); os.environ.setdefault("VISION_MODEL", "qwen3.5:9b")
import codeact_agent as ca
d = sys.argv[1] if len(sys.argv) > 1 else "imgs"; res, warm = {}, {}
Q = "이 이미지의 글자를 줄마다 그대로 옮겨 적어줘. 설명은 쓰지 마."
for f in sorted(x for x in os.listdir(d) if x.endswith((".png", ".jpg"))):
    t = time.perf_counter(); r = ca._see_image(os.path.join(d, f), Q); warm[f] = time.perf_counter() - t
    res[f] = r.split("\n"); print(f, round(warm[f], 1), flush=True)
json.dump({"engine": "see_image(qwen3.5:9b)", "cold_s": list(warm.values())[0], "warm_s": warm, "text": res}, open((sys.argv[2] if len(sys.argv) > 2 else "res_vision.json"), "w", encoding="utf-8"), ensure_ascii=False, indent=1)
