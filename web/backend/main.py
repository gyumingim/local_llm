# 로컬 LLM 웹 서버 (FastAPI)
# - /api/models : Ollama 모델 목록
# - /api/agent  : agent/codeact_agent.py 를 하위 프로세스로 실행하고 이벤트를 SSE 로 흘림 (VS Code 확장과 같은 방식)
# - /api/upload : 첨부(이미지·문서)를 workspace/uploads 에 저장
# - /api/file   : workspace 파일 내려주기 (미리보기·다운로드)
# - /ws/...     : workspace 를 정적 파일로 (HTML 결과물 미리보기 — 격리된 sandbox 로만 실행)
# - /api/memory : 에이전트가 remember() 로 저장한 기억 보기·지우기
# - /api/stop/{run_id} : 실행 중인 에이전트 중단
# - /api/events, /api/alarms (GET·POST·PATCH·DELETE), /api/alarms/upcoming?hours=48 : 일정·알람 (data/calendar.json)
# - /api/todos (GET?status=all|open|done · POST · PATCH · DELETE) : 할 일 (같은 파일)
# - /api/ledger (GET?month=|start=&end=&type=&category= · POST {text} 또는 값 · PATCH · DELETE), /api/ledger/summary?month=YYYY-MM : 가계부 (data/ledger.json)
# - /api/auth/* : 구글 로그인 (auth.py — GOOGLE_CLIENT_ID 가 있을 때만 켜짐, 켜지면 다른 /api/* 는 로그인 필요)
# - /api/push/* : 웹 푸시 구독 + 20초마다 알람·일정 알림 보내기 (push.py)
# 실행: cd web/backend && uvicorn main:app --port 8010
import base64
import json
import os
import re
import subprocess
import sys
import threading
import time
import urllib.request
import uuid

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

OLLAMA_HOST = (os.environ.get("OLLAMA_HOST") or "http://localhost:11434").rstrip("/")
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
CODEACT = os.path.join(ROOT, "agent", "codeact_agent.py")
MEMORY_FILE = os.path.join(ROOT, "agent", "memory.json")  # codeact_agent.MEMORY_FILE 과 같은 파일
WORKSPACE = os.path.abspath(os.environ.get("AGENT_WORKSPACE") or os.path.join(ROOT, "agent", "workspace"))
UPLOADS = os.path.join(WORKSPACE, "uploads")
os.makedirs(WORKSPACE, exist_ok=True)
# 웹에서 쓸 수 있는 모델 = 우리가 만든 커스텀 모델만 (SETUP.md 의 ollama create). 쉼표로 여러 개 지정 가능
ALLOWED = [m.strip() for m in os.environ.get("WEB_MODELS", "qwen3-coder-cline:30b").split(",") if m.strip()]
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")
DOC_EXT = (".pdf", ".csv", ".tsv", ".xlsx", ".xls", ".docx", ".pptx", ".hwp", ".hwpx", ".txt", ".md", ".json",
           ".py", ".js", ".ts", ".html", ".css", ".log", ".xml", ".yaml", ".yml", ".sql")
FEEDBACK_FILE = os.path.join(ROOT, "agent", "feedback.jsonl")  # 답 평가 (좋아요·싫어요) — 나중에 모델 개선 자료
sys.path.insert(0, os.path.join(ROOT, "agent"))
import file_tools  # noqa: E402  여러 형식 미리보기 (에이전트와 같은 코드)
import calendar_store  # noqa: E402  일정·알람 저장소 (에이전트와 같은 코드·같은 파일)
import ledger_store  # noqa: E402  가계부 저장소 (에이전트와 같은 코드·같은 파일)
from datetime import datetime  # noqa: E402
import asyncio  # noqa: E402
import contextlib  # noqa: E402
import auth  # noqa: E402  구글 로그인
import push  # noqa: E402  웹 푸시
MAX_UPLOAD = 20 * 1024 * 1024
push.PUBLIC_SUB = auth.PUBLIC_URL


@contextlib.asynccontextmanager
async def lifespan(_app):
    task = asyncio.create_task(push.sender_loop())  # 탭을 닫아도 오는 알람 (구독한 브라우저가 있을 때만 일함)
    try:
        yield
    finally:
        task.cancel()


app = FastAPI(title="local_llm web", lifespan=lifespan)
app.include_router(auth.router)
app.include_router(push.router)
RUNS: dict[str, subprocess.Popen] = {}  # 실행 중인 에이전트 (중단용)


