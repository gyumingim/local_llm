@echo off
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"
set "AGENT_MODEL=qwen3.5:9b"
set "VISION_MODEL=qwen3.5:9b"
set "OLLAMA_HOST=http://localhost:11434"
cd /d %USERPROFILE%\local_llm_eval\eval
"%PY%" -u harness.py --q questions_v1.jsonl %*
