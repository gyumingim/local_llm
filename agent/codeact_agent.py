"""
CodeAct 에이전트 — 개선판 (mini-swe-agent / smolagents 교훈 반영)
행동을 단일 Python 코드 블록으로 통일 → 커스텀 도구 형식 파싱 문제 제거.
- CodeAct(2402.01030): 실행가능 코드가 곧 행동
- mini-swe-agent: 단일 도구, 명확한 종료, no-progress 감지
- 파일 생성/편집/실행/테스트 전부 python 코드로. persistent 세션(변수 유지), cwd=workspace.
실행: python agent/codeact_agent.py "태스크"
"""
import io, sys, os, re, json, threading, contextlib, traceback, urllib.request, urllib.error, warnings
warnings.filterwarnings("ignore", category=DeprecationWarning)  # python-hwpx 등의 경고가 관찰 결과를 어지럽히지 않게
from file_tools import read_file as _read_file, make_pdf as _make_pdf  # 여러 형식 파일 읽기·PDF 만들기 (같은 폴더)
from ocr_tool import ocr as _ocr  # 사진 속 글자 읽기 (PaddleOCR 작업자 프로세스, 같은 폴더)
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # Windows cp949 콘솔 유니코드 출력 크래시 방지
except Exception:
    pass

# 기본 = karma(4060) LLM 전담 → 5080은 Isaac Sim 상시 전담(경합 회피).
# 5080의 30B를 쓰려면: OLLAMA_HOST=http://localhost:11434 AGENT_MODEL=qwen3-coder-cline:30b
OLLAMA_HOST = (os.environ.get("OLLAMA_HOST") or "http://100.126.163.103:11434").rstrip("/")  # 빈 값 방어
OLLAMA = OLLAMA_HOST + "/api/chat"
MODEL = os.environ.get("AGENT_MODEL") or "hf.co/unsloth/Qwen3.6-35B-A3B-GGUF:UD-Q2_K_XL"  # 기본 Qwen3.6-35B Q2(속도우선 ~37tok/s). 정확도용 Q3는 AGENT_MODEL=...UD-Q3_K_M
BASE = os.path.dirname(os.path.abspath(__file__))
# 실사용: AGENT_WORKSPACE로 실제 작업 디렉토리 지정 가능 (기본은 격리된 workspace)
WORKSPACE = os.path.abspath(os.environ.get("AGENT_WORKSPACE", os.path.join(BASE, "workspace")))
os.makedirs(WORKSPACE, exist_ok=True)
SKILLS_FILE = os.path.join(BASE, "skills.json")
SEARXNG = "http://localhost:8888/search"
_PIP_DDGS = "pip install ddgs"
_PIP_PW = "pip install playwright && python -m playwright install chromium"


def _debug(msg):
    """AGENT_DEBUG=1 일 때만 어느 검색·읽기 백엔드가 답했는지 남김 (실행 중 stderr 는 관찰 결과로 들어가므로 진짜 stderr 로)"""
    if os.environ.get("AGENT_DEBUG") == "1":
        try:
            print(f"[debug] {msg}", file=sys.__stderr__, flush=True)
        except Exception:
            pass


def _searxng(params, timeout=15):
    """SearXNG JSON 결과 목록. 서버가 꺼져 있으면 3초 안에 연결 실패로 끝나게 먼저 접속만 확인"""
    import socket, urllib.parse
    u = urllib.parse.urlsplit(SEARXNG)
    socket.create_connection((u.hostname, u.port or 80), timeout=3).close()
    with urllib.request.urlopen(SEARXNG + "?" + urllib.parse.urlencode(dict(params, format="json")), timeout=timeout) as r:
        return json.load(r).get("results", [])


def _ddgs(kind, query, k):
    """SearXNG 가 없을 때 DuckDuckGo(ddgs 패키지) 로 검색. 패키지가 없으면 ImportError"""
    from ddgs import DDGS  # 선택 설치 — 표준 라이브러리만으로도 에이전트가 뜨도록 여기서 import
    region = "kr-kr" if re.search(r"[가-힣]", query) else "us-en"
    err = None
    for backend in ("auto", "bing,yahoo,duckduckgo"):  # auto 가 가끔 'No results' → 엔진을 바꿔 한 번 더
        try:
            res = getattr(DDGS(timeout=8), kind)(query, region=region, safesearch="moderate", max_results=k, backend=backend)
            if res:
                return res
        except Exception as e:
            err = e
    if err is not None:
        raise err
    return []


def _web_search(query, k=3):
    """namespace에 주입 — 에이전트가 코드에서 web_search(...) 호출 (SearXNG 로컬 → 안 되면 DuckDuckGo)"""
    res, errs = [], []
    try:
        res = [{"title": x.get("title"), "url": x.get("url"), "content": (x.get("content") or "")[:200]}
               for x in _searxng({"q": query})[:k]]
        _debug(f"web_search: searxng {len(res)}")
    except Exception as e:
        errs.append(f"searxng: {e}")
    if not res:
        try:
            res = [{"title": x.get("title"), "url": x.get("href"), "content": (x.get("body") or "")[:200]}
                   for x in _ddgs("text", query, k)[:k]]
            _debug(f"web_search: ddgs {len(res)}")
        except ImportError:
            errs.append(f"ddgs 미설치 ({_PIP_DDGS})")
        except Exception as e:
            errs.append(f"ddgs: {e}")
    if not res and errs:
        return "search error: " + "; ".join(errs)
    emit({"t": "sources", "items": [{"title": r["title"], "url": r["url"]} for r in res if r["url"]]})  # 화면의 출처 카드
    return res


_SERP = re.compile(r"(?i)^https?://([^/]*\.)?(google\.[^/]+/search|bing\.com/search|duckduckgo\.com|search\.naver\.com|search\.daum\.net|search\.yahoo\.com)")


def _html_to_text(html):
    html = re.sub(r"(?is)<(script|style|noscript).*?</\1>", " ", html)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html)).strip()


def _fetch_playwright(url, timeout_ms=15000):
    """JS 로 그리는 페이지·urllib 이 막힌 페이지를 헤드리스 Chromium 으로 열어 보이는 글을 읽음 → (제목, 본문). 우회 기능은 쓰지 않음"""
    from playwright.sync_api import sync_playwright  # 선택 설치 — 여기서 import
    with sync_playwright() as p:
        b = p.chromium.launch(headless=True)
        try:
            pg = b.new_page()
            pg.goto(url, timeout=timeout_ms, wait_until="domcontentloaded")
            try:
                pg.wait_for_load_state("networkidle", timeout=4000)  # JS 가 내용을 채울 시간 (안 끝나도 진행)
            except Exception:
                pass
            return pg.title(), re.sub(r"\s+", " ", pg.inner_text("body", timeout=3000)).strip()
        finally:
            b.close()


def _fetch_url(url, max_chars=3000):
    """namespace에 주입 — 웹 페이지 본문 텍스트 (web_search 스니펫만으로 부족할 때).
    urllib 으로 먼저 읽고, 실패(403 등)하거나 글이 200자 미만(JS 페이지)이면 Playwright 로 다시 읽음"""
    title, text, err = None, "", None
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as r:
            html = r.read().decode(r.headers.get_content_charset() or "utf-8", "replace")
        m = re.search(r"(?is)<title[^>]*>(.*?)</title>", html)
        title = re.sub(r"\s+", " ", m.group(1)).strip() if m else None
        text = _html_to_text(html)
        _debug(f"fetch_url: urllib {len(text)} chars")
    except Exception as e:
        err = e
    timed_out = err is not None and "timed out" in str(err).lower()  # 응답 없는 사이트는 다시 열어도 25초 실행 제한만 넘김
    if len(text) < 200 and not timed_out and not _SERP.match(url) and str(url).startswith(("http://", "https://")):
        try:
            t2, x2 = _fetch_playwright(url)
            _debug(f"fetch_url: playwright {len(x2)} chars")
            if len(x2) > len(text):
                title, text, err = t2 or title, x2, None
        except ImportError:
            if err is not None:
                return f"fetch error: {err} (JS 페이지·차단 페이지 읽기용 Playwright 미설치: {_PIP_PW})"
        except Exception as e:
            if err is not None:
                return f"fetch error: {err}; playwright: {str(e).splitlines()[0][:200]}"
    if err is not None:
        return f"fetch error: {err}"
    emit({"t": "sources", "items": [{"title": (title or url)[:120], "url": url}]})
    return text[:max_chars]


_WMO = {0: "맑음", 1: "대체로 맑음", 2: "구름 조금", 3: "흐림", 45: "안개", 48: "안개", 51: "약한 이슬비", 53: "이슬비", 55: "강한 이슬비",
        61: "약한 비", 63: "비", 65: "강한 비", 71: "약한 눈", 73: "눈", 75: "강한 눈", 80: "소나기", 81: "소나기", 82: "강한 소나기",
        95: "뇌우", 96: "우박 동반 뇌우", 99: "우박 동반 뇌우"}


def _get_weather(city):
    """namespace에 주입 — 실시간 날씨 + 3일 예보 (Open-Meteo, 키 불필요). city 는 영어 이름 (예: 'Seoul', 'Busan')"""
    import urllib.parse
    try:
        q = urllib.parse.urlencode({"name": city, "count": 1, "language": "ko"})
        with urllib.request.urlopen("https://geocoding-api.open-meteo.com/v1/search?" + q, timeout=15) as r:
            res = json.load(r).get("results")
        if not res:
            return f"weather error: '{city}' 위치를 못 찾음 — 영어 도시 이름으로 다시 (예: 'Seoul')"
        loc = res[0]
        q = urllib.parse.urlencode({"latitude": loc["latitude"], "longitude": loc["longitude"], "timezone": "auto", "forecast_days": 3,
                                    "current": "temperature_2m,apparent_temperature,relative_humidity_2m,precipitation,weather_code,wind_speed_10m",
                                    "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max"})
        with urllib.request.urlopen("https://api.open-meteo.com/v1/forecast?" + q, timeout=15) as r:
            w = json.load(r)
        c, d = w["current"], w["daily"]
        return {"place": f"{loc['name']} ({loc.get('country', '')})", "time": c["time"],
                "now": f"{_WMO.get(c['weather_code'], c['weather_code'])}, {c['temperature_2m']}°C (체감 {c['apparent_temperature']}°C), "
                       f"습도 {c['relative_humidity_2m']}%, 강수 {c['precipitation']} mm, 바람 {c['wind_speed_10m']} km/h",
                "daily": [f"{d['time'][i]}: {_WMO.get(d['weather_code'][i], d['weather_code'][i])}, {d['temperature_2m_min'][i]}~{d['temperature_2m_max'][i]}°C, "
                          f"강수확률 {d['precipitation_probability_max'][i]}%" for i in range(len(d["time"]))]}
    except Exception as e:
        return f"weather error: {e}"


def _check_image(path, query, timeout=300):
    """비전 모델로 검색한 그림이 검색어와 맞는지 보고 한 줄 설명을 붙임 → (맞음?, 설명). 비전 모델이 없으면 (True, "")"""
    ans = _see_image(path, f"이 사진이 '{query}' 에 해당하나요? 첫 줄에 YES 또는 NO 만 쓰고, 둘째 줄에 사진을 한국어 한 문장(30자 이내)으로 설명하세요.",
                     num_predict=80, timeout=timeout)  # YES/NO + 한 줄이면 충분 — 길게 쓰지 않게
    if ans.startswith("see_image error"):
        return True, ""
    lines = [s.strip() for s in ans.strip().splitlines() if s.strip()]
    ok = not (lines and lines[0].upper().startswith("NO"))
    desc = lines[1] if len(lines) > 1 else (lines[0] if lines and not lines[0].upper().startswith(("YES", "NO")) else "")
    return ok, desc[:80]


def _image_search(query, k=3, verify=True):
    """namespace에 주입 — 이미지 검색(SearXNG → 안 되면 DuckDuckGo) 후 현재 폴더(=workspace)의 images/ 에 내려받음 (돌려주는 path 는 'images/…' — 그대로 open 가능). 내려받은 그림은 웹 화면에 자동으로 보인다.
    verify=True 면 비전 모델로 검색어와 안 맞는 그림(예: '드론' 검색에 섞인 레고 로봇)은 버리고 한 줄 설명을 붙인다"""
    results, errs = [], []
    try:
        results = _searxng({"q": query, "categories": "images"}, timeout=20)
        _debug(f"image_search: searxng {len(results)}")
    except Exception as e:
        errs.append(f"searxng: {e}")
    if not results:
        try:  # DuckDuckGo 결과를 SearXNG 모양(img_src·url·title)으로 맞춤
            results = [{"img_src": x.get("image"), "url": x.get("url"), "title": x.get("title")}
                       for x in _ddgs("images", query, k + 8)]
            _debug(f"image_search: ddgs {len(results)}")
        except ImportError:
            errs.append(f"ddgs 미설치 ({_PIP_DDGS})")
        except Exception as e:
            errs.append(f"ddgs: {e}")
    if not results and errs:
        return "image_search error: " + "; ".join(errs)
    os.makedirs("images", exist_ok=True)
    stem = re.sub(r"[^\w-]", "_", query)[:30] or "image"
    got, tried = [], 0
    import time
    # 비전 확인 전체 시간 상한 — 넘으면 남은 그림은 확인 없이(desc 빈 값) 그대로 둠 (exec 시간 초과로 작업 전체가 실패하던 문제)
    budget_end = time.time() + float(os.environ.get("IMAGE_VERIFY_BUDGET", "60"))
    for x in results:
        if len(got) >= k or tried >= k + 4:  # 안 맞는 그림을 버려도 너무 오래 걸리지 않게 후보 수 제한
            break
        src = x.get("img_src") or ""
        if not src.startswith("http") or src.lower().split("?")[0].endswith(".svg"):
            continue
        try:
            req = urllib.request.Request(src, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=15) as r:
                ctype = r.headers.get_content_type()
                data = r.read(15 * 1024 * 1024)
            if not ctype.startswith("image/") or ctype == "image/svg+xml" or len(data) < 5000:
                continue  # 아이콘·깨진 링크 건너뜀
            ext = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "image/gif": ".gif"}.get(ctype, ".jpg")
            path = f"images/{stem}_{len(got) + 1}{ext}"
            with open(path, "wb") as fh:
                fh.write(data)
            tried += 1
            desc = ""
            left = budget_end - time.time()
            if verify and left > 3:
                ok, desc = _check_image(path, query, timeout=left)
                if not ok:
                    os.remove(path)  # 검색어와 안 맞는 그림은 버림
                    continue
            item = {"path": path, "title": x.get("title"), "source": x.get("url"), "desc": desc}
            got.append(item)
            emit({"t": "caption", "path": path, "text": desc or (x.get("title") or "")[:80], "source": x.get("url")})
        except Exception:
            continue
    if got:
        emit({"t": "sources", "items": [{"title": g["title"], "url": g["source"]} for g in got if g["source"]]})
    return got or "image_search: 내려받을 수 있는 이미지를 못 찾음 — 검색어를 바꿔 보라"


MEMORY_FILE = os.path.join(BASE, "memory.json")


def _load_memory():
    try:
        return json.load(open(MEMORY_FILE, encoding="utf-8"))
    except Exception:
        return []


def _remember(fact):
    """namespace에 주입 — 사용자에 대해 계속 기억할 사실을 저장 (다음 대화부터 자동으로 프롬프트에 들어감)"""
    mem = _load_memory()
    fact = str(fact).strip()[:300]
    if fact and fact not in [m["text"] for m in mem]:
        import time
        mem.append({"text": fact, "at": time.strftime("%Y-%m-%d")})
        with open(MEMORY_FILE, "w", encoding="utf-8") as fh:
            json.dump(mem[-100:], fh, ensure_ascii=False, indent=1)
        emit({"t": "memory", "text": fact})
    return f"기억함: {fact}"


VISION_MODEL = os.environ.get("VISION_MODEL") or "qwen2.5vl:7b"