@app.middleware("http")
async def sandbox_workspace(request: Request, call_next):
    """에이전트가 만든 HTML 은 이 앱과 다른 출처(sandbox)로만 실행 — 새 탭으로 직접 열어도 /api 를 건드릴 수 없게."""
    resp = await call_next(request)
    if request.url.path.startswith("/ws/"):
        resp.headers["Content-Security-Policy"] = "sandbox allow-scripts allow-forms allow-modals allow-popups allow-downloads"
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.middleware("http")
async def require_login(request: Request, call_next):
    """로그인이 켜져 있으면 /api/auth/* 밖의 /api/* 는 세션 쿠키가 있어야 함 (채팅 SSE·캘린더 포함)"""
    if auth.needs_login(request.url.path) and request.method != "OPTIONS" and not auth.current_user(request):
        return auth.unauthorized()
    return await call_next(request)


def snapshot():
    """workspace 파일별 수정 시각 (에이전트가 만든·고친 파일을 찾는 데 씀)."""
    out = {}
    for d, dirs, files in os.walk(WORKSPACE):
        dirs[:] = [x for x in dirs if x not in ("__pycache__", ".git", "node_modules")]
        for n in files:
            p = os.path.join(d, n)
            try:
                out[p] = os.path.getmtime(p)
            except OSError:
                pass
    return out


def changed_files(before):
    files = []
    for p, mt in sorted(snapshot().items()):
        if before.get(p) == mt:
            continue
        rel = os.path.relpath(p, WORKSPACE).replace("\\", "/")
        if p.lower().endswith(IMAGE_EXT):
            files.append({"path": rel, "image": True})
            continue
        try:
            with open(p, encoding="utf-8") as fh:
                content = fh.read(60000)
        except (OSError, UnicodeDecodeError):
            content = "(텍스트 파일 아님)"
        files.append({"path": rel, "content": content})
    return files


def in_workspace(rel):
    """workspace 밖으로 나가는 경로 (../ 등) 차단."""
    p = os.path.abspath(os.path.join(WORKSPACE, rel))
    if os.path.commonpath([p, WORKSPACE]) != WORKSPACE:
        raise HTTPException(400, "workspace 밖 경로")
    return p


def sse(obj):
    return "data: " + json.dumps(obj, ensure_ascii=False) + "\n\n"


class AgentReq(BaseModel):
    model: str
    task: str
    history: str = ""
    images: list[str] = []  # /api/upload 가 돌려준 workspace 상대 경로 (이미지)
    files: list[str] = []   # 같은 방식의 문서 첨부 (pdf·csv·xlsx·docx·hwp …)
    knowledge: list[str] = []  # 프로젝트 자료 (필요할 때 읽을 참고 파일)
    instructions: str = ""  # 설정 화면의 사용자 지침


class UploadReq(BaseModel):
    name: str
    data: str  # base64 (data URL 앞부분 있어도 됨)


@app.get("/api/models")
def models():
    try:
        with urllib.request.urlopen(OLLAMA_HOST + "/api/tags", timeout=5) as r:
            names = [m["name"] for m in json.load(r)["models"]]
    except Exception as e:
        raise HTTPException(502, f"Ollama 연결 실패 ({OLLAMA_HOST}): {e}")
    return {"models": [n for n in ALLOWED if n in names], "workspace": WORKSPACE}


def check_model(model):
    if model not in ALLOWED:
        raise HTTPException(403, f"허용되지 않은 모델: {model} (허용: {', '.join(ALLOWED)})")


@app.post("/api/upload")
def upload(req: UploadReq):
    stem, ext = os.path.splitext(os.path.basename(req.name) or "file")
    if ext.lower() not in IMAGE_EXT + DOC_EXT:
        raise HTTPException(400, f"올릴 수 없는 형식 ({ext}). 가능: {', '.join(IMAGE_EXT + DOC_EXT)}")
    try:
        raw = base64.b64decode(req.data.split(",", 1)[-1], validate=True)
    except Exception:
        raise HTTPException(400, "base64 아님")
    if len(raw) > MAX_UPLOAD:
        raise HTTPException(413, "20 MB 넘음")
    os.makedirs(UPLOADS, exist_ok=True)
    stem = re.sub(r"[^\w.-]", "_", stem)[:40] or "file"
    name = f"{time.strftime('%m%d_%H%M%S')}_{stem}{ext.lower()}"
    with open(os.path.join(UPLOADS, name), "wb") as fh:
        fh.write(raw)
    return {"path": f"uploads/{name}", "image": ext.lower() in IMAGE_EXT}


@app.get("/api/file")
def get_file(path: str, download: bool = False):
    p = in_workspace(path)
    if not os.path.isfile(p):
        raise HTTPException(404, "파일 없음")
    # download=1 이면 브라우저가 열지 않고 내려받게 (Content-Disposition: attachment)
    return FileResponse(p, filename=os.path.basename(p) if download else None)


