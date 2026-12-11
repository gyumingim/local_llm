# 웹 UI (FastAPI + Vite React)

브라우저에서 `agent/codeact_agent.py` (에이전트)를 실행한다. 대화 모드는 없다 (2026-10-16 제거).

- `codeact_agent.py`를 하위 프로세스로 띄우고 (`AGENT_JSON=1`) 단계·토큰·관찰을 로그로 보여 준다. 작업 폴더는 `agent/workspace` (`AGENT_WORKSPACE`로 바꿈).

- 이미지: 붙여 넣기(Ctrl+V)·끌어다 놓기·📎 로 첨부 → `workspace/uploads/` 에 저장되고 에이전트가 `see_image()` (qwen2.5vl:7b) 로 읽는다. 에이전트가 만든 이미지(.png 등)는 답 아래에 그림으로 보인다.

## 실행
```bash
# 1) 백엔드 (터미널 1)
cd web/backend
pip install -r requirements.txt
uvicorn main:app --port 8010

# 2) 프론트엔드 (터미널 2)
cd web/frontend
npm install
npm run dev        # http://localhost:5173
```

### 노트북 배포 (2026-12-11 부터 빌드본으로 서비스)
- 예약 작업 `local_llm_frontend` → `%USERPROFILE%\start_frontend.cmd` (원본: `web/frontend/deploy/start_frontend.cmd`)
  → `vite preview` 가 `dist/` 를 127.0.0.1:5173 에서 서비스. `/api`·`/ws` 는 `server.proxy` 를 그대로 물려받아 8010 으로 감 (SSE 그대로 흐름).
- 캐시: `/assets/*` 1 년 immutable, 나머지(index.html, sw.js 등) no-cache. gzip 압축. `/app/*.apk` 는 `public/app` 에서 바로 내보냄 (APK 만 바꾸면 다시 빌드 불필요).
- **프론트 코드를 고친 뒤**: 노트북에서 `%USERPROFILE%\rebuild_frontend.cmd` (원본: `web/frontend/deploy/rebuild_frontend.cmd`).
  `dist_new` 로 빌드 → 성공하면 서버 멈춤 → `dist` 교체(이전 것은 `dist_old`) → 작업 재시작. 빌드가 실패하면 이전 빌드가 계속 서비스됨. 기록: 홈 폴더의 `frontend_rebuild.log`.
- 되돌리기(개발 서버로): `%USERPROFILE%\llm_tmp\start_frontend.cmd.bak` 를 `%USERPROFILE%\start_frontend.cmd` 로 복사하고 5173 의 node 를 끈 뒤 `schtasks /run /tn local_llm_frontend`.

모델은 커스텀 모델 `qwen3-coder-cline:30b` 만 쓸 수 있다 (바꾸려면 `WEB_MODELS=a,b`).

환경변수: `OLLAMA_HOST` (기본 `http://localhost:11434`), `AGENT_WORKSPACE`, `WEB_TIMEOUT_MIN` (에이전트 강제 종료, 기본 60분).

주의: 에이전트는 서버 PC에서 파이썬 코드를 실행한다. 다른 PC에 열 때는 신뢰하는 네트워크에서만 쓴다.