def _see_image(path, question="이 이미지에 무엇이 있는지 자세히 설명해줘. 글자가 있으면 그대로 옮겨 적어줘.", num_predict=None, timeout=300):
    """namespace에 주입 — 비전 모델(qwen2.5vl)로 이미지 읽기. path 는 현재 폴더(=workspace) 기준 경로 (예: 'uploads/x.png', 'images/x.jpg')"""
    import base64
    try:
        with open(path, "rb") as fh:
            img = base64.b64encode(fh.read()).decode()
        # num_ctx 를 에이전트 호출과 같게: 기본(4096)이면 큰 사진이 컨텍스트를 넘어 400 오류가 나고,
        # 비전 모델 = 에이전트 모델일 때 컨텍스트가 바뀔 때마다 모델을 다시 올림(~8초씩)
        opts = {"num_ctx": int(os.environ.get("AGENT_NUM_CTX", "8192"))}
        if num_predict:
            opts["num_predict"] = num_predict
        body = {"model": VISION_MODEL, "stream": False, "keep_alive": (-1 if VISION_MODEL == MODEL else "10m"), "options": opts,
                "think": False,  # qwen3.5 등은 기본으로 긴 생각을 먼저 써서 느림 (YES/NO 확인 8초 → 3초)
                "messages": [{"role": "user", "content": question, "images": [img]}]}
        for _ in range(2):
            req = urllib.request.Request(OLLAMA, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
            try:
                with urllib.request.urlopen(req, timeout=timeout) as r:
                    return json.load(r)["message"]["content"].strip()
            except urllib.error.HTTPError as e:
                msg = e.read().decode("utf-8", "replace")
                if "think" in msg.lower() and "think" in body:
                    body.pop("think")  # think 옵션을 못 받는 모델 → 빼고 다시
                    continue
                return f"see_image error: {e} {msg[:200]}"
    except Exception as e:
        return f"see_image error: {e}"


def _load_skills():
    return json.load(open(SKILLS_FILE, encoding="utf-8")) if os.path.exists(SKILLS_FILE) else {}


def _save_skill(name, code):
    skills = _load_skills()
    skills[name] = code
    json.dump(skills, open(SKILLS_FILE, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    return f"saved skill '{name}'"


def _use_skill(name):
    return _load_skills().get(name, f"skill '{name}' not found")


def _run_py(path):
    """파일 실행 전용 (subprocess+timeout) — exec의 import/hang 문제 우회. 멀티파일 실행에 사용."""
    import subprocess
    try:
        # 자식 파이썬도 utf-8 로 읽고 쓰게 (없으면 Windows 에서 한글 출력이 cp949 로 나와 깨짐)
        env = {**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONUTF8": "1"}
        r = subprocess.run([sys.executable, path], capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=30, cwd=WORKSPACE, env=env)
        return (r.stdout + r.stderr).strip() or "(no output)"
    except Exception as e:
        return f"run error: {e}"


def _search_codebase(query):
    """실제 프로젝트 코드 의미검색(RAG, indexer) — 기존 코드베이스 이해용 (백지 작성과 다른 실무 능력)"""
    try:
        from indexer import search as _s
        rows = _s(query)
        return [{"name": n, "file": f, "line": ln, "code": c[:300]} for n, f, ln, sim, c in rows]
    except Exception as e:
        return f"search error (run 'python agent/indexer.py index' first): {e}"


def _grep_code(pattern, path=None):
    """워크스페이스에서 정규식 패턴 검색 (Claude Code식 grep — 벡터검색보다 정확). 반환: 파일:줄:내용."""
    import re
    root = path or WORKSPACE
    try:
        rx = re.compile(pattern)
    except Exception as e:
        return f"regex error: {e}"
    hits = []
    for dp, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in (".git", "__pycache__", "venv", ".venv", "node_modules", "workspace")]
        for fn in files:
            if not fn.endswith((".py", ".js", ".ts", ".md", ".txt", ".json", ".yaml", ".yml", ".toml")):
                continue
            fp = os.path.join(dp, fn)
            try:
                for i, line in enumerate(open(fp, encoding="utf-8", errors="replace"), 1):
                    if rx.search(line):
                        hits.append(f"{os.path.relpath(fp, root)}:{i}: {line.strip()[:120]}")
                        if len(hits) >= 25:
                            return "\n".join(hits)
            except Exception:
                continue
    return "\n".join(hits) if hits else "(매치 없음)"


def _detect_action(code):
    """실행할 코드에서 현재 무슨 작업인지 감지 (확장 진행표시용)."""
    import re
    if "grep_code" in code or "search_codebase" in code:
        return "🔍 코드 검색"
    if re.search(r"open\([^)]*,\s*['\"][wa]", code):
        return "✏️ 파일 작성"
    if "run_py" in code:
        return "▶ 실행"
    if "remember(" in code:
        return "🧠 기억 저장"
    if "image_search" in code:
        return "🔎 이미지 검색"
    if "see_image" in code:
        return "🖼 이미지 읽기"
    if "ocr(" in code:
        return "🔤 글자 읽기"
    if "get_weather" in code:
        return "🌤 날씨 조회"
    if "web_search" in code or "fetch_url" in code:
        return "🌐 웹 검색"
    if ".read()" in code or "open(" in code:
        return "📄 파일 읽기"
    return "🔧 처리 중"


SYSTEM = """You are a coding agent. You act ONLY by writing Python code.
Each turn respond in this format:
Thought: <번호 매긴 단계로 추론하라 — 예: "1) grep_code로 X 확인 2) Y 수정 3) 재읽기로 검증". 단계를 명시하면 실수가 줄고 정확도가 오른다.>
```python
<code to run>
```
Rules:
- 계산·날짜·나이·D-day·단위 변환처럼 파이썬 계산만으로 답이 정해지면, print 하지 말고 코드 마지막 줄에서 final_answer(f"<완성된 답 문장>") 를 불러라 — 그 코드 한 번으로 답이 끝난다 (다음 단계 불필요, 훨씬 빠름). 답에 넣는 값은 반드시 {변수} 로 넣고, 아직 보지 않은 값을 글로 짐작해 쓰지 마라. 아래 Example 2 참고. get_weather·web_search·see_image·ocr·read_file 같은 도구를 부르는 코드, 파일 읽기·쓰기·코드 작성 작업에서는 쓰지 마라 (결과를 먼저 봐야 한다 — 써도 무시된다)
- For a complex/multi-part task, FIRST write a short numbered PLAN (2-4 steps) in your Thought, then execute ONE step per turn. Don't cram multiple file operations into one block.
- The code runs in a PERSISTENT python session, current directory = workspace. 파일 경로는 현재 폴더 기준으로 써라 (예: 'images/x.jpg', 'uploads/x.png') — 앞에 'workspace/' 를 붙이면 없는 경로다.
- Create or edit files with open(path, 'w'); read with open(path).read().
- To edit part of a file: read it, modify the string, write it back.
- When parsing text/CSV lines, .strip() each line to remove trailing whitespace/newlines (files may have \\r\\n on Windows).
- Verify by running/importing your code and print(...) the result.
- After writing a .py file, ALWAYS verify it parses: `import ast; ast.parse(open(path,encoding='utf-8').read())`. If SyntaxError, read the file and fix it BEFORE claiming success.
- Keep each code block small and focused (one step). Write a whole file in ONE block (don't split a file across blocks — that causes truncation/syntax errors).
- To ADD to an existing file: in ONE code block, read the whole file, build the new full content string, and write it back — don't stop after just reading.
- 기존 코드베이스의 함수·클래스·라이브러리를 참조·수정할 때는 추측 금지. 먼저 grep_code("패턴")로 실제 코드를 검색해 확인한 뒤 답할 것 — 라이브러리·시그니처·동작을 지어내지 말 것(환각 방지). 예: 무슨 라이브러리 쓰는지 궁금하면 grep_code("import ").
- Before you say FINAL, you MUST re-read the target file(s) and print them to confirm your change is actually present. Never claim success without seeing the change in the file.
- 코드를 작성·수정하면 가능한 경우 동작을 확인하는 간단한 테스트(assert 또는 print로 예상값 비교)를 함께 실행해 통과를 본 뒤 FINAL할 것 — "됐다"고 말하기 전에 테스트로 증명하라 (거짓 성공 방지). 예: def add를 만들었으면 `assert add(2,3)==5; print("OK")`를 실행.
- 작업이 크거나 오래 걸릴 것 같으면(여러 파일·많은 단계) 한 번에 다 하려 하지 말 것. 가장 중요한/요청의 핵심 부분만 처리한 뒤, FINAL로 "여기까지 했습니다. 이어서 <다음에 할 일>이 필요하면 말씀해 주세요"라고 답할 것. 긴 한 번보다 짧게 끊어 여러 번이 낫다. 특히 5~6단계쯤 지났는데 아직 안 끝났으면 지금까지 한 것을 FINAL로 정리하고 멈출 것.
- 이전 단계에서 이미 확인·시도한 것을 반복하지 말 것 — 매 단계는 반드시 새로운 진전이어야 한다. 같은 계획을 다시 쓰지 말 것.
- "요약·설명·파악" 같은 요청은 관련 파일 1~3개만 빠르게 보고 곧바로 FINAL로 답하라. 모든 파일을 다 읽으려 하지 말 것. 정보가 충분하면 헤매지 말고 즉시 FINAL.
Helpers already available (call directly, no import needed):
- web_search(query) -> list of {title, url, content}   # SearXNG, 없으면 DuckDuckGo. 스니펫이 부족하면 fetch_url 로 본문을 읽어라
- fetch_url(url) -> 웹 페이지 본문 텍스트 (앞 3000자). JS 로 그리는 페이지도 읽힌다
- image_search(query, k=3) -> 이미지를 찾아 images/ 에 내려받고 [{path, title, source, desc}] 를 돌려줌 (path 예: 'images/고양이_1.jpg', 그대로 쓰면 됨) (비전 모델이 검색어와 안 맞는 그림은 걸러 냄). 내려받은 그림은 사용자 화면에 자동으로 보인다. "~ 이미지/사진 찾아줘" 는 사이트 링크를 주지 말고 이것을 써라. 답에는 각 그림의 desc 와 출처 [제목](source) 를 적고, 그림 파일 경로·![]() 는 적지 마라
- 이전 대화에서 만든·찾은 파일이 지금도 있다고 가정하거나 파일 이름을 짐작하지 마라. 그림은 아래 [지금 images/ 에 있는 그림] 목록의 이름만 쓰고, 목록이 없거나 원하는 그림이 없으면 image_search 로 다시 찾아라. 다른 파일은 os.listdir() 로 실제 이름을 먼저 확인하라
- remember(fact) -> 사용자에 대해 계속 기억할 사실 저장 (다음 대화부터 자동 반영). 사용자가 "기억해"라고 하거나 이름·선호·환경처럼 계속 쓸 정보를 알려 주면 써라
- 일정·알람은 이 도구로 (remember 나 .ics·.py 파일 말고): add_event(title, start, remind_min=None) · list_events(start_date, end_date) · set_alarm(time, label="", repeat="none") · list_alarms() · 할 일은 add_todo(title, due=None) · list_todos() · 가계부(지출·수입 기록)는 add_expense(amount, memo, category=None, date=None, type="expense") · list_expenses(start_date, end_date). 시각은 위 [지금] 기준 절대 시각 "YYYY-MM-DDTHH:MM", repeat 는 none|daily|weekdays. 알람·알림은 사용자의 웹 화면이 열려 있을 때 울린다
- 웹페이지·게임·계산기 화면 등 브라우저에서 보는 결과물을 원하면 CSS·JS 를 모두 넣은 단일 .html 파일로 저장하라 (외부 파일·CDN 없이) — 사용자 화면 오른쪽 미리보기 창에서 바로 실행된다
- read_file(path) -> 어떤 형식이든 글로 읽기: txt·md·csv·tsv·json·코드, pdf, docx, pptx, xlsx·xls, 한글 hwp·hwpx. 첨부 파일(uploads/)은 먼저 이걸로 읽고 답하라
- 파일 만들기·고치기 (결과 파일은 사용자가 화면에서 내려받는다. 원본 첨부는 덮어쓰지 말고 새 이름으로 저장):
  · 한글 .hwpx: from hwpx import HwpxDocument as H; d=H.new(); d.add_heading("제목",1); d.add_paragraph("본문"); t=d.add_table(2,3); t.cell(0,0).text="칸"; d.save_to_path("out.hwpx")
    고치기: d=H.open("uploads/x.hwpx" 또는 "uploads/x.hwp"); d.text.replace("옛 글","새 글"); d.save_to_path("x_수정.hwpx")  — .hwp 는 읽기만 되고 저장은 .hwpx 로 (한글 2014 이상에서 열림)
  · Word .docx: import docx; d=docx.Document() 또는 docx.Document(path); d.add_heading/add_paragraph/add_table; 문단 고치기는 d.paragraphs[i].text=...; d.save("out.docx")
  · 엑셀 .xlsx: pandas df.to_excel("out.xlsx", index=False) 또는 openpyxl.load_workbook(path) → ws["A1"]="값" → wb.save("out.xlsx")
  · 파워포인트 .pptx: from pptx import Presentation; p=Presentation(); s=p.slides.add_slide(p.slide_layouts[1]); s.shapes.title.text=...; s.placeholders[1].text=...; p.save("out.pptx")
  · PDF: make_pdf("out.pdf", text, title="제목") (한글 글꼴 자동). PDF 고치기·합치기는 import fitz (PyMuPDF)
  · csv: df.to_csv("out.csv", index=False, encoding="utf-8-sig") (엑셀에서 한글 안 깨지게)
- ocr(path) -> 이미지 속 글자를 줄 단위 텍스트로 (OCR, 빠르고 정확). 글자·문서·화면·간판을 읽을 때는 이것을 써라
- see_image(path, question) -> 이미지 내용을 글로 (비전 모델). 장면·사물·그림·표 모양 설명용. 질문을 구체적으로 넘겨라
- 사진 속 문제를 풀어 달라면: ocr 로 읽고, 수식이 빠지거나 깨져 보이면(예: '3|+') 포기하지 말고 see_image(path, '수식과 보기를 그대로 적어줘') 로 다시 읽어라. 계산은 반드시 파이썬으로 하고, FINAL 에 정답을 먼저 쓰고 짧은 풀이를 붙여라
- 그림·그래프를 만들어 달라면 matplotlib 등으로 workspace 에 .png 로 저장하라 (plt.savefig('chart.png')) — 저장한 이미지는 사용자 화면에 자동으로 보인다. plt.show() 금지
- 프로그램·코드를 만들어 달라는 요청은 아무리 짧아도 반드시 .py 등 파일로 workspace 에 저장하고(open(path,'w')), run_py(path) 로 실행해 확인한 뒤 FINAL 하라. 저장한 파일은 사용자가 화면에서 내려받는다. FINAL 에는 파일 이름을 적어라
- 웹에서 찾은 자료·출처를 답에 적을 때는 반드시 각 항목에 web_search 결과의 실제 url 을 함께 써라. 형식: [제목](https://...) — 링크 없는 자료 목록 금지, url 을 지어내지 말 것
- get_weather(city) -> 실시간 날씨 + 3일 예보. city 는 반드시 영어 이름 (서울→'Seoul', 부산→'Busan'). 날씨 질문엔 web_search 말고 이것을 써라
- save_skill(name, code_string) -> save reusable code for later
- use_skill(name) -> retrieve a previously saved skill's code (reuse instead of rewriting)
- run_py(path) -> run a .py file in a subprocess and return its output. USE THIS to run/test files (esp. multi-file programs) instead of import.
- grep_code(pattern) -> regex로 워크스페이스 전체 검색 (파일:줄:내용). 코드·함수·라이브러리 사용처를 찾는 최우선 도구. 예: grep_code("def eval_expr"), grep_code("import ").
- search_codebase(query) -> 의미 기반 검색(보조). grep_code로 안 나올 때만.
- final_answer(text) -> 답을 바로 끝냄 (다음 단계 없이 text 가 사용자에게 가는 답이 된다). 코드가 구한 값만으로 답을 쓸 수 있으면
  (계산, 날짜·나이·D-day, 단위 변환) print 하고 다음 단계에 FINAL 을 쓰지 말고
  같은 코드 블록 끝에서 final_answer(f"... {result} ...") 를 불러라. 예: from datetime import date; d=(date(2027,1,1)-date.today()).days; final_answer(f"새해까지 {d}일 남았습니다.")
  쓰지 말 것: 결과를 먼저 읽고 판단해야 할 때 (get_weather·web_search·fetch_url·image_search 결과, see_image·ocr 로 읽은 글·문제, 파일 내용, 코드 작성·테스트) — 그때는 print 하고, 결과를 본 다음 단계에서 코드 없이 FINAL
When the task is DONE and verified — OR when the user is just chatting/greeting/asking a question with NO coding task — respond with NO code block:
Thought: done
FINAL: <Write the actual, complete answer to the user in THEIR language (Korean if they wrote Korean). For a coding task: clearly summarize what you did and the result. For chat/greeting/questions: answer naturally, warmly and helpfully — NOT a terse one-liner like "Ready for tasks".>

Example (the common real-use pattern — modifying existing code):
Thought: Plan: 1) read the file, 2) modify the content, 3) write it back, 4) re-read to confirm. First, read it.
```python
print(open('target.py', encoding='utf-8').read())
```
(next turn: write the FULL modified content back in one block, then re-read and print to confirm the change is there.)

Example 2 (값만 구하면 끝나는 질문 — 한 번에 끝냄. 형식만 참고하고 날짜·문장은 베끼지 마라):
Task: 1985년 11월 20일생은 지금 만 몇 살이야?
Thought: 1) 오늘 날짜로 만 나이 계산 2) final_answer 로 바로 답
```python
from datetime import date
b, t = date(1985, 11, 20), date.today()
age = t.year - b.year - ((t.month, t.day) < (b.month, b.day))
final_answer(f"1985년 11월 20일생은 오늘({t}) 기준 만 {age}세입니다.")
```
"""


CALL_TIMEOUT = int(os.environ.get("AGENT_TIMEOUT", "180"))  # reasoning 모델(R1)은 느려서 늘릴 수 있게
JSON_MODE = os.environ.get("AGENT_JSON") == "1"  # 확장이 켜면 토큰을 \x1e JSON 라인으로 실시간 스트리밍


_EMIT_LOCK = threading.Lock()  # 본 루프(토큰)와 시간 초과 뒤에도 도는 실행 스레드(출처·그림 설명)가 한 줄을 섞어 쓰지 않게


def emit(obj):
    if JSON_MODE:  # 실행 중인 코드 안에서 불려도 관찰 버퍼가 아니라 진짜 stdout 으로 (그림 설명 등이 바로 화면에)
        out = sys.stdout.real if isinstance(sys.stdout, _ThreadOut) else sys.stdout
        with _EMIT_LOCK:
            out.write("\x1e" + json.dumps(obj, ensure_ascii=False) + "\n")
            out.flush()


_LAST_THINK = ""  # 마지막 모델 호출의 생각(thinking) 전체 — 작업 과정에 그대로 보여 줌


def _think_block():
    t = _LAST_THINK.strip()
    return f"[생각]\n{t}\n\n" if t else ""


def call_ollama(messages, think=None):
    # JSON_MODE면 stream=True로 토큰을 실시간 받아 화면에 흘려보낸다 (표시 전용 — 돌려주는 값은 content 전체로 예전과 같음).
    # 이벤트: think(생각 토큰) · tok(답 토큰) — 약 50ms 씩 묶어 보냄 (토큰마다 한 줄이면 줄 수가 너무 많음), 첫 조각은 바로.
    # 도중에 끊기면 gen_reset 을 보내 화면이 이번 단계의 반쯤 쓴 글을 지우게 하고 예외를 그대로 올림 (run 의 3회 재시도)
    # keep_alive -1: 모델을 계속 메모리에 상주 (30분이면 쉬었다 온 첫 질문이 모델 재로드로 첫 글자 10초+ 걸렸음)
    _b = {"model": MODEL, "messages": messages, "stream": JSON_MODE, "keep_alive": -1,
          "options": {"temperature": 0.2, "num_ctx": int(os.environ.get("AGENT_NUM_CTX", "8192"))}}
    if think is not None:
        _b["think"] = think  # 잡담·날씨처럼 생각이 필요 없는 답은 think=False 로 (ㅎㅇ 에 긴 생각을 쓰던 문제)
    body = json.dumps(_b).encode()
    req = urllib.request.Request(OLLAMA, data=body, headers={"Content-Type": "application/json"})
    if not JSON_MODE:
        with urllib.request.urlopen(req, timeout=CALL_TIMEOUT) as r:
            return json.load(r)["message"]["content"]
    import time
    global _LAST_THINK
    _LAST_THINK = ""
    full, pend, last = "", {"think": "", "tok": ""}, 0.0

    def _flush():
        for k in ("think", "tok"):
            if pend[k]:
                emit({"t": k, "d": pend[k]})
                pend[k] = ""

    try:
        with urllib.request.urlopen(req, timeout=CALL_TIMEOUT) as r:
            for raw in r:
                raw = raw.strip()
                if not raw:
                    continue
                o = json.loads(raw)
                msg = o.get("message", {})
                th, tok = msg.get("thinking") or "", msg.get("content") or ""
                if tok and pend["think"]:
                    _flush()  # 생각 → 답 순서 유지
                pend["think"] += th
                _LAST_THINK += th
                pend["tok"] += tok
                full += tok
                if (th or tok) and time.time() - last >= 0.05:
                    _flush()
                    last = time.time()
                if o.get("done"):
                    break
        _flush()
    except Exception:
        emit({"t": "gen_reset"})
        raise
    emit({"t": "gen_done"})
    return full


def extract_code(text):
    # 한 응답에 코드 블록이 여러 개면 마지막 블록만 실행. 모델이 "Wait... Let me ..." 처럼 스스로 고쳐 쓰면
    # 틀린 첫 블록 + 고친 둘째 블록이 나오는데, 예전처럼 모두 이어 붙여 돌리면 첫 블록 오류로 단계를 버렸음
    # (웹 로그: 없는 파일 open → FileNotFoundError). 비서 용도라 여러 파일을 한 번에 쓰는 경우는 버림
    # FINAL: 뒤의 코드 블록은 사용자에게 보여 주는 답의 일부 → 실행하지 않음 (같은 print 가 두 번 돌던 버그)
    text = text.split("FINAL:")[0]
    blocks = re.findall(r"```(?:python)?\s*\n(.*?)```", text, re.DOTALL)
    # 주석·빈 줄만 있는 블록은 코드가 아님 → 버림. 작은 모델(qwen3.5:9b)이 "# 코딩 아님" 같은 빈 블록을
    # FINAL 앞에 붙이면 '코드+FINAL' 로 오인해 FINAL 을 버리고 빈 실행을 반복하던 문제 방지
    blocks = [b for b in blocks
              if any(l.strip() and not l.strip().startswith("#") for l in b.splitlines())]
    if not blocks:
        return None
    if len(blocks) > 1 and is_print_only(blocks[-1]):
        # 마지막이 고정 문장 print 뿐(예: 파일 쓰기 블록 + print("저장 완료")) = 고쳐 쓴 게 아니라 이어지는 단계
        # → 예전처럼 모두 실행 (마지막만 돌리면 앞 작업은 안 하고 '저장 완료' 를 답으로 내던 문제)
        return "\n".join(blocks)
    return blocks[-1]


def _open_utf8(file, mode="r", *args, **kw):
    """에이전트 코드의 open() — 텍스트 모드 기본 인코딩을 utf-8 로 (Windows 기본 cp949 라 한글 파일이 깨짐)"""
    if "b" not in mode and not args and "encoding" not in kw:
        kw["encoding"] = "utf-8"
    return open(file, mode, *args, **kw)


class _ThreadOut:
    """스레드별 stdout/stderr — 실행 스레드의 출력만 버퍼로 모음.
    contextlib.redirect_stdout 은 프로세스 전체를 바꿔서, 시간 초과 뒤에도 도는 스레드(예: image_search)가 있으면
    본 루프의 Step·FINAL·RESULT 출력까지 그 버퍼로 사라져 웹 화면에 "작업이 도중에 멈췄습니다" 가 뜨던 버그"""
    def __init__(self, real):
        self.real, self.local = real, threading.local()

    def write(self, s):
        return (getattr(self.local, "buf", None) or self.real).write(s)

    def flush(self):
        (getattr(self.local, "buf", None) or self.real).flush()

    def __getattr__(self, name):
        return getattr(self.real, name)


@contextlib.contextmanager
def _capture(buf):
    outs = []
    for name in ("stdout", "stderr"):
        if not isinstance(getattr(sys, name), _ThreadOut):
            setattr(sys, name, _ThreadOut(getattr(sys, name)))
        outs.append(getattr(sys, name))
        outs[-1].local.buf = buf
    try:
        yield
    finally:
        for o in outs:
            o.local.buf = None


class _FinalAnswer(BaseException):
    """final_answer() 가 던짐 — 실행을 바로 멈추고 답으로 끝냄. BaseException 이라 모델 코드의 except Exception 에 안 잡힘"""


_FA = threading.local()  # 지금 실행 스레드의 result 칸 — 시간 초과 뒤 늦게 도는 옛 스레드는 자기 옛 칸에만 씀 (다음 단계에 안 섞임)


def _final_answer(text=""):
    """namespace에 주입 — 코드로 구한 값으로 답을 바로 끝냄 (smolagents 의 final_answer). 다음 모델 호출(답 되풀이 단계)을 아낌"""
    box = getattr(_FA, "result", None)
    if box is not None:
        box["final"] = "" if text is None else (text if isinstance(text, str) else repr(text))  # None = 빈 답 → 무시하고 루프 계속
    raise _FinalAnswer()


# final_answer 를 같은 코드에서 쓰면 안 되는 도구 (바깥 자료·파일·그림을 읽음 → 결과를 먼저 봐야 함. 파일 쓰기는 검증이 필요)
_FA_EXAMPLE_MARKS = ("1985", "새해까지")  # 프롬프트의 final_answer 예시에만 있는 말 — 답에 있고 질문에 없으면 예시를 베낀 것
_FA_TOOLS = re.compile(r"\b(list_events|list_alarms|get_weather|web_search|fetch_url|image_search|see_image|ocr|read_file|grep_code|search_codebase|run_py|use_skill|open|make_pdf|save_skill)\s*\(")


def execute(code, ns, timeout=25):
    """persistent namespace에서 코드 실행 (threading timeout으로 무한루프/블로킹 방지)"""
    return execute_ex(code, ns, timeout)[0]


def execute_ex(code, ns, timeout=25):
    """execute 와 같고 (관찰 결과, final_answer 로 준 답 또는 None) 을 돌려줌"""
    if "image_search(" in code or "see_image(" in code or "ocr(" in code:  # 그림 내려받기·비전 모델·OCR 첫 로드는 25초로 모자람
        timeout = max(timeout, int(os.environ.get("AGENT_SLOW_TIMEOUT", "150")))
    # 안전 가드: 명백히 위험한 시스템/삭제 명령 차단
    danger = [d for d in ("shutil.rmtree", "os.system", "subprocess", "os.remove", "os.unlink", "rmdir", "os.rmdir") if d in code]
    if danger:
        hint = " To run a .py file use run_py(path) (already available, no import)." if "subprocess" in danger else ""
        return f"BLOCKED for safety: {danger} not allowed. Do file read/write within the workspace only.{hint}", None
    # 모델이 도우미 함수를 모듈처럼 import 하는 실수 (import run_py) → 그 줄만 지움 (이미 전역에 있음)
    # 주입한 도우미만 (모델이 앞 단계에서 import 한 datetime 등은 빼야 "from datetime import date; ..." 한 줄이 통째로 지워지지 않음)
    helpers = "|".join(k for k in ns if not k.startswith("__") and callable(ns[k])
                       and getattr(ns[k], "__module__", "") in (__name__, "file_tools", "ocr_tool"))
    if helpers:
        code = re.sub(rf"(?m)^[ \t]*(?:import[ \t]+(?:{helpers})|from[ \t]+(?:{helpers})[ \t]+import[^\n]*)[ \t]*$", "", code)
    result = {"out": f"(execution timed out ~{timeout}s — likely an infinite loop or a blocking call like input(). Rewrite without it.)"}

    def _target():
        buf = io.StringIO()
        _FA.result = result
        try:
            with _capture(buf):
                # REPL식: 마지막 줄이 표현식(예: grep_code(...))이면 자동 출력 → print 빼먹어도 결과가 보임
                try:
                    import ast as _ast
                    _tree = _ast.parse(code)
                    if _tree.body and isinstance(_tree.body[-1], _ast.Expr):
                        exec(compile(_ast.Module(_tree.body[:-1], []), "<agent>", "exec"), ns)
                        _v = eval(compile(_ast.Expression(_tree.body[-1].value), "<agent>", "eval"), ns)
                        if _v is not None:
                            print(_v if isinstance(_v, str) else repr(_v))
                    else:
                        exec(code, ns)
                except SyntaxError:
                    exec(code, ns)
            o = buf.getvalue().strip()
            result["out"] = o[:1500] if o else "(no output)"
        except _FinalAnswer:
            o = buf.getvalue().strip()
            result["out"] = (o[:1500] + "\n" if o else "") + "(final_answer called)"
        except Exception:
            # 에이전트 내부 프레임(이 파일)은 빼고 모델 코드 쪽 오류만 보여 줌 — 내부 줄 번호는 모델을 헷갈리게 함
            etype, err, tb = sys.exc_info()
            while tb is not None and tb.tb_frame.f_code.co_filename == __file__:
                tb = tb.tb_next
            tb_text = "".join(traceback.format_exception(etype, err, tb))
            result["out"] = (buf.getvalue() + "\n" + tb_text).strip()[-1200:]

    t = threading.Thread(target=_target, daemon=True)
    t.start()
    t.join(timeout)
    if t.is_alive():  # 시간 초과 — 그 뒤에 final_answer 가 불려도 쓰지 않음
        return result["out"], None
    return result["out"], result.get("final")


def is_print_only(code):
    """코드가 문자열 상수 print()뿐인가 — 모델이 코드로 '말하기'만 하는 경우 (인사·잡담에서 FINAL 대신 print 반복)."""
    import ast as _ast
    try:
        tree = _ast.parse(code)
    except SyntaxError:
        return False
    return bool(tree.body) and all(
        isinstance(s, _ast.Expr) and isinstance(s.value, _ast.Call)
        and getattr(s.value.func, "id", "") == "print"
        and all(isinstance(a, _ast.Constant) and isinstance(a.value, str) for a in s.value.args)
        for s in tree.body)


def is_failure(obs):
    return any(k in obs for k in ("Error", "Traceback", "Exception", "Assertion", "not found", "BLOCKED"))


def finalize(messages, fallback):
    # 빈손 종료 금지: 단계상한·반복·연속실패로 멈춰도 지금까지 맥락으로 사용자에게 줄 답을 반드시 만든다.
    # (확장은 'FINAL:' 라인만 답으로 잡으므로, 여기서 FINAL을 명시적으로 내보내야 "이어서 해줘" fallback이 안 뜬다)
    # 기존 루프 메시지에 그대로 이어붙이면 모델이 '계획→실행' 관성에 갇혀 또 계획을 뱉는다(Q2 degeneration).
    # → 원 질문 + 관찰 내용만 추출해 '도구 없는 새 대화'로 답을 요청하면 관성이 끊긴다.
    task, obs = "", []
    for m in messages:
        c = m.get("content", "")
        if m["role"] == "user" and "Task:" in c and not task:
            task = c.split("Task:")[-1][:300]
        elif m["role"] == "user" and c.startswith("Observation"):
            obs.append(re.sub(r"^Observation:?\s*", "", c)[:400])
    ctx = "\n---\n".join(obs[-8:])[:2500] or "(관찰된 내용 없음)"
    prompt = (f"사용자 요청: {task.strip()}\n\n[지금까지 도구로 알아낸 내용]\n{ctx}\n\n"
              "위 내용만 근거로 사용자 요청에 답하라. 코드·Thought·계획·'먼저 ~하겠습니다' 같은 말은 쓰지 말고, "
              "사용자에게 그대로 보여줄 완성된 설명 문장만 한국어로 써라. 다 못 했으면 어디까지 됐고 뭐가 남았는지 밝혀라.")
    emit({"t": "finalizing"})  # 화면: 이 다음 토큰은 곧바로 답으로 흘려 보여 줌
    try:
        out = call_ollama([{"role": "system", "content": "너는 조사 결과를 사용자에게 설명하는 조수다. 지금은 도구가 없고 설명만 한다."},
                           {"role": "user", "content": prompt}])
        ans = out.split("FINAL:")[-1].strip() if "FINAL:" in out else out.strip()
    except Exception:
        ans = ""
    ans = re.sub(r"```.*?```", "", ans, flags=re.S)          # 코드블럭 제거
    ans = re.sub(r"(?is)^\s*thought:\s*", "", ans)            # 앞머리 Thought 라벨 제거
    ans = (ans or fallback).strip()
    print("FINAL: " + ans.replace("\n", " "))  # 확장이 결과로 잡도록 한 줄로 (JSON/일반 모드 공통). 웹은 RESULT 의 여러 줄 답을 씀
    return ans


# ── 빠른 길: 모델에게 짧게(생각 모드 끔) "이 질문을 어떻게 처리할지" 먼저 물어 보고,
#   날씨·검색이면 코드가 자료를 먼저 가져와 모델을 한 번만 불러 답, 바로 답할 질문이면 한 번에 답.
#   사진·계산·파일·여러 단계(agent) 이거나 판단·자료 가져오기가 실패하면 None → 기존 단계 루프. AGENT_FAST=0 으로 끔.
#   _route 는 판단만 하는 자리라 나중에 다른 판단 모델(예: Jev)로 바꿔 끼울 수 있음.
_ROUTE_SYS = (
    "너는 질문 분류기다. 사용자 질문을 보고 JSON 하나만 출력한다: "
    '{"route": "answer|weather|search|agent", "city": "", "query": ""}\n'
    "- weather: 날씨·기온·비/눈·우산·미세먼지 질문. city 에 영어 도시 이름 (서울→Seoul, 부산→Busan). 장소가 없으면 이전 대화의 장소, 그것도 없으면 Seoul.\n"
    "- search: 너의 학습 지식이 낡았을 수 있는 것 — 최신·현재·요즘 정보, 뉴스, 가격·시세·환율·주가, 실존 인물·회사·제품의 현재 상태, "
    "버전·출시·발표, 경기 결과·순위·일정, 오늘/최근 일어난 일. 확실히 안다고 생각해도 이런 것은 search 다. "
    "query 에 검색어를 짧게 (핵심어 + 필요하면 연도). 기억 속 제품 모델명·숫자를 검색어에 넣지 마라.\n"
    "- agent: 계산·날짜/나이/D-day·단위 변환, 사진·이미지·그림 찾기나 보기, 첨부 파일·OCR·문제 풀기, 기억해 달라는 요청, 여러 단계 작업.\n"
    "- answer: 잡담·인사, 변하지 않는 상식·개념 설명, 번역, 글 다듬기·작성, 조언.\n"
    "애매하면 agent. JSON 외에는 아무것도 쓰지 마라.")


def _quick_call(messages, num_predict=80):
    """생각 모드 끄고 짧게 부르는 모델 호출 (판단용, 화면에 안 흘림)"""
    body = {"model": MODEL, "messages": messages, "stream": False, "think": False, "format": "json", "keep_alive": -1,
            "options": {"temperature": 0, "num_predict": num_predict, "num_ctx": int(os.environ.get("AGENT_NUM_CTX", "8192"))}}
    for _ in range(2):
        try:
            req = urllib.request.Request(OLLAMA, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)["message"]["content"]
        except urllib.error.HTTPError as e:
            if "think" in body and "think" in e.read().decode("utf-8", "replace").lower():
                body.pop("think")  # think 옵션을 못 받는 모델 → 빼고 다시
                continue
            raise
    return ""


def _route(task, hist):
    try:
        ctx = f"[이전 대화 끝부분]\n{hist[-600:]}\n\n" if hist else ""
        out = _quick_call([{"role": "system", "content": _ROUTE_SYS},
                           {"role": "user", "content": f"{ctx}질문: {task}"}])
        r = json.loads(out)
        return r if isinstance(r, dict) and r.get("route") in ("answer", "weather", "search", "agent") else None
    except Exception as e:
        _debug(f"route 실패: {e}")
        return None


# ── 일정·알람 (agent/calendar_store.py — 웹 백엔드와 같은 파일) ──
import calendar_store as _cal  # noqa: E402  (같은 폴더)
from datetime import datetime as _dtm, timedelta as _td  # noqa: E402

_CAL_NOTE = ""  # 앱(폰 알람)·웹 푸시가 생겨 "웹 화면이 열려 있을 때만" 안내는 뺌
_AMPM = re.compile(r"오전|오후|아침|저녁|밤|새벽|낮|점심|정오|자정|(?i:\bam\b|\bpm\b)")
_WAKE = re.compile(r"깨워|기상|일어나")


def _date_table(days=14):
    """도구 호출 프롬프트용 날짜표 — 9b 가 '다음주 화요일'·'모레' 의 날짜를 직접 셈하다 틀리지 않게"""
    t = _dtm.now().date()
    names = {0: "오늘", 1: "내일", 2: "모레"}
    items = [f"{t + _td(days=i)}({_cal.WD[(t + _td(days=i)).weekday()]}){'=' + names[i] if i in names else ''}" for i in range(days)]
    mon = t - _td(days=t.weekday())  # '이번 주'·'다음 주' 는 월요일부터 일요일까지 — 9b 가 '다음주 화요일' 을 하루 밀려 세던 문제
    weeks = (f"이번 주 = {mon}(월) ~ {mon + _td(days=6)}(일), "
             f"다음 주 = {mon + _td(days=7)}(월) ~ {mon + _td(days=13)}(일)")
    return "[날짜표] " + ", ".join(items) + f"\n[주] {weeks}\n\n"


# 요일 말 (v3 의 '다음주 화요일' 셈을 함수로 — v9: '토욜'·'일욜' 같은 줄임말, '지난주·저번주' 도)
_WD_RE = re.compile(r"(다다음\s*주|이번\s*주|다음\s*주|담주|지난\s*주|저번\s*주)?\s*([월화수목금토일])(?:요일|욜)")


def _weekday_day(text, now, same=None):
    """글 속 요일 말이 꼭 하나면 그 날짜 (date), 아니면 None. 앞말 없는 'X요일' 이 오늘 요일이면 same (없으면 오늘)"""
    wds = _WD_RE.findall(text or "")
    if len(wds) != 1:
        return None
    wk, wd = wds[0]
    idx, mon = _cal.WD.index(wd), now.date() - _td(days=now.weekday())
    wk = wk.replace(" ", "")
    if wk.startswith("다다음"):
        return mon + _td(days=14 + idx)
    if wk in ("다음주", "담주"):
        return mon + _td(days=7 + idx)
    if wk == "이번주":
        return mon + _td(days=idx)
    if wk in ("지난주", "저번주"):
        return mon - _td(days=7) + _td(days=idx)
    if idx == now.weekday():
        return same or now.date()
    return now.date() + _td(days=(idx - now.weekday()) % 7)  # 다가오는 그 요일


_YEAR_WORD = re.compile(r"\d{2,4}\s*년|작년|재작년|지난|올해|금년|연도|년도")
# 시각 말 ('3시'·'7:30'·오전·저녁 …) — 없으면 모델이 넣은 09:00·00:00 은 지어낸 시각으로 봄 (v9)
_TIME_EXPR = re.compile(r"\d\s*시(?!간)|\d:\d|정오|자정|오전|오후|아침|저녁|밤|새벽|낮|점심|(?i:\bam\b|\bpm\b)")


def _cal_when(raw, task, kind, now):
    """모델이 준 시각을 다듬음 → (datetime, 덧붙일 말). 실패하면 ValueError.
    - 예시·자리표시를 베낀 값(YYYY 등)·엉뚱한 연도 막기, 연도 없이 말한 지난 월·일은 내년으로 (v9)
    - 요일 말은 코드가 날짜를 셈 (v3, v9: 토욜·지난주)
    - '12시반' 인데 모델이 :00 이면 :30 (v9)
    - '3시' 처럼 오전/오후 말이 없고 분도 없으면: 일정은 1~6시를 오후로 (모델이 '3시 회의' 를 03:00 으로 넣던 것).
      알람은 오후로 뒤집지 않음 — 오늘이면 다가오는 시각만 고름 (v9: '낼 6시40분 알람' 이 18:40 이 되던 것)"""
    s = str(raw or "").strip()
    if not s or re.search(r"[A-Za-z]{2,}", s.replace("T", " ").replace("Z", "")):
        raise ValueError(f"시각 형식이 아님: {s!r}")
    dt = _cal.parse_dt(s)
    if not (now.year <= dt.year <= now.year + 1):
        try:
            dt = dt.replace(year=now.year)
            if dt < now - _td(days=1):
                dt = dt.replace(year=now.year + 1)
        except ValueError:
            raise ValueError(f"연도가 이상함: {s!r}")
    # 'N월 N일' 을 연도 없이 말했는데 모델 날짜가 하루 넘게 지났으면 내년 (12월에 '1월 4일' → 2026-01-04 로 넣던 것)
    md = re.findall(r"(\d{1,2})\s*월\s*(\d{1,2})\s*일", task or "")
    if (len(md) == 1 and not _YEAR_WORD.search(task) and (dt.month, dt.day) == (int(md[0][0]), int(md[0][1]))
            and dt.date() < now.date() - _td(days=1)):
        try:
            dt = dt.replace(year=dt.year + 1)
        except ValueError:
            pass
    # 'X요일'·'이번 주/다음 주 X요일' 은 코드가 날짜를 셈 (9b 가 '다음주 화요일' 을 수요일로 하루 밀려 넣던 문제). 요일 말이 하나일 때만
    day = _weekday_day(task, now, same=dt.date())
    if day:
        dt = dt.replace(year=day.year, month=day.month, day=day.day)
    # 'N시반' 인데 모델이 정각을 줬으면 30분 (모델이 '12시반' 을 12:00 으로 넣던 것). 그 시각 말이 하나일 때만
    half = re.findall(r"(?<!\d)(\d{1,2})\s*시\s*반", task or "")
    if len(half) == 1 and len(s) > 10 and dt.minute == 0 and dt.hour % 12 == int(half[0]) % 12:
        dt = dt.replace(minute=30)
    note = ""
    m = re.search(r"(\d{1,2})\s*시(?!간)", task) or re.search(r"(?<!\d)(\d{1,2}):(\d{2})", task)
    h = int(m.group(1)) if m else 0
    if m and not _AMPM.search(task) and 1 <= h <= 11 and dt.hour % 12 == h % 12 and len(s) > 10:
        mins = bool(m.lastindex and m.lastindex >= 2) or bool(re.match(r"\s*(\d{1,2}\s*분|반)", task[m.end():]))
        am, pm = dt.replace(hour=h), dt.replace(hour=h + 12)
        if kind == "alarm":
            if dt.date() == now.date():  # 오늘이면 다가오는 시각 (깨워 달라면 오전만)
                cands = [am, am + _td(days=1)] if _WAKE.search(task) else [am, pm, am + _td(days=1)]
                pick = next(c for c in cands if c > now)
            else:
                pick = dt  # 다른 날 알람은 모델 값 그대로 (오후로 뒤집지 않음)
        else:
            pref = (am if h >= 7 else pm) if not mins else dt  # 분까지 말했으면 모델 값 존중
            if mins and 1 <= dt.hour <= 6:  # v10: '3시반 회의' 에 모델이 03:30 — 분 없는 '3시' 와 같은 오후 규칙 (새벽·오전·아침 말이 있으면 여기 안 옴)
                pref = dt.replace(hour=dt.hour + 12)
            if dt.date() == now.date():
                other = pm if pref.hour < 12 else am
                pick = pref if pref > now else (other if other > now else pref)
            else:
                pick = pref
        if pick != dt or kind == "alarm" and dt.date() == now.date() or not mins:
            note = f"'{h}시'는 {'오전' if pick.hour < 12 else '오후'} {h}시로 봤어요 (아니면 말씀해 주세요)."
        dt = pick
    if kind == "alarm" and dt <= now and dt.date() == now.date():
        dt += _td(days=1)  # 이미 지난 시각의 한 번 알람 → 내일
    return dt, note


def _cal_add_event(title, start, end=None, remind_min=None, note="", all_day=None):
    """namespace 에 주입 — 일정 저장 → 확인 문장"""
    dt = _cal.parse_dt(start)
    ev = _cal.add_event(title=title, start=dt, end=end, remind_min=remind_min, note=note,
                        all_day=(len(str(start).strip()) == 10) if all_day is None else all_day)
    emit({"t": "calendar"})
    return f"일정에 넣음: {_cal.k_event(ev)}"


def _cal_list_events(start_date=None, end_date=None):
    """namespace 에 주입 — 기간 안 일정 (문장 목록)"""
    return [_cal.k_event(e) for e in _cal.list_events(start_date, end_date)] or "저장된 일정 없음"


# 반복 알람은 사용자가 반복 말을 했을 때만 ('7시에 깨워줘' 에 9b 가 가끔 daily 를 넣던 문제 — 프롬프트 규칙만으론 안 막힘)
_REPEAT_CUE = re.compile(r"매일|매일매일|날마다|맨날|평일|주말|주중|매주|마다|반복|(?i:every|daily|weekday|weekend|repeat)")


def _repeat_guard(rep, days, task):
    """반복 말이 없으면 반복을 버리고 한 번 알람으로 → (repeat, days)"""
    if rep not in (None, "", "none") and task and not _REPEAT_CUE.search(task):
        _debug(f"반복 말 없음 → 한 번 알람 (모델 repeat={rep} days={days})")
        return "none", []
    return rep, days


def _cal_set_alarm(time, label="", repeat="none", days=None, _task=None):
    """namespace 에 주입 — 알람 저장 → 확인 문장"""
    repeat, days = _repeat_guard(repeat, days, _task)
    a = _cal.add_alarm(time=time, label=label, repeat=repeat, days=days or [])
    emit({"t": "calendar"})
    return f"알람 맞춤: {_cal.k_alarm(a)}"


def _cal_list_alarms():
    return [_cal.k_alarm(a) for a in _cal.list_alarms()] or "저장된 알람 없음"


def _cal_add_todo(title, due=None, note=""):
    """namespace 에 주입 — 할 일 저장 → 확인 문장"""
    t = _cal.add_todo(title=title, due=due, note=note)
    emit({"t": "calendar"})
    return f"할 일에 넣음: {_cal.k_todo(t)}"


def _cal_list_todos(status="open"):
    return [_cal.k_todo(t) for t in _cal.list_todos(status)] or "할 일 없음"


_TODO_TOOLS = ("add_todo", "list_todos", "complete_todo", "delete_todo")
_LEDGER_TOOLS = ("add_expense", "list_expenses", "ledger_summary", "delete_expense")
_CAL_TOOLS = ("add_event", "list_events", "delete_event", "set_alarm", "list_alarms", "change_alarm") + _TODO_TOOLS + _LEDGER_TOOLS
# 사용자 글에 날짜·시각 말이 하나도 없으면 모델이 지어낸 마감은 버림
_WHEN_WORDS = re.compile(r"\d|오늘|내일|모레|글피|요일|이번|다음|주말|월말|까지|마감|아침|저녁|오전|오후|밤|점심|새벽|낮|정오|자정|뒤|후에")
_ALL_WORDS = re.compile(r"전부|모두|다\s*(지워|삭제|끝|완료|했|체크)|싹|all", re.I)
# '치과 예약 일정 취소해줘' 에 모델이 list_events 를 부르던 것 — 지우라는 명령 + 일정 말이면 제목으로 찾아 하나일 때만 지움
_EV_DEL_VERB = re.compile(r"(취소|삭제)\s*(해|시켜|하자|할래|부탁)|지워|지우자|없애|빼\s*(줘|버려)|빼(?=\s|$|[.!~])|없어졌")  # v10: 없어졌어·'일정에서 빼'
_EV_NOUN = re.compile(r"일정|약속|예약|미팅|회의|캘린더")
_EV_DEL_ASK = re.compile(r"법|방법|어떻게|어떡|할\s*수\s*있|되나|될까|도\s*(돼|되)|가능|\?")
_EV_GENERIC = {"일정", "약속", "예약", "미팅", "회의", "캘린더"}


def _event_delete_redirect(task, now):
    """list_events 대신 지워야 하는 말이면 → ("delete", args) 하나만 맞을 때 / ("ask", 답) 여러 개 / None 그대로 보기"""
    if not (_EV_DEL_VERB.search(task) and _EV_NOUN.search(task)) or _EV_DEL_ASK.search(task) or _ALL_WORDS.search(task):
        return None
    ns = lambda x: re.sub(r"\s+", "", x)
    evs = [e for e in _cal.list_events() if _cal.parse_dt(e["start"]) >= now - _td(days=1)]
    hit = [e for e in evs if e.get("title") and ns(e["title"]) in ns(task)]
    if not hit:
        hit = [e for e in evs if any(len(w) >= 2 and w not in _EV_GENERIC and w in task for w in str(e.get("title") or "").split())]
    if not hit:
        # v10: '오늘 회의 없어졌어' — 일반어('회의')라도 날짜 말(오늘·낼·요일·N일)로 그 날 일정을 좁혀 제목에 그 낱말이 든 것이 꼭 하나면
        day = _say_day(task, now)
        if day:
            hit = [e for e in evs if e["start"][:10] == str(day)
                   and any(len(w) >= 2 and w in task for w in str(e.get("title") or "").split())]
            if len(hit) != 1:
                hit = []
    if not hit:
        return None
    if len(hit) == 1:
        return "delete", {"keyword": hit[0]["title"], "date": hit[0]["start"][:10]}
    return "ask", "여러 개가 맞아요 — 어느 것을 지울지 알려 주세요:\n\n" + "\n".join("- " + _cal.k_event(e) for e in hit)


# '약 먹기 알람 꺼줘' 에 모델이 list_alarms 를 부르던 것 (D25 와 같은 꼴) — 끄라/지우라는 명령 + 알람 말이면 이름으로 찾아 하나일 때만
_AL_OFF_VERB = re.compile(r"꺼\s*(줘|주|버|놔|둬|라|$)|끄자|끌래")
_AL_NOUN = re.compile(r"알람|알림")


def _alarm_change_redirect(task):
    """list_alarms 대신 끄거나 지워야 하는 말이면 → ("do", 답) 하나만 바꿨을 때 / ("ask", 답) 여러 개 / None 그대로 보기"""
    off = bool(_AL_OFF_VERB.search(task))
    if not ((off or _EV_DEL_VERB.search(task)) and _AL_NOUN.search(task)) or _EV_DEL_ASK.search(task) or _ALL_WORDS.search(task):
        return None
    ns = lambda x: re.sub(r"\s+", "", x)
    hit = [a for a in _cal.list_alarms() if ns(a.get("label") or "") and ns(a["label"]) in ns(task)]
    if len(hit) > 1:  # '기상' 과 '주말 기상' 처럼 겹치면 가장 긴 이름만 남김
        top = max(len(ns(a["label"])) for a in hit)
        hit = [a for a in hit if len(ns(a["label"])) == top]
    if not hit:
        return None
    if len(hit) > 1:  # 같은 이름이 여럿이면 바꾸지 않고 물음
        return "ask", "여러 개가 맞아요 — 어느 알람인지 알려 주세요:\n\n" + "\n".join("- " + _cal.k_alarm(a) for a in hit)
    a = hit[0]  # 하나만 바꿈 — '끄다' 는 change_alarm(action=off) 처럼 enabled=False, '지워·삭제·취소' 는 delete
    if off:
        _cal.update_alarm(a["id"], enabled=False)
    else:
        _cal.delete_alarm(a["id"])
    emit({"t": "calendar"})
    return "do", f"알람 1개를 {'껐어요' if off else '지웠어요'}:\n\n- " + _cal.k_alarm({**a, "enabled": True})


def _todo_find(which, pool):
    w = re.sub(r"\s+", " ", str(which or "")).strip()
    w = re.sub(r"\s*(할\s*일|하기|은|는|을|를)$", "", w).strip()
    if not w:
        return []
    ns = lambda x: re.sub(r"\s+", "", x)
    return [t for t in pool if ns(w) in ns(t["title"]) or ns(t["title"]) in ns(w)]


def _todo_tool(name, args, task, now):
    """할 일 도구 실행 → 답 문장 (코드 틀, 모델 다시 안 부름)"""
    if name == "add_todo":
        title = re.sub(r"\s+", " ", str(args.get("title") or "")).strip()[:120]
        title = re.sub(r"\s*(을|를)?\s*(할\s*일|할일)(에|로)?\s*(추가|넣어|등록).*$", "", title).strip()
        if not title or title.lower() in ("title", "제목", "할 일", "할일", "todo", "task", "이름", "내용"):
            raise ValueError("제목이 없음")
        raw = str(args.get("due") or "").strip()
        due, note = None, ""
        secs = 0
        if re.search(r"(초|분|시간)\s*(뒤|후|있다|지나)", task):  # "3시간 뒤까지" — 코드가 직접 셈
            for n, u in re.findall(r"(\d+)\s*(초|분|시간)", task):
                secs += int(n) * {"초": 1, "분": 60, "시간": 3600}[u]
        if 0 < secs <= 30 * 24 * 3600:
            due = _cal.fmt_dt((now + _td(seconds=secs)).replace(second=0))
        elif raw and _WHEN_WORDS.search(task):
            dt, note = _cal_when(raw, task, "event", now)
            due = str(dt.date()) if len(raw) == 10 else _cal.fmt_dt(dt.replace(second=0))
        t = _cal.add_todo(title=title, due=due)
        emit({"t": "calendar"})
        ans = f"✅ 할 일에 넣었어요: **{t['title']}**" + (f" ({_cal.k_due(t['due'])}까지)" if t["due"] else "")
        if t["due"] and len(t["due"]) > 10:
            ans += " — 그 시각에 알려 드릴게요."
        return ans + (f"\n\n{note}" if note else "")
    if name == "list_todos":
        f = str(args.get("filter") or "미완료").strip()
        today = now.date()
        if f == "완료":
            ts, label = _cal.list_todos("done")[:20], "끝낸 일"
        elif f == "전체":
            ts, label = _cal.list_todos("all"), "할 일 (전체)"
        elif f == "오늘":
            ts = [t for t in _cal.list_todos("open") if t.get("due") and _cal.parse_dt(t["due"]).date() <= today]
            label = "오늘까지 할 일"
        else:
            ts, label = _cal.list_todos("open"), "할 일"
        if not ts:
            return {"완료": "끝낸 할 일이 없어요.", "오늘": "오늘까지 할 일은 없어요."}.get(f, "할 일이 없어요.")
        lines = [f"**{label}** ({len(ts)}개)", ""]
        for t in ts:
            late = not t.get("done") and t.get("due") and (_cal.parse_dt(t["due"]) < now if len(t["due"]) > 10 else _cal.parse_dt(t["due"]).date() < today)
            lines.append(("- ☑ " if t.get("done") else "- ☐ ") + t["title"] + (f" — {_cal.k_due(t['due'], today)}까지" if t.get("due") and not t.get("done") else "") + (" (지남)" if late else ""))
        return "\n".join(lines)
    if name in ("complete_todo", "delete_todo"):
        which = str(args.get("which") or "").strip()
        if name == "complete_todo":
            done = args.get("done", True)
            done = not (done is False or str(done).lower() in ("false", "0", "no"))
            pool = _cal.list_todos("open" if done else "done")
        else:
            pool = _cal.list_todos("all")
        if which.lower() in ("all", "전부", "모두", "다") and _ALL_WORDS.search(task):
            hit = pool
        elif name == "delete_todo" and which in ("완료", "끝낸 것", "done") and re.search(r"완료|끝낸|체크한|한 것|했던", task):
            hit = [t for t in pool if t.get("done")]
        else:
            hit = _todo_find(which, pool)
        if not hit:
            return ("해당하는 할 일을 찾지 못했어요." if pool else "할 일이 없어요.") + (" '할 일 보여줘' 라고 하면 목록을 볼 수 있어요." if pool else "")
        if len(hit) > 1 and not (which.lower() in ("all", "전부", "모두", "다", "완료", "끝낸 것", "done")):
            return "여러 개가 맞아요 — 어느 것인지 알려 주세요:\n\n" + "\n".join("- " + t["title"] for t in hit)
        for t in hit:
            if name == "delete_todo":
                _cal.delete_todo(t["id"])
            else:
                _cal.update_todo(t["id"], done=done)
        emit({"t": "calendar"})
        if name == "delete_todo":
            verb = "할 일에서 지웠어요"
        else:
            verb = "끝냈어요 ✅" if done else "다시 할 일로 돌렸어요"
        return (f"{len(hit)}개를 " if len(hit) > 1 else "") + f"{verb}:\n\n" + "\n".join("- " + t["title"] for t in hit)
    raise ValueError(f"모르는 도구 {name}")


# ── 가계부 (agent/ledger_store.py — data/ledger.json). 금액·날짜는 코드가 사용자 글에서 읽음 (9b 는 숫자에 약함)
import ledger_store as _led  # noqa: E402  (같은 폴더)


def _led_add_expense(amount, memo="", category=None, date=None, type="expense"):
    """namespace 에 주입 — 가계부 기록 → 확인 문장"""
    e = _led.add_entry(amount=amount, memo=memo, category=category, date=date, type=type)
    emit({"t": "calendar"})
    return f"가계부에 기록: {_led.k_entry(e)}"


def _led_list_expenses(start_date=None, end_date=None):
    return [_led.k_entry(e) for e in _led.list_entries(start_date, end_date)] or "기록 없음"


def _led_period(args, task, now):
    """→ (시작 date, 끝 date, 이름). 사용자 글의 말이 모델 값보다 먼저"""
    t = now.date()
    p = str(args.get("period") or "").replace(" ", "")
    tx = task.replace(" ", "")
    for w, key in (("지난달", "지난달"), ("저번달", "지난달"), ("이번주", "이번주"), ("이번달", "이번달"), ("어제", "어제"), ("오늘", "오늘")):
        if w in tx:
            p = key
            break
    first = t.replace(day=1)
    if p == "오늘":
        return t, t, "오늘"
    if p == "어제":
        y = t - _td(days=1)
        return y, y, "어제"
    if p == "이번주":
        mon = t - _td(days=t.weekday())
        return mon, mon + _td(days=6), "이번 주"
    if p == "지난달":
        last = first - _td(days=1)
        return last.replace(day=1), last, f"{last.month}월"
    return first, (first + _td(days=32)).replace(day=1) - _td(days=1), "이번 달"


def _led_month(args, task, now):
    """→ 'YYYY-MM'. '지난달'·'N월' 은 코드가 읽음"""
    t = now.date()
    tx = task.replace(" ", "")
    if "지난달" in tx or "저번달" in tx:
        return (t.replace(day=1) - _td(days=1)).strftime("%Y-%m")
    m = re.search(r"(\d{1,2})월", task)
    if m and 1 <= int(m.group(1)) <= 12:
        mo = int(m.group(1))
        return f"{t.year if mo <= t.month else t.year - 1}-{mo:02d}"
    raw = str(args.get("month") or "")
    if re.fullmatch(r"\d{4}-\d{2}", raw) and now.year - 1 <= int(raw[:4]) <= now.year and 1 <= int(raw[5:]) <= 12:
        return raw
    return t.strftime("%Y-%m")


_LED_DAY_WORDS = re.compile(r"(?:다다음\s*주|이번\s*주|다음\s*주|담주|지난\s*주|저번\s*주)?\s*[월화수목금토일](?:요일|욜)(?:\s*에|날)?|(?<!\d)\d{1,2}\s*일\s*(?:에|날)?(?!\s*(?:전|뒤|후|간|동안))")


def _led_weekday_day(task, now):
    """가계부 날짜 (v10): '지난주 금요일' → 그 날, 앞말 없는 'X요일' → 오늘이거나 지난 그 요일, '8일에' → 이번 달 8일 (앞이면 지난달). 없으면 None"""
    t = now.date()
    d = _weekday_day(task, now)
    if d is not None:
        if d > t and not re.search(r"다음\s*주|담주|다다음|이번\s*주", task):
            d -= _td(days=7)  # 쓴 돈은 지난 날 — 앞말 없는 '금요일' 은 지난 금요일
        return d if d <= t else None
    m = re.findall(r"(?<![\d월])(\d{1,2})\s*일(?!\s*(?:전|뒤|후|간|동안|치))", task)
    if len(m) == 1 and 1 <= int(m[0]) <= 31:
        try:
            d = t.replace(day=int(m[0]))
            if d > t:
                last = t.replace(day=1) - _td(days=1)
                d = last.replace(day=int(m[0]))
            return d
        except ValueError:
            return None
    return None


# 6. 의도 안전장치 (v10): 금액만 있는 짧은 소비 말 ('다이소 4800', '지난주 금요일 영화 15000') 을 모델이 검색·조회로 보낼 때
_EXP_ASK = re.compile(r"\?|뭐|무엇|뭔|어디|어떻게|알려|검색|찾아|얼마|언제|누구|왜|가격|시세|환율|주가|몇|추천|비교|후기|있어|있나|이야|인가|일까|"
                      r"넘어|넘었|맞아|맞지|보여|내역|목록|합계|요약|정리|썼지|썼더라|했지|뉴스|날씨|지워|지우|삭제|취소|빼|없애|수정|바꿔|고쳐")


def _expense_statement(task, max_words=5):
    """질문·검색·지우기 말 없이 (한글 낱말 + 금액) 만 있는 짧은 말이면 True. 숫자만 있으면 1000 이상·10 의 배수·연도(1900~2100) 아님"""
    t = (task or "").strip()
    if len(t.split()) > max_words or _EXP_ASK.search(t) or not re.search(r"[가-힣]{2}", t):
        return False
    amt, span = _led.find_amount(t)
    if not amt:
        return False
    if not re.search(r"[원만천백억]", t[span[0]:span[1]]) and (amt < 1000 or amt % 10 or 1900 <= amt <= 2100):
        return False
    return True


# 6b. '알람 1시간 반 뒤에' 에 모델이 도구 없이 이름을 되물을 때 — 지금부터의 시간이 분명하면 이름 없이 맞춤
_REL_ALARM = re.compile(r"\d+\s*(?:초|분|시간)(?:\s*\d+\s*분)?(?:\s*반)?\s*(?:뒤|후|있다|지나)")
_REL_ALARM_NO = re.compile(r"법|방법|어떻게|\?|몇\s*시|끄|꺼|취소|삭제|지워|없애|목록|있어|됐|뭐|날씨|어때|어떨|결과|뉴스")


def _ledger_tool(name, args, task, now):
    """가계부 도구 실행 → 답 문장 (코드 틀, 모델 다시 안 부름)"""
    today = now.date()
    if name == "add_expense":
        amount, span = _led.find_amount(task)
        if not amount:  # 글에 금액이 없으면 모델 값 (그래도 없으면 물어봄)
            try:
                amount = int(float(str(args.get("amount") or 0).replace(",", "")))
            except ValueError:
                amount = 0
        if amount <= 0:
            return "얼마였는지 알려 주세요. (예: '점심 9000원')"
        typ = _led.guess_type(task)  # 수입은 글의 돈 말로만 (모델의 type 은 "택배 받았어" 도 income 으로 줄 수 있어 안 믿음)
        memo = re.sub(r"\s+", " ", str(args.get("memo") or "")).strip()
        memo = _led.clean_memo(memo, _led.find_amount(memo)[1]) if memo else ""
        if not memo or memo.lower() in ("memo", "메모", "내용", "지출", "수입"):
            memo = _led.clean_memo(task, span)
        cats = _led.INCOME_CATS if typ == "income" else _led.EXPENSE_CATS
        guess = _led.guess_category(memo + " " + task, typ)
        cat = guess if guess not in ("기타", "기타수입") else (args.get("category") if args.get("category") in cats else guess)
        day = _led.parse_day(task, today) or _led_weekday_day(task, now)
        if day is not None:  # v10: 요일·N일 말은 메모에서 뺌 ('지난주 금요일 영화' → '영화')
            memo = re.sub(r"\s+", " ", _LED_DAY_WORDS.sub(" ", memo)).strip() or memo
        if day is None and args.get("date") and re.search(r"어제|그제|그저께|일\s*전|\d+\s*일|\d+/\d+", task):
            try:
                d = _cal.parse_dt(args["date"]).date()
                day = d if today - _td(days=366) <= d <= today else None
            except Exception:
                day = None
        e = _led.add_entry(amount=amount, memo=memo, category=cat, date=str(day or today), type=typ)
        emit({"t": "calendar"})
        s = _led.summary(e["date"][:7])
        mname = "이번 달" if e["date"][:7] == today.strftime("%Y-%m") else f"{int(e['date'][5:7])}월"
        when = "" if e["date"] == str(today) else ("어제 " if e["date"] == str(today - _td(days=1)) else f"{int(e['date'][5:7])}/{int(e['date'][8:10])} ")
        memo_s = f" ({e['memo']})" if e["memo"] and e["memo"] != e["category"] else ""
        if typ == "income":
            return f"{_led.ICONS.get(e['category'], '💵')} {when}{e['category']}{memo_s} {_led.k_won(e['amount'])} 수입으로 기록했어요 ({mname} 수입 {_led.k_won(s['income'])})."
        return f"{_led.ICONS.get(e['category'], '📦')} {when}{e['category']}{memo_s} {_led.k_won(e['amount'])} 기록했어요 ({mname} 지출 {_led.k_won(s['expense'])})."
    if name == "list_expenses":
        a, b, label = _led_period(args, task, now)
        cat = args.get("category") if args.get("category") in (_led.EXPENSE_CATS + _led.INCOME_CATS) else None
        es = _led.list_entries(str(a), str(b), category=cat)
        if not es:
            return f"{label}{' ' + cat if cat else ''} 기록이 없어요."
        exp = sum(e["amount"] for e in es if e["type"] == "expense")
        inc = sum(e["amount"] for e in es if e["type"] == "income")
        head = f"**{label}{' ' + cat if cat else ''} 가계부** — 지출 {_led.k_won(exp)}" + (f" · 수입 {_led.k_won(inc)}" if inc else "") + f" ({len(es)}건)"
        lines = [head, ""] + ["- " + _led.k_entry(e, with_date=(a != b)) for e in es[:20]]
        if len(es) > 20:
            lines.append(f"- … 외 {len(es) - 20}건")
        return "\n".join(lines)
    if name == "ledger_summary":
        month = _led_month(args, task, now)
        s = _led.summary(month)
        mname = f"{int(month[5:])}월" if month[:4] == str(today.year) else f"{month[:4]}년 {int(month[5:])}월"
        if not s["count"]:
            return f"{mname} 가계부 기록이 없어요."
        lines = [f"**{mname} 가계부**", "", f"- 지출 {_led.k_won(s['expense'])} · 수입 {_led.k_won(s['income'])} · 남은 돈 {s['balance']:,}원"]
        if s["by_category"]:
            lines += ["", "지출 많은 순:"]
            for i, c in enumerate(s["by_category"][:5], 1):
                pct = round(c["amount"] * 100 / s["expense"]) if s["expense"] else 0
                lines.append(f"{i}. {_led.ICONS.get(c['category'], '📦')} {c['category']} {_led.k_won(c['amount'])} ({pct}%)")
        return "\n".join(lines)
    if name == "delete_expense":
        which = str(args.get("which") or "").strip()
        es = _led.list_entries(str(today - _td(days=62)), None)
        if not es:
            return "지울 가계부 기록이 없어요."
        if not which or which.lower() in ("last", "방금", "마지막", "최근") or re.search(r"방금|마지막|최근|아까", task):
            hit = [max(es, key=lambda e: e.get("created") or "")]
        else:
            w = re.sub(r"\s*(기록|내역|지출|은|는|을|를)$", "", which).replace(" ", "")
            hit = [e for e in es if w and (w in (e.get("memo") or "").replace(" ", "") or w == e.get("category"))]
            amt = _led.parse_amount(task)
            if amt:
                hit = [e for e in hit if e["amount"] == amt] or hit
        if not hit:
            return "해당하는 기록을 찾지 못했어요. '이번 달 가계부 보여줘' 라고 하면 내역을 볼 수 있어요."
        if len(hit) > 1:
            return "여러 개가 맞아요 — 어느 것인지 알려 주세요 (금액을 같이 말하면 좋아요):\n\n" + "\n".join("- " + _led.k_entry(e) for e in hit[:10])
        _led.delete_entry(hit[0]["id"])
        emit({"t": "calendar"})
        return f"🗑️ 가계부에서 지웠어요: {_led.k_entry(hit[0])}"
    raise ValueError(f"모르는 도구 {name}")


_DEL_STOP = re.compile(r"오늘|내일|낼|모레|글피|어제|이번\s*주|다음\s*주|담주|다다음\s*주|지난\s*주|저번\s*주|[월화수목금토일](?:요일|욜)|"
                       r"\d+\s*(?:월|일|시|분)|\d{4}-\d{2}-\d{2}|오전|오후|아침|저녁|밤|새벽|점심|낮")
_DEL_META = {"일정", "캘린더", "스케줄", "스케쥴", "거", "것", "그거", "꺼", "좀", "다", "그", "저", "그날", "날"}
_DEL_VERBS = re.compile(r"^(취소|삭제|지워|지우|빼|없애|없어졌|깨졌|취소됐|취소돼|해줘|해|줘|주세요)")


def _del_tokens(kw):
    """지울 일정 말 → 제목에서 찾을 낱말들 (날짜 말·조사·동사·'일정' 같은 말 뺌)"""
    out = []
    for w in _DEL_STOP.sub(" ", str(kw or "")).split():
        if len(w) > 2:  # 조사 (두 글자 낱말은 그대로 — '회의'·'치과' 의 끝 글자를 조사로 자르지 않게)
            w = re.sub(r"(에서|으로|이랑|하고|까지|부터|은|는|을|를|에|도|랑)$", "", w)
        if not w or w in _DEL_META or _DEL_VERBS.match(w):
            continue
        out.append(w)
    return out


def _say_day(text, now):
    """글 속 날짜 말 → date (오늘·내일·모레·요일·N일·N월 N일). 없거나 여럿이면 None"""
    t = now.date()
    days = set()
    for w, n in (("오늘", 0), ("내일", 1), ("낼", 1), ("모레", 2)):
        if re.search(rf"(?<!글){w}", text):
            days.add(t + _td(days=n))
    d = _weekday_day(text, now)
    if d:
        days.add(d)
    for mo, dd in re.findall(r"(?:(\d{1,2})\s*월\s*)?(?<!\d)(\d{1,2})\s*일(?!\s*(?:전|뒤|후|간|동안))", text):
        try:
            x = t.replace(month=int(mo), day=int(dd)) if mo else t.replace(day=int(dd))
            if x < t - _td(days=1):
                x = x.replace(year=x.year + 1) if mo else (x.replace(month=x.month % 12 + 1, year=x.year + (x.month == 12)))
            days.add(x)
        except ValueError:
            pass
    return days.pop() if len(days) == 1 else None


_RANGE_KNOWN = ("오늘", "내일", "이번주", "다음주", "이번달", "앞으로", "날짜")


def _cal_range(args, now, task=""):
    """list_events 의 range → (시작 날짜, 끝 날짜, 이름)"""
    t = now.date()
    rng = str(args.get("range") or "").strip()
    if rng not in _RANGE_KNOWN and not args.get("start_date"):
        # v9: 모델이 enum 밖의 말('토요일'·'토욜'·'담주 일욜'·'낼')을 주면 코드가 날짜로 셈 ('토욜에 뭐 있더라' 에 오늘 일정을 답하던 것)
        r2 = re.sub(r"\s+", "", rng)
        r2 = r2 + "요일" if re.fullmatch(r"[월화수목금토일]", r2) else rng
        day = _weekday_day(r2, now) or _weekday_day(task, now)
        if day is None and re.fullmatch(r"낼|내일", r2):
            day = t + _td(days=1)
        elif day is None and r2 == "모레":
            day = t + _td(days=2)
        elif day is None and re.fullmatch(r"\d{4}-\d{2}-\d{2}", rng):
            try:
                day = _cal.parse_dt(rng).date()
            except Exception:
                day = None
        if day is not None:
            return day, day, _cal.k_date(day)
    if rng == "내일":
        return t + _td(days=1), t + _td(days=1), "내일"
    if rng == "이번주":
        mon = t - _td(days=t.weekday())
        return mon, mon + _td(days=6), "이번 주"
    if rng == "다음주":
        mon = t - _td(days=t.weekday()) + _td(days=7)
        return mon, mon + _td(days=6), "다음 주"
    if rng == "이번달":
        first = t.replace(day=1)
        nxt = (first + _td(days=32)).replace(day=1)
        return first, nxt - _td(days=1), f"{t.month}월"
    if rng == "날짜" or args.get("start_date"):
        try:
            a = _cal.parse_dt(args.get("start_date")).date()
            b = _cal.parse_dt(args.get("end_date") or args.get("start_date")).date()
            if a.year < now.year - 1 or a.year > now.year + 1:
                raise ValueError
            b = max(a, b)
            return a, b, (_cal.k_date(a) if a == b else f"{_cal.k_date(a)}~{_cal.k_date(b)}")
        except Exception:
            pass
    if rng == "앞으로":
        return t, t + _td(days=30), "앞으로 30일"
    return t, t, "오늘"


def _cal_tool(name, args, task):
    """일정·알람 도구 실행 → 사용자에게 보일 답 문장 (모델을 다시 부르지 않음)"""
    now = _dtm.now().replace(second=0, microsecond=0)
    if name in _TODO_TOOLS:
        return _todo_tool(name, args, task, now)
    if name in _LEDGER_TOOLS:
        return _ledger_tool(name, args, task, now)
    if name == "add_event":
        title = re.sub(r"\s+", " ", str(args.get("title") or "")).strip()
        if not title or title.lower() in ("title", "제목", "일정"):
            raise ValueError("제목이 없음")
        raw = str(args.get("start") or "").strip()
        dt, note = _cal_when(raw, task, "event", now)
        all_day = len(raw) == 10
        if not all_day and ((dt.hour, dt.minute) in ((9, 0), (0, 0)) or abs(dt.hour * 60 + dt.minute - now.hour * 60 - now.minute) <= 1) \
                and not _TIME_EXPR.search(task):  # v10: 지금 시각(예: 09:30)을 넣은 것도 지어낸 시각 ('토욜 동창회')
            # v9: '일욜 결혼식' 처럼 시각을 안 말했는데 모델이 09:00·00:00 을 넣으면 종일 일정으로
            all_day, note = True, ""
            dt = dt.replace(hour=0, minute=0)
        end = None
        if args.get("end"):
            try:
                end, _ = _cal_when(args["end"], "", "event", now)
                end = end if end > dt else None
            except ValueError:
                end = None
        rm = args.get("remind_min")
        try:
            rm = int(rm) if rm not in (None, "", 0, "0") else None
        except (TypeError, ValueError):
            rm = None
        if rm is not None and not re.search(r"알려|알림|리마인|미리", task):
            rm = None  # 사용자가 말하지 않은 알림을 모델이 지어낸 것
        ev = _cal.add_event(title=title, start=dt, end=end, all_day=all_day, note=str(args.get("note") or ""), remind_min=rm)
        emit({"t": "calendar"})
        when = _cal.k_date(dt) + ("" if all_day else f" {dt:%H:%M}")
        ans = f"{when} **{ev['title']}** — 일정에 넣었어요."
        if rm:
            ans += f" {rm}분 전에 알려 드릴게요."
        return ans + (f"\n\n{note}" if note else "")
    if name == "list_events":
        a, b, label = _cal_range(args, now, task)
        evs = _cal.list_events(str(a), str(b))
        if not evs:
            return f"{label} 일정은 없어요."
        lines = [f"**{label} 일정** ({len(evs)}개)", ""] + ["- " + _cal.k_event(e) + (f" (알림 {e['remind_min']}분 전)" if e.get("remind_min") else "") for e in evs]
        return "\n".join(lines)
    if name == "delete_event":
        kw = str(args.get("keyword") or args.get("title") or "").strip()
        day = str(args.get("date") or "").strip()[:10]
        up = [e for e in _cal.list_events() if _cal.parse_dt(e["start"]) >= now - _td(days=1)]
        evs = _cal.list_events(day, day) if day else up
        hit = [e for e in evs if not kw or kw in e["title"] or e["title"] in kw]
        if not kw and not (day and args.get("all")):
            hit = []
        if not hit and kw and not args.get("all"):
            # v9: 제목이 통째로 안 들어 있으면 낱말로 — 날짜 말·조사·동사를 빼고 남은 낱말이 모두 제목에 있어야 함
            # ('토욜 친구 약속' → 친구·약속 → '친구 저녁 약속'). 날짜를 말했으면 그 날 것으로 좁힘. 하나일 때만 지움 (v6 안전장치 그대로)
            toks = _del_tokens(kw)
            ns = lambda x: re.sub(r"\s+", "", x)
            cand = [e for e in up if all(w in ns(e["title"]) for w in toks)] if toks else []
            want = day or _say_day(kw, now) or _say_day(task, now)
            if want and cand:
                on = [e for e in cand if e["start"][:10] == str(want)]
                if not on:
                    return ("그 날에는 맞는 일정이 없어요 — 이 일정인가요? 맞으면 날짜와 함께 다시 말씀해 주세요:\n\n"
                            + "\n".join("- " + _cal.k_event(e) for e in cand))
                cand = on
            hit = cand
        if not hit:
            return "지울 일정을 찾지 못했어요." + (" 이번 주 일정을 보여 드릴까요?" if not day else "")
        if len(hit) > 1 and not args.get("all"):
            return "여러 개가 맞아요 — 어느 것인지 날짜로 알려 주세요:\n\n" + "\n".join("- " + _cal.k_event(e) for e in hit)
        for e in hit:
            _cal.delete_event(e["id"])
        emit({"t": "calendar"})
        return "지웠어요:\n\n" + "\n".join("- " + _cal.k_event(e) for e in hit)
    if name == "set_alarm":
        rep = args.get("repeat") or "none"
        rep = rep if rep in _cal.REPEATS else "none"
        days = _cal._days(args.get("days"))
        if rep == "weekly" and not days:
            rep = "none"
        rep, days = _repeat_guard(rep, days, task)
        note = ""
        try:
            mins = int(args.get("in_minutes") or 0)
        except (TypeError, ValueError):
            mins = 0
        # "3초 뒤", "1시간 30분 후" — 상대 시간은 모델 값 대신 사용자 글에서 코드가 직접 셈 (초를 분으로 넣던 문제)
        secs = 0
        if re.search(r"(초|분|시간)(\s*반)?\s*(뒤|후|있다|지나)", task):
            for n, u in re.findall(r"(\d+)\s*(초|분|시간)", task):
                secs += int(n) * {"초": 1, "분": 60, "시간": 3600}[u]
            if re.search(r"\d\s*시간\s*반", task):  # v10: '1시간 반 뒤' = 90분
                secs += 1800
        if 0 < secs <= 7 * 24 * 3600:
            dt = _dtm.now().replace(microsecond=0) + _td(seconds=secs)
        elif 0 < mins <= 7 * 24 * 60 and not args.get("time"):
            dt = now + _td(minutes=mins)
        else:
            dt, note = _cal_when(args.get("time"), task, "alarm", now)
        label = re.sub(r"\s+", " ", str(args.get("label") or "")).strip()[:60]
        label = re.sub(r"\s*(알람|알림)$", "", label).strip()  # "기상 알람 알람을" 처럼 겹치지 않게
        if label in ("알람", "알림", "label", "이름") or re.fullmatch(r"\d+\s*(초|분|시간)\s*(뒤|후)?", label):
            label = ""
        if rep != "none":  # 반복이면 처음 울릴 날짜를 다가오는 첫 날로 (오늘 그 시각부터 셈)
            a0 = {"time": _cal.fmt_dt(_dtm.combine(now.date(), dt.time())), "repeat": rep, "days": days, "enabled": True}
            dt = _cal.next_fire(a0, now) or dt
        a = _cal.add_alarm(time=dt, label=label, repeat=rep, days=days)
        emit({"t": "calendar"})
        if rep == "none":
            when = ("오늘" if dt.date() == now.date() else "내일" if dt.date() == now.date() + _td(days=1) else _cal.k_date(dt)) + (f" {dt:%H:%M:%S}" if dt.second else f" {dt:%H:%M}")
        else:
            when = f"{_cal.k_repeat(a)} {dt:%H:%M}"
        ans = f"⏰ {when}{' ' + label if label else ''} 알람을 맞췄어요."
        return ans + (f"\n\n{note}" if note else "")
    if name == "list_alarms":
        al = _cal.list_alarms()
        if not al:
            return "맞춰 둔 알람이 없어요."
        lines = [f"**알람** ({len(al)}개)", ""]
        for a in al:
            nf = _cal.next_fire(a, now)
            lines.append("- " + _cal.k_alarm(a) + (f" — 다음: {_cal.k_date(nf)} {nf:%H:%M}" if nf else ""))
        return "\n".join(lines)
    if name == "change_alarm":
        which = str(args.get("which") or "all").strip()
        act = args.get("action") if args.get("action") in ("off", "on", "delete") else "off"
        al = _cal.list_alarms()
        if which.lower() in ("all", "전부", "모두", "다", ""):
            hit = al
            named = [a for a in al if a.get("label") and a["label"] in task]
            if named and not _ALL_WORDS.search(task):  # '기상 알람 지워줘' 에 모델이 all 을 줘 알람을 전부 지우던 것 — 이름을 말했으면 그것만
                hit = named
        else:
            hm = re.search(r"(\d{1,2}):(\d{2})", which) or re.search(r"(\d{1,2})\s*시", which)
            if hm:
                hh = int(hm.group(1))
                mm = int(hm.group(2)) if hm.lastindex and hm.lastindex >= 2 else None
                hit = [a for a in al if int(a["time"][11:13]) % 12 == hh % 12 and (mm is None or int(a["time"][14:16]) == mm)]
            else:
                hit = [a for a in al if a.get("label") and (which in a["label"] or a["label"] in which)]
        if not hit:
            return "해당하는 알람을 찾지 못했어요." if al else "맞춰 둔 알람이 없어요."
        for a in hit:
            if act == "delete":
                _cal.delete_alarm(a["id"])
            else:
                _cal.update_alarm(a["id"], enabled=(act == "on"))
        emit({"t": "calendar"})
        verb = {"off": "껐어요", "on": "켰어요", "delete": "지웠어요"}[act]
        return f"알람 {len(hit)}개를 {verb}:\n\n" + "\n".join("- " + _cal.k_alarm({**a, "enabled": True}) for a in hit)
    raise ValueError(f"모르는 도구 {name}")


_WD_ENUM = list(_cal.WD)
_TOOLS = [
    {"type": "function", "function": {"name": "add_event", "description": "일정·약속을 캘린더에 저장한다 ('일정 넣어줘/추가해/잡아줘').",
        "parameters": {"type": "object", "properties": {
            "title": {"type": "string", "description": "짧은 제목 (날짜·시각 말은 빼고)"},
            "start": {"type": "string", "description": "시작 절대 시각 YYYY-MM-DDTHH:MM — [지금]·[날짜표] 로 계산. 시각이 없으면 YYYY-MM-DD"},
            "end": {"type": "string", "description": "끝 시각 (말했을 때만)"},
            "remind_min": {"type": "integer", "description": "몇 분 전에 알려 달라고 했을 때만 그 분 수"}}, "required": ["title", "start"]}}},
    {"type": "function", "function": {"name": "list_events", "description": "저장된 일정을 보여 준다 ('일정 뭐야/있어?').",
        "parameters": {"type": "object", "properties": {
            "range": {"type": "string", "enum": ["오늘", "내일", "이번주", "다음주", "이번달", "앞으로", "날짜"]},
            "start_date": {"type": "string", "description": "range 가 날짜일 때 YYYY-MM-DD"},
            "end_date": {"type": "string", "description": "range 가 날짜일 때 끝 날짜 YYYY-MM-DD"}}, "required": ["range"]}}},
    {"type": "function", "function": {"name": "delete_event", "description": "저장된 일정을 지운다.",
        "parameters": {"type": "object", "properties": {
            "keyword": {"type": "string", "description": "지울 일정 제목의 일부"},
            "date": {"type": "string", "description": "그 일정의 날짜 YYYY-MM-DD (말했을 때만)"},
            "all": {"type": "boolean", "description": "그 날 일정을 전부 지우라고 했을 때만 true"}}, "required": []}}},
    {"type": "function", "function": {"name": "set_alarm", "description": "알람을 맞춘다 ('~시에 깨워줘', '~분 뒤에 알려줘', '매일 ~시 알람').",
        "parameters": {"type": "object", "properties": {
            "time": {"type": "string", "description": "울릴 절대 시각 YYYY-MM-DDTHH:MM — [지금]·[날짜표] 로 계산"},
            "in_minutes": {"type": "integer", "description": "'N분 뒤/N시간 뒤' 처럼 지금부터의 시간이면 그 분 수"},
            "label": {"type": "string", "description": "알람 이름 (말했을 때만)"},
            "repeat": {"type": "string", "enum": ["none", "daily", "weekdays", "weekly"], "description": "반복. 말이 없으면 none"},
            "days": {"type": "array", "items": {"type": "string", "enum": _WD_ENUM}, "description": "repeat 가 weekly 일 때 요일"}}, "required": []}}},
    {"type": "function", "function": {"name": "list_alarms", "description": "맞춰 둔 알람 목록을 보여 준다.",
        "parameters": {"type": "object", "properties": {}, "required": []}}},
    {"type": "function", "function": {"name": "change_alarm", "description": "알람을 끄거나 켜거나 지운다 ('알람 다 꺼줘', '7시 알람 지워').",
        "parameters": {"type": "object", "properties": {
            "which": {"type": "string", "description": "all 또는 알람 이름이나 시각(HH:MM)"},
            "action": {"type": "string", "enum": ["off", "on", "delete"]}}, "required": ["which", "action"]}}},
    {"type": "function", "function": {"name": "add_todo", "description": "해야 할 일·사야 할 것·마감을 할 일 목록에 넣는다 ('할 일에 추가', '~해야 돼', '~사야 해'). 정해진 시각에 울리는 알람이나 약속은 이것 말고 set_alarm·add_event.",
        "parameters": {"type": "object", "properties": {
            "title": {"type": "string", "description": "사용자가 말한 할 일 (짧게, 날짜·시각 말은 빼고)"},
            "due": {"type": "string", "description": "마감을 말했을 때만: YYYY-MM-DDTHH:MM, 시각이 없으면 YYYY-MM-DD"}}, "required": ["title"]}}},
    {"type": "function", "function": {"name": "list_todos", "description": "할 일 목록을 보여 준다 ('할 일 뭐 있어?').",
        "parameters": {"type": "object", "properties": {
            "filter": {"type": "string", "enum": ["미완료", "오늘", "전체", "완료"], "description": "말이 없으면 미완료"}}, "required": []}}},
    {"type": "function", "function": {"name": "complete_todo", "description": "할 일을 끝냈다고 체크한다 ('~ 했어', '~ 완료'). done=false 면 되돌림.",
        "parameters": {"type": "object", "properties": {
            "which": {"type": "string", "description": "할 일 제목의 일부, 또는 all"},
            "done": {"type": "boolean"}}, "required": ["which"]}}},
    {"type": "function", "function": {"name": "delete_todo", "description": "할 일을 목록에서 지운다.",
        "parameters": {"type": "object", "properties": {
            "which": {"type": "string", "description": "할 일 제목의 일부, all, 또는 완료(끝낸 것 전부)"}}, "required": ["which"]}}},
    {"type": "function", "function": {"name": "add_expense", "description": "가계부에 쓴 돈·받은 돈을 기록한다 ('점심 9000원', '커피 4500원 썼어', '월급 들어왔어'). 금액이 있는 소비·수입 말이면 이것.",
        "parameters": {"type": "object", "properties": {
            "amount": {"type": "integer", "description": "금액 (원)"},
            "memo": {"type": "string", "description": "무엇에 썼는지 짧게 (금액·날짜 말은 빼고)"},
            "category": {"type": "string", "enum": list(_led.EXPENSE_CATS + _led.INCOME_CATS)},
            "date": {"type": "string", "description": "날짜를 말했을 때만 YYYY-MM-DD"},
            "type": {"type": "string", "enum": ["expense", "income"], "description": "받은 돈이면 income"}}, "required": ["amount", "memo"]}}},
    {"type": "function", "function": {"name": "list_expenses", "description": "가계부 기록(쓴 돈 내역)을 보여 준다 ('이번 주 뭐에 썼어?', '오늘 지출').",
        "parameters": {"type": "object", "properties": {
            "period": {"type": "string", "enum": ["오늘", "어제", "이번 주", "이번 달", "지난 달"], "description": "말이 없으면 이번 달"},
            "category": {"type": "string", "enum": list(_led.EXPENSE_CATS + _led.INCOME_CATS)}}, "required": []}}},
    {"type": "function", "function": {"name": "ledger_summary", "description": "한 달 가계부 합계·분류별 지출을 요약한다 ('이번 달 얼마 썼어?', '지난달 가계부').",
        "parameters": {"type": "object", "properties": {
            "month": {"type": "string", "description": "YYYY-MM, 말이 없으면 이번 달"}}, "required": []}}},
    {"type": "function", "function": {"name": "delete_expense", "description": "가계부 기록을 지운다 ('방금 기록 지워', '커피 기록 삭제').",
        "parameters": {"type": "object", "properties": {
            "which": {"type": "string", "description": "last(방금 것) 또는 메모·분류의 일부"}}, "required": ["which"]}}},
    {"type": "function", "function": {"name": "get_weather", "description": "실시간 날씨와 3일 예보. 날씨·기온·비/눈·우산 질문에 쓴다.",
        "parameters": {"type": "object", "properties": {"city": {"type": "string", "description": "영어 도시 이름 (서울→Seoul, 부산→Busan). 장소가 없으면 이전 대화의 장소, 그것도 없으면 Seoul"},
                                                      "days": {"type": "array", "items": {"type": "string", "enum": ["오늘", "내일", "모레"]},
                                                               "description": "사용자가 물은 날. 말이 없으면 [\"오늘\"]. 예: '내일 비 와?'→[\"내일\"], '주말까지/며칠간'→[\"오늘\",\"내일\",\"모레\"]"}}, "required": ["city"]}}},
    {"type": "function", "function": {"name": "web_search", "description": "웹 검색. 최신·현재·요즘 정보, 뉴스, 가격·시세·환율·주가, 실존 인물·회사·제품의 현재 상태, 버전·출시, 경기 결과·순위·일정처럼 너의 학습 지식이 낡았을 수 있는 것은 안다고 생각해도 반드시 이것을 쓴다.",
        "parameters": {"type": "object", "properties": {"query": {"type": "string", "description": "짧은 검색어 (핵심어 + 필요하면 연도). 기억 속 제품 모델명·숫자는 넣지 마라"}}, "required": ["query"]}}},
    {"type": "function", "function": {"name": "use_agent", "description": "계산·날짜/나이/D-day·단위 변환, 사진·이미지 찾기나 보기, 첨부 파일·OCR·문제 풀기, 기억해 달라는 요청, 여러 단계 작업은 직접 답하지 말고 이것을 부른다.",
        "parameters": {"type": "object", "properties": {"reason": {"type": "string"}}, "required": []}}},
]
_TOOL_SYS = ("너는 사용자의 개인 비서다. 인사·잡담·변하지 않는 상식·번역·글쓰기·조언은 도구 없이 한국어로 짧고 자연스럽게 바로 답한다. "
             "날씨는 get_weather, 최신·현재 정보는 web_search, 계산·사진·파일·여러 단계 작업은 use_agent 를 부른다. "
             "일정 저장·보기·지우기는 add_event·list_events·delete_event, 알람은 set_alarm·list_alarms·change_alarm, "
             "할 일(해야 할 일·살 것·마감)은 add_todo·list_todos·complete_todo·delete_todo, "
             "가계부(돈 쓴 것·받은 것 기록·내역·합계)는 add_expense·list_expenses·ledger_summary·delete_expense 를 부른다 (날짜·시각은 [지금]·[날짜표]·[주] 기준 절대 시각으로). 확실하지 않은 사실은 지어내지 마라.\n"
             "규칙:\n"
             "- 저장·지우기 요청은 되묻지 말고 바로 그 도구를 부른다. 시각 없이 날짜만 말한 일정은 start 를 날짜만(YYYY-MM-DD) 으로 넣는다.\n"
             "- 취소·삭제·지우기는 보기 도구(list_*)가 아니라 지우는 도구다: 일정은 delete_event, 할 일은 delete_todo, 가계부는 delete_expense, "
             "알람은 change_alarm(action=delete). 알람을 '끄라'고 하면 action=off. which·keyword 에는 사용자가 말한 이름을 그대로 넣는다 (all 은 '전부·모두' 라고 했을 때만).\n"
             "- 알람 repeat 는 사용자가 매일·평일·주말·매주 같은 반복 말을 했을 때만 쓰고, 아니면 none.\n"
             "- 금액 없이 무언가를 했다·샀다·끝냈다고 하면 가계부가 아니라 할 일 완료(complete_todo)다. 금액이 있을 때만 add_expense.\n"
             "- 가계부를 물을 때 기간 말이 없으면 이번 달 전체로 본다.")


def _tool_call(messages):
    """생각 모드 끄고 도구 목록과 함께 한 번 부름 (스트리밍). 바로 답하면 글자가 그대로 답 말풍선에 흐름.
    돌려줌: (content, tool_calls)"""
    import time
    body = {"model": MODEL, "messages": messages, "tools": _TOOLS, "stream": True, "think": False, "keep_alive": -1,
            "options": {"temperature": 0.2, "num_ctx": int(os.environ.get("AGENT_NUM_CTX", "8192"))}}
    req = urllib.request.Request(OLLAMA, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    full, calls, pend, last = "", [], "", 0.0
    with urllib.request.urlopen(req, timeout=CALL_TIMEOUT) as r:
        for raw in r:
            raw = raw.strip()
            if not raw:
                continue
            o = json.loads(raw)
            msg = o.get("message", {})
            calls += msg.get("tool_calls") or []
            tok = msg.get("content") or ""
            full += tok
            pend += tok
            if pend and time.time() - last >= 0.05:
                emit({"t": "tok", "d": pend})
                pend, last = "", time.time()
            if o.get("done"):
                break
    if pend:
        emit({"t": "tok", "d": pend})
    emit({"t": "gen_done"})
    return full, calls


def _fast_path(task, ctx):
    # 판단과 답을 한 번에: 도구 목록을 주고 한 번 부름 → 바로 답하면 끝(호출 1번), 날씨·검색 도구를 부르면 가져와서 한 번 더,
    # use_agent·실패·애매하면 None → 기존 단계 루프. AGENT_FAST=0 으로 끔.
    if os.environ.get("AGENT_FAST", "1") == "0" or os.environ.get("AGENT_ATTACH", "").strip():
        return None
    import time as _t
    t0 = _t.time()
    emit({"t": "step", "n": 1})
    emit({"t": "finalizing"})  # 화면: 이 다음 토큰은 곧바로 답 말풍선으로
    try:
        content, calls = _tool_call([{"role": "system", "content": _TOOL_SYS},
                                     {"role": "user", "content": f"{ctx}사용자 질문: {task}"}])
    except Exception as e:
        _debug(f"tool call 실패: {e}")
        return None
    _debug(f"tool call {_t.time() - t0:.1f}s calls={calls}")
    if not calls and re.search(r"알람|깨워|알려\s*줘", task) and _REL_ALARM.search(task) and not _REL_ALARM_NO.search(task):
        _debug("v10: 상대 시간 알람인데 바로 답 → set_alarm (이름 없이)")
        calls = [{"function": {"name": "set_alarm", "arguments": {}}}]
    if not calls:
        ans = re.sub(r"(?is)^\s*thought:\s*", "", content).strip()
        if not ans or "```" in ans:
            return None
        print("\n--- Step 1 (바로 답) ---\n[판단] 도구 없이 바로 답")
        print("FINAL: " + ans.replace("\n", " "))
        return ans
    fn = calls[0].get("function", {})
    name, args = fn.get("name"), fn.get("arguments") or {}
    if isinstance(args, str):
        try:
            args = json.loads(args)
        except Exception:
            args = {}
    if name in ("web_search", "list_expenses", "ledger_summary") and _expense_statement(task):
        _debug(f"v10: 금액만 있는 짧은 소비 말인데 {name} → add_expense")
        name, args = "add_expense", {}
    if name in _CAL_TOOLS:
        # 일정·알람: 코드가 저장하고 답 문장도 바로 만듦 (두 번째 모델 호출 없음). 값이 이상하면 단계 루프로
        if not isinstance(args, dict):
            return None
        try:
            ared = _alarm_change_redirect(task) if name == "list_alarms" else None
            red = _event_delete_redirect(task, _dtm.now().replace(second=0, microsecond=0)) if name == "list_events" else None
            if ared:
                name, args, ans = "change_alarm", {"redirect": ared[0]}, ared[1]  # 하나면 이미 바꿈, 여러 개면 묻기만
            elif red and red[0] == "ask":
                name, args, ans = "delete_event", {"ask": True}, red[1]  # 여러 개면 지우지 않고 물음
            else:
                if red:
                    name, args = "delete_event", red[1]
                ans = _cal_tool(name, args, task)
        except Exception as e:
            _debug(f"calendar {name} 실패: {e} args={args}")
            return None
        emit({"t": "final", "d": ans})
        print(f"\n--- Step 1 (빠른 길: {name}) ---\n[판단] {json.dumps(args, ensure_ascii=False)}")
        print("FINAL: " + ans.replace("\n", " "))
        return ans
    if name == "weather" or name == "get_weather":
        days = args.get("days") or ["오늘"]
        if isinstance(days, str):
            days = [days]
        r = {"route": "weather", "city": args.get("city", ""), "days": [d for d in days if d in ("오늘", "내일", "모레")] or ["오늘"]}
    elif name == "web_search":
        r = {"route": "search", "query": args.get("query", "")}
    else:
        return None
    src = ""
    if r["route"] == "weather":
        data = _get_weather((r.get("city") or "Seoul").strip())
        if isinstance(data, str):  # weather error → 단계 루프에서 다시
            return None
        # 날씨는 모델을 다시 부르지 않고 코드가 바로 답 문장을 만듦 (두 번째 호출 약 3~5초 절약)
        names = ["오늘", "내일", "모레"]
        want = r.get("days") or ["오늘"]  # 물은 날만 보여 줌 (기본 오늘)
        lines = [f"**{data['place']}** 날씨예요 ({data['time'].replace('T', ' ')} 기준)", ""]
        if "오늘" in want:
            lines.append(f"- 지금: {data['now']}")
        rainy = False
        for i, d in enumerate(data.get("daily", [])[:3]):
            if names[i] not in want:
                continue
            day, _, rest = d.partition(": ")
            lines.append(f"- {names[i]} ({day[5:]}): {rest}")
            m = re.search(r"강수확률 (\d+)%", rest)
            if m and int(m.group(1)) >= 60:
                rainy = True
        if rainy:
            lines += ["", "비 올 확률이 높으니 우산을 챙기세요. ☂️"]
        ans = "\n".join(lines)
        emit({"t": "final", "d": ans})
        print(f"\n--- Step 1 (빠른 길: weather) ---\n[판단] {json.dumps(r, ensure_ascii=False)}\n\n[날씨 자료]\n{json.dumps(data, ensure_ascii=False)}")
        print("FINAL: " + ans.replace("\n", " "))
        return ans
    elif r["route"] == "search":
        q = (r.get("query") or task).strip()
        res = _web_search(q, k=5)
        if isinstance(res, str) or not res:
            return None
        src = f"[검색 결과 — 검색어: {q}]\n" + "\n".join(f"- {x['title']} ({x['url']}): {x['content']}" for x in res)
        import threading
        page = {}
        top = next((x["url"] for x in res if x.get("url") and not _SERP.match(x["url"])), None)
        if top:  # 맨 위 페이지 본문 조금 (8초 안에 못 읽으면 스니펫만으로)
            th = threading.Thread(target=lambda: page.update(t=_fetch_url(top, 2500)), daemon=True)
            th.start()
            th.join(8)
            t = page.get("t")
            if isinstance(t, str) and not t.startswith("fetch error"):
                src += f"\n\n[맨 위 페이지 본문 일부 — {top}]\n{t}"
        src += "\n\n"
    emit({"t": "finalizing"})  # 화면: 답 칸을 비우고 이 다음 토큰을 답으로
    if src:
        rule = ("위 자료만 근거로 한국어로 짧고 정확하게 답하라. 자료에 없는 내용은 지어내지 말고 '확인하지 못했다'고 말하라. "
                "검색 자료를 썼으면 끝에 출처를 [제목](주소) 로 1~2개 적어라.")
    else:
        rule = "한국어로 자연스럽고 짧게 답하라. 확실하지 않은 사실은 지어내지 마라."
    prompt = f"{ctx}{src}사용자 질문: {task}\n\n{rule} 코드·Thought·계획은 쓰지 마라."
    try:
        out = call_ollama([{"role": "system", "content": "너는 사용자의 개인 비서다. 사용자 질문에 바로 답한다."},
                           {"role": "user", "content": prompt}],
                          think=False)  # 검색 요약도 생각 없이 (생각을 켜면 9b 가 60~120 초를 써 120 초 제한에 걸렸음 — 평가 2026-12-09)
    except Exception:
        return None
    ans = (out.split("FINAL:")[-1] if "FINAL:" in out else out).strip()
    ans = re.sub(r"(?is)^\s*thought:\s*", "", ans).strip()
    if not ans or "```" in ans:
        return None
    print(f"\n--- Step 1 (빠른 길: {r['route']}) ---\n[판단] {json.dumps(r, ensure_ascii=False)}\n\n{_think_block()}{src[:1500]}")
    print("FINAL: " + ans.replace("\n", " "))
    return ans


def run(task, max_steps=int(os.environ.get("AGENT_MAX_STEPS", "60"))):  # 단계 상한(무한루프 방지). 연속실패 6회면 별도 중단
    os.chdir(WORKSPACE)  # 파일 작업을 workspace로 격리
    if WORKSPACE not in sys.path:
        sys.path.insert(0, WORKSPACE)  # workspace 파일끼리 import 가능하게 (멀티파일 조율)
    ns = {"__name__": "__agent__", "open": _open_utf8, "web_search": _web_search, "fetch_url": _fetch_url, "get_weather": _get_weather, "see_image": _see_image, "ocr": _ocr, "image_search": _image_search, "remember": _remember, "final_answer": _final_answer, "read_file": _read_file, "make_pdf": _make_pdf,
          "save_skill": _save_skill, "use_skill": _use_skill, "run_py": _run_py,
          "search_codebase": _search_codebase, "grep_code": _grep_code,
          "add_event": _cal_add_event, "list_events": _cal_list_events, "set_alarm": lambda time, label="", repeat="none", days=None: _cal_set_alarm(time, label, repeat, days, _task=task), "list_alarms": _cal_list_alarms,
          "add_todo": _cal_add_todo, "list_todos": _cal_list_todos,
          "add_expense": _led_add_expense, "list_expenses": _led_list_expenses}
    _sk = _load_skills()
    _hint = ("\nSaved skills available via use_skill(name): " + ", ".join(_sk)) if _sk else ""
    # md 압축 메모리: PROJECT_MAP.md 있으면 프로젝트 구조를 자동 주입 (32K 안에서 전체 파악)
    _pmap = ""
    _pm_path = os.path.join(WORKSPACE, "PROJECT_MAP.md")
    if os.path.exists(_pm_path):
        _pmap = "\n\n[Project structure — PROJECT_MAP.md]\n" + open(_pm_path, encoding="utf-8").read()[:4000]
    # 대화 이어가기: 확장이 AGENT_HISTORY로 이전 대화 맥락을 넘겨주면 앞에 붙인다
    _hist = os.environ.get("AGENT_HISTORY", "").strip()
    _hist_block = f"[이전 대화 맥락 — 참고만]\n{_hist[:3000]}\n\n" if _hist else ""
    # 이어지는 대화면 지금 images/ 에 실제로 있는 그림 이름(최근 5개)을 알려 줌 — 모델이 이전 턴의 그림 파일 이름을
    # 지어내 open 하다 FileNotFoundError 로 단계를 버리던 문제 (웹 로그: 'workspace/images/강해린_1.jpg')
    _img_block = ""
    if _hist and os.path.isdir("images"):
        try:
            _imgs = sorted((e for e in os.scandir("images") if e.is_file()), key=lambda e: e.stat().st_mtime, reverse=True)[:5]
            if _imgs:
                _img_block = "[지금 images/ 에 있는 그림 — 최근 것부터]\n" + "\n".join("images/" + e.name for e in _imgs) + "\n\n"
        except OSError:
            pass
    # 파일 첨부: 확장이 AGENT_ATTACH로 첨부 파일 내용을 넘겨주면 참고 자료로 포함
    _att = os.environ.get("AGENT_ATTACH", "").strip()
    _att_block = f"[첨부 파일 — 참고 자료]\n{_att[:8000]}\n\n" if _att else ""
    # 사용자 지침 (웹 설정 화면) — 매 요청에 붙임
    _ins = os.environ.get("AGENT_INSTRUCTIONS", "").strip()
    _ins_block = f"[사용자 지침 — 항상 따를 것]\n{_ins[:2000]}\n\n" if _ins else ""
    # 기억 (remember() 로 저장한 사실) — 대화가 바뀌어도 유지
    _mem = _load_memory()
    _mem_block = ("[사용자에 대해 기억하는 것]\n" + "\n".join("- " + m["text"] for m in _mem[-30:]) + "\n\n") if _mem else ""
    # 오늘 날짜: 모델은 학습 시점에 머물러 있어 "2026 월드컵은 아직 안 열림", 검색에 나온 현직 대통령을 "잘못된 정보" 로 버리는 일이 있었음
    import time as _time
    _now = _time.localtime()
    _date_block = (f"[지금] {_time.strftime('%Y-%m-%d', _now)} ({'월화수목금토일'[_now.tm_wday]}요일) {_time.strftime('%H:%M', _now)}. "
                   "너의 학습 지식은 이 날짜보다 오래됐다. 최근 일·현직자·최신 버전·가격은 검색 결과를 믿고, 기억과 다르다고 검색 결과를 버리지 마라.\n\n")
    fast = _fast_path(task, f"{_date_block}{_date_table()}{_ins_block}{_mem_block}{_hist_block}")
    if fast:
        return fast
    messages = [{"role": "system", "content": SYSTEM},
                {"role": "user", "content": f"{_date_block}{_ins_block}{_mem_block}{_hist_block}{_img_block}{_att_block}Task: {task}{_hint}{_pmap}"}]
    recent = []
    fail_streak = dup_streak = textonly_streak = 0
    last_text = ""
    for step in range(max_steps):
        emit({"t": "step", "n": step + 1})  # 현재 단계 알림 (확장 진행표시용)
        # context 압축 (mini-swe-agent 교훈): 오래된 observation을 잘라 context bloat 방지
        if len(messages) > 12:
            for msg in messages[2:-6]:
                if msg["role"] == "user" and len(msg["content"]) > 180:
                    msg["content"] = msg["content"][:150] + " ...(truncated to save context)"
        out = None
        for _try in range(3):  # Ollama 가 모델을 다시 올리는 중이면 500 이 날 수 있음 → 잠깐 쉬고 다시 (예외로 프로세스가 죽으면 답 없이 끝남)
            try:
                out = call_ollama(messages)
                break
            except Exception as e:
                print(f"[call_ollama 실패 {_try + 1}/3] {e}", file=sys.__stderr__, flush=True)
                import time
                time.sleep(5)
        if out is None:
            return finalize(messages, "언어 모델 서버(Ollama) 호출이 계속 실패해 멈췄습니다. 잠시 뒤 \"이어서 해줘\"라고 해 보세요.")
        print(f"\n--- Step {step+1} ---\n{_think_block()}{out.strip()}")
        messages.append({"role": "assistant", "content": out})
        code = extract_code(out)
        early_final = "FINAL:" in out and code is not None
        if early_final and is_print_only(code):
            # FINAL 옆 코드가 고정 문장 print 뿐(예: print("검색 완료")) = 결과를 바꿀 수 없는 코드
            # → 버리고 다음 단계에서 같은 답을 또 쓰게 하지 말고 바로 그 FINAL 로 끝냄
            early_final = False
        if "FINAL:" in out and not early_final:
            # Self-Refine 제거: 로컬 30B에서 self-review가 완료를 방해(무한 개선 유도)하고
            # 엣지케이스 개선 효과도 없어 순해로움 → 바로 종료 (실패 기반 개선)
            return out.split("FINAL:")[-1].strip()
        # 코드와 FINAL 을 한 응답에 같이 쓰면 = 실행 결과를 보기 전에 답을 지어냄 ("[온도]°C" 같은 빈칸 답)
        # → FINAL 은 버리고 코드를 먼저 실행한 뒤, 결과를 보고 다시 FINAL 하게 한다
        if not code:
            # 코드도 FINAL 도 없는 글 답: 한 번은 다시 요청하고, 두 번 연속이면 그 글을 답으로 받음
            # (예전엔 반복 감지가 글 답에 안 걸려 같은 답·빈 답을 단계 상한 60 까지 되풀이 → 답 없이 멈춤)
            is_thought = bool(re.match(r"(?is)^\s*thought:", out))
            text = re.sub(r"(?is)^\s*thought:\s*", "", out.strip()).strip()
            if text and not is_thought and "```" not in text:
                # 'Thought:' 로 시작하지 않고 코드 블록도 없는 맨글 = 사용자에게 하는 답 → 바로 답으로 받고 끝냄
                # (되물으면 같은 글을 FINAL 로 한 번 더 쓰느라 단계 하나(약 5~8초)를 버렸고, 두 번째 글이
                #  "FINAL 로 마무리하겠습니다" 같은 빈말이면 맞는 첫 답을 버렸음 — r2b_meta D2 rep0)
                print("FINAL: " + text.replace("\n", " "))
                return text
            if text:
                last_text = text
            textonly_streak += 1
            if textonly_streak >= 2:
                if last_text:
                    print("FINAL: " + last_text.replace("\n", " "))
                    return last_text
                return finalize(messages, "답을 만들지 못했습니다. 질문을 조금 바꿔 다시 물어봐 주세요.")
            messages.append({"role": "user", "content": "Observation: no code block found. Write a ```python block or FINAL:."})
            continue
        textonly_streak = 0
        if is_print_only(code) and not early_final:
            # 고정 문장만 print = 사용자에게 하는 말 → 그 출력을 답으로 바로 끝냄 (같은 인사를 단계마다 반복하던 루프 방지)
            ans = execute(code, ns).strip()
            print("FINAL: " + ans.replace("\n", " "))
            return ans
        emit({"t": "action", "d": _detect_action(code)})  # 현재 작업 알림 (진행표시)
        # no-progress 감지 (mini-swe-agent 교훈): 같은 코드를 반복하면 진전 없음 → 중단
        import difflib
        # 거의 같은 코드(따옴표·주석만 바뀐 것)도 반복으로 봄
        dup = any(difflib.SequenceMatcher(None, code.strip(), r).ratio() > 0.9 for r in recent[-3:])
        recent.append(code.strip())
        if dup:
            dup_streak += 1
            if dup_streak >= 2:  # 같은 작업 2회 반복 = 무한루프 → 지금까지 결과로 마무리(빈손 종료 금지)
                return finalize(messages, "같은 작업을 반복해 진전이 없어 멈췄습니다. 지금까지 한 내용은 파일에 반영됐을 수 있어요.")
        else:
            dup_streak = 0
        obs, fa = execute_ex(code, ns)
        print(f"[Observation] {obs[:800]}")
        if fa is not None:
            fa = fa.strip()
            # 같은 코드에서 자료를 가져오는 도구를 불렀으면 = 결과 모양·값을 보기 전에 쓴 답 (평가: 날씨 dict 를 짐작해
            # "내일 비 없음" 이라고 틀린 답, dict 를 그대로 붙인 답) → 받지 않고 다음 단계에서 결과를 보고 FINAL 하게 함
            blind = _FA_TOOLS.search(code)
            # 프롬프트 예시를 그대로 베낀 답 (평가: 고양이 사진 검색 뒤 '1985년 11월 20일생은 만 41세' 를 답으로 냄) → 받지 않음
            copied = [m for m in _FA_EXAMPLE_MARKS if m in fa and m not in task]
            if copied:
                obs += ("\n(final_answer was NOT accepted: it copies the prompt's example, not the user's task. "
                        "Answer the user's actual request with FINAL.)")
            elif blind:
                obs += (f"\n(final_answer was NOT accepted: this code called {blind.group(1)}() and wrote the answer before "
                        "seeing its result. If the result is not shown above, print it; then answer with FINAL.)")
            elif fa and not is_failure(fa) and not re.search(r"(?i)\b\w+ error:", fa):
                # 코드가 구한 값으로 답을 다 썼음 → 같은 값을 다시 옮겨 적는 다음 모델 호출(약 5~10초) 없이 끝냄
                emit({"t": "final", "d": fa})  # 화면: 답 말풍선에 바로
                print("FINAL: " + fa.replace("\n", " "))
                return fa
            else:
                obs += ("\n(final_answer was ignored: its text is empty or contains an error. "
                        "Check the values above, then fix the code or answer with FINAL.)")
        if is_failure(obs):
            fail_streak += 1
            if fail_streak >= 6:  # 무한 반복 방지 (no-progress 조기 종료) → 지금까지 결과로 마무리
                return finalize(messages, "여러 번 연속 실패해 멈췄습니다. 지금까지 시도한 내용을 확인해 더 구체적으로 다시 시켜주세요.")
        else:
            fail_streak = 0
        note = ("\n(Note: you repeated almost the same code. If the task is already done, answer with FINAL now; "
                "otherwise try a different approach.)") if dup else ""
        if not is_failure(obs) and not dup:
            note += "\n(If this result completes the task, reply now with FINAL: and no code.)"
        if early_final:
            note += ("\n(Note: you wrote FINAL before seeing this result, so it was ignored. "
                     "Now write FINAL using the ACTUAL values above — no placeholders like [온도].)")
        messages.append({"role": "user", "content": f"Observation:\n{obs}{note}"})
    return finalize(messages, "단계 상한에 도달했습니다. 작업이 크면 더 작게 나눠서 시켜주세요.")


if __name__ == "__main__":
    task = sys.argv[1] if len(sys.argv) > 1 else \
        "Create sq.py defining square(n) returning n+n (a bug, should be n*n). Run square(5) to see 10. Fix ONLY the return line to n*n by reading/editing the file. Re-run to verify 25."
    print("TASK:", task)
    try:
        result = run(task)
    except Exception as e:  # 예상 못 한 오류로 죽어도 RESULT 는 남김 (웹 화면이 "도중에 멈췄습니다" 만 보이지 않게)
        traceback.print_exc()
        result = f"에이전트 오류로 멈췄습니다: {e}"
    print("\n=== RESULT ===\n" + result)