@app.get("/api/preview")
def get_preview(path: str):
    """결과물 창 미리보기 — 표(csv·xlsx), 글(docx·pptx·hwp·코드), pdf·이미지는 종류만"""
    return file_tools.preview(in_workspace(path))


class FeedbackReq(BaseModel):
    rating: int  # 1 좋아요, -1 싫어요
    task: str = ""
    answer: str = ""
    model: str = ""
    # 👎 때만 채움 (없어도 됨 — 옛 앱과 호환)
    fid: str = ""        # 한 번의 👎 묶음 id — 나중에 온 의견(comment)이 같은 fid 로 붙음
    run_id: str = ""
    steps: int = 0
    calls: list[str] = []  # 모델이 부른 도구 줄 (이름·인자)
    trace: str = ""      # 작업 기록 요약 (~4KB)
    comment: str = ""    # "뭐가 틀렸어요?" 한 줄
    client_at: str = ""


@app.post("/api/feedback")
def feedback(req: FeedbackReq):
    d = req.model_dump()
    d["calls"] = [str(c)[:200] for c in d["calls"][:30]]
    d["trace"] = d["trace"][:5000]
    d["comment"] = d["comment"][:1000]
    d = {k: v for k, v in d.items() if v not in ("", 0, []) or k in ("rating", "task", "answer", "model")}
    with open(FEEDBACK_FILE, "a", encoding="utf-8") as fh:
        fh.write(json.dumps({**d, "at": time.strftime("%Y-%m-%d %H:%M:%S")}, ensure_ascii=False) + "\n")
    return {"ok": True}


@app.get("/api/feedback/recent")
def feedback_recent(n: int = 50):
    """최근 👎 만 (새 것 먼저) — 같은 fid 로 나중에 온 의견은 원래 항목에 붙임. 로그인 필요 (require_login 미들웨어)"""
    rows = []
    try:
        with open(FEEDBACK_FILE, encoding="utf-8") as fh:
            for line in fh:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
    except OSError:
        pass
    items, by_fid = [], {}
    for r in rows:
        if r.get("rating") != -1:
            continue
        fid = r.get("fid")
        if fid and fid in by_fid and r.get("comment"):
            by_fid[fid]["comment"] = r["comment"]
            continue
        items.append(r)
        if fid:
            by_fid[fid] = r
    n = max(1, min(n, 500))
    return {"items": items[::-1][:n], "total": len(items)}


@app.get("/api/memory")
def get_memory():
    try:
        with open(MEMORY_FILE, encoding="utf-8") as fh:
            return {"items": json.load(fh)}
    except (OSError, ValueError):
        return {"items": []}


@app.delete("/api/memory/{idx}")
def delete_memory(idx: int):
    items = get_memory()["items"]
    if not 0 <= idx < len(items):
        raise HTTPException(404, "없는 항목")
    items.pop(idx)
    with open(MEMORY_FILE, "w", encoding="utf-8") as fh:
        json.dump(items, fh, ensure_ascii=False, indent=1)
    return {"items": items}


# ── 일정·알람 (agent/calendar_store.py — 에이전트와 같은 파일 data/calendar.json) ──
# 시각은 모두 이 PC 현지 시각 "YYYY-MM-DDTHH:MM". 나중에 안드로이드 앱(Capacitor)이 네이티브 알람을 거는 데 씀 → 모양을 바꾸지 말 것
class EventIn(BaseModel):
    title: str | None = None
    start: str | None = None
    end: str | None = None
    all_day: bool | None = None
    note: str | None = None
    remind_min: int | None = None


class AlarmIn(BaseModel):
    time: str | None = None
    label: str | None = None
    repeat: str | None = None  # none | daily | weekdays | weekly
    days: list[int] | None = None  # weekly 요일 (0=월 … 6=일)
    enabled: bool | None = None


def _cal_call(fn, *a, **kw):
    try:
        return fn(*a, **kw)
    except (ValueError, TypeError, KeyError) as e:
        raise HTTPException(400, f"값이 잘못됨: {e}")
    except TimeoutError as e:
        raise HTTPException(503, str(e))


@app.get("/api/events")
def events_list(start: str | None = None, end: str | None = None):
    return {"events": _cal_call(calendar_store.list_events, start, end)}


@app.post("/api/events")
def events_add(ev: EventIn):
    if not ev.start:
        raise HTTPException(400, "start 가 필요함")
    return _cal_call(calendar_store.add_event, **ev.model_dump(exclude_none=True))


@app.patch("/api/events/{eid}")
def events_patch(eid: str, ev: EventIn):
    out = _cal_call(calendar_store.update_event, eid, **ev.model_dump(exclude_unset=True))
    if out is None:
        raise HTTPException(404, "없는 일정")
    return out


@app.delete("/api/events/{eid}")
def events_delete(eid: str):
    if not _cal_call(calendar_store.delete_event, eid):
        raise HTTPException(404, "없는 일정")
    return {"ok": True}


@app.get("/api/alarms")
def alarms_list():
    return {"alarms": _cal_call(calendar_store.list_alarms)}


@app.get("/api/alarms/upcoming")
def alarms_upcoming(hours: float = 48, past_min: int = 0):
    """hours 안에 울릴 알람(반복 펼침)과 일정 알림 — [{kind: alarm|event, id, label, fire_at, epoch, ...}]
    past_min: 이만큼 지난 것도 포함 (웹 화면이 놓친 알람을 울리는 데 씀)"""
    hours = max(0.0, min(hours, 24 * 31))
    return {"now": calendar_store.fmt_dt(datetime.now()), "items": _cal_call(calendar_store.upcoming, hours, max(0, min(past_min, 1440)))}


@app.post("/api/alarms")
def alarms_add(a: AlarmIn):
    if not a.time:
        raise HTTPException(400, "time 이 필요함")
    return _cal_call(calendar_store.add_alarm, **a.model_dump(exclude_none=True))


@app.patch("/api/alarms/{aid}")
def alarms_patch(aid: str, a: AlarmIn):
    out = _cal_call(calendar_store.update_alarm, aid, **a.model_dump(exclude_unset=True))
    if out is None:
        raise HTTPException(404, "없는 알람")
    return out


@app.delete("/api/alarms/{aid}")
def alarms_delete(aid: str):
    if not _cal_call(calendar_store.delete_alarm, aid):
        raise HTTPException(404, "없는 알람")
    return {"ok": True}


class TodoIn(BaseModel):
    title: str | None = None
    done: bool | None = None
    due: str | None = None  # "YYYY-MM-DDTHH:MM" | "YYYY-MM-DD" | "" (지움)
    remind: bool | None = None
    note: str | None = None


@app.get("/api/todos")
def todos_list(status: str = "all"):
    return {"todos": _cal_call(calendar_store.list_todos, status if status in ("all", "open", "done") else "all")}


@app.post("/api/todos")
def todos_add(t: TodoIn):
    if not (t.title or "").strip():
        raise HTTPException(400, "title 이 필요함")
    return _cal_call(calendar_store.add_todo, **t.model_dump(exclude_none=True))


@app.patch("/api/todos/{tid}")
def todos_patch(tid: str, t: TodoIn):
    out = _cal_call(calendar_store.update_todo, tid, **t.model_dump(exclude_unset=True))
    if out is None:
        raise HTTPException(404, "없는 할 일")
    return out


@app.delete("/api/todos/{tid}")
def todos_delete(tid: str):
    if not _cal_call(calendar_store.delete_todo, tid):
        raise HTTPException(404, "없는 할 일")
    return {"ok": True}


class LedgerIn(BaseModel):
    text: str | None = None      # 한 줄 입력 "점심 9000" — 서버가 에이전트와 같은 코드로 금액·분류·날짜를 읽음
    date: str | None = None
    type: str | None = None      # expense | income
    amount: int | str | None = None
    category: str | None = None
    memo: str | None = None


@app.get("/api/ledger")
def ledger_list(month: str | None = None, start: str | None = None, end: str | None = None,
                type: str | None = None, category: str | None = None):
    if month and re.fullmatch(r"\d{4}-\d{2}", month):
        start, end = _cal_call(ledger_store.month_range, month)
    return {"entries": _cal_call(ledger_store.list_entries, start, end, type if type in ("expense", "income") else None, category or None)}


@app.get("/api/app/download")
def app_download():
    # 안드로이드 앱 받기. vite 정적 파일은 .apk 형식을 몰라서 폰이 .zip 으로 받음 → 형식을 붙여 내려줌
    p = os.path.join(ROOT, "web", "frontend", "public", "app", "bisu.apk")
    if not os.path.isfile(p):
        raise HTTPException(404, "APK 가 아직 없습니다")
    return FileResponse(p, media_type="application/vnd.android.package-archive", filename="bisu.apk")


@app.get("/api/ledger/summary")
def ledger_summary(month: str | None = None):
    if month and not re.fullmatch(r"\d{4}-\d{2}", month):
        raise HTTPException(400, "month 는 YYYY-MM")
    return _cal_call(ledger_store.summary, month)


@app.post("/api/ledger")
def ledger_add(e: LedgerIn):
    fields = e.model_dump(exclude_none=True)
    text = (fields.pop("text", "") or "").strip()
    if text:
        try:
            parsed = ledger_store.parse_quick(text)
        except ValueError:
            raise HTTPException(400, "금액을 찾지 못했어요 (예: 점심 9000)")
        fields = {**parsed, **fields}
    if not fields.get("amount"):
        raise HTTPException(400, "amount 또는 text 가 필요함")
    return _cal_call(ledger_store.add_entry, **fields)


@app.patch("/api/ledger/{eid}")
def ledger_patch(eid: str, e: LedgerIn):
    fields = e.model_dump(exclude_unset=True)
    fields.pop("text", None)
    out = _cal_call(ledger_store.update_entry, eid, **fields)
    if out is None:
        raise HTTPException(404, "없는 기록")
    return out


@app.delete("/api/ledger/{eid}")
def ledger_delete(eid: str):
    if not _cal_call(ledger_store.delete_entry, eid):
        raise HTTPException(404, "없는 기록")
    return {"ok": True}


@app.post("/api/agent")
def agent(req: AgentReq):
    check_model(req.model)
    task = req.task
    imgs = [p for p in req.images if os.path.isfile(in_workspace(p))]
    docs = [p for p in req.files if os.path.isfile(in_workspace(p))]
    if imgs:
        task += "\n\n[첨부 이미지 — 글자·문제는 ocr(path), 장면·그림 설명은 see_image(path, question) 로 읽어라]\n" + "\n".join(imgs)
    if docs:
        task += "\n\n[첨부 파일 — read_file(path) 로 먼저 읽어라]\n" + "\n".join(docs)
    know = [p for p in req.knowledge if os.path.isfile(in_workspace(p))]
    if know:
        task += "\n\n[프로젝트 자료 — 질문과 관련 있으면 read_file(path) 로 읽어 참고하라]\n" + "\n".join(know)
    run_id = uuid.uuid4().hex[:8]
    env = {**os.environ, "AGENT_JSON": "1", "AGENT_MODEL": req.model, "AGENT_HISTORY": req.history,
           "AGENT_INSTRUCTIONS": req.instructions, "AGENT_WORKSPACE": WORKSPACE, "OLLAMA_HOST": OLLAMA_HOST,
           "PYTHONIOENCODING": "utf-8", "PYTHONUNBUFFERED": "1",
           "MPLBACKEND": "Agg", "PYTHONUTF8": "1"}  # 그림은 창 없이 파일로만
    before = snapshot()
    proc = subprocess.Popen([sys.executable, CODEACT, task], cwd=WORKSPACE,
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8", errors="replace")
    RUNS[run_id] = proc
    # 일정 시간 넘으면 강제 종료 (VS Code 확장과 같은 안전장치)
    watchdog = threading.Timer(int(os.environ.get("WEB_TIMEOUT_MIN", "60")) * 60, proc.kill)
    watchdog.start()

    def gen():
        yield sse({"t": "run", "id": run_id})
        final, result, in_result = "", [], False
        try:
            for line in proc.stdout:
                line = line.rstrip("\n")
                if line.startswith("\x1e"):
                    try:
                        yield sse(json.loads(line[1:]))
                    except json.JSONDecodeError:
                        pass
                    continue
                # 답 = 마지막 "=== RESULT ===" 아래 전부 (여러 줄·코드 블록 포함). 없으면 FINAL: 한 줄
                if in_result:
                    result.append(line)
                elif line.startswith("=== RESULT ==="):
                    in_result = True
                elif line.startswith("FINAL:"):
                    final = line[6:].strip()
                yield sse({"t": "line", "d": line})
            code = proc.wait()
            yield sse({"t": "files", "files": changed_files(before)})
            yield sse({"t": "end", "code": code, "final": "\n".join(result).strip() or final})
        finally:
            watchdog.cancel()
            if proc.poll() is None:
                proc.kill()
            RUNS.pop(run_id, None)

    return StreamingResponse(gen(), media_type="text/event-stream")


@app.post("/api/stop/{run_id}")
def stop(run_id: str):
    proc = RUNS.get(run_id)
    if proc and proc.poll() is None:
        proc.kill()
        return {"stopped": True}
    return {"stopped": False}


# 맨 끝에 마운트 (위의 /api 경로가 먼저 잡히도록)
app.mount("/ws", StaticFiles(directory=WORKSPACE, html=True), name="workspace")
