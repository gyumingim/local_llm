# 구글 로그인 (OAuth 2.0 + PKCE, 구글만) — main.py 가 불러 씀
# 설정은 노트북 환경변수 또는 data/auth.env (git 에 안 올림) 에서만 읽음:
#   GOOGLE_CLIENT_ID, GOOGLE_CLIENT_SECRET, ALLOWED_EMAILS (쉼표), PUBLIC_URL(선택), SESSION_SECRET(선택)
# GOOGLE_CLIENT_ID 가 없으면 로그인 기능은 꺼짐 (지금처럼 누구나 사용).
# 켜지면 /api/auth/* 를 뺀 모든 /api/* 는 세션 쿠키가 있어야 함 (없으면 401).
# 안드로이드 앱(Capacitor WebView)은 구글이 막으므로: 시스템 브라우저로 /api/auth/login?app=1 →
#   콜백이 com.personal.assistant://auth?code=<1회용 60초 코드> 로 앱을 부름 → 앱 페이지가 /api/auth/exchange?code= 로 쿠키를 받음
import base64
import hashlib
import html
import json
import os
import secrets
import threading
import time
import urllib.parse
import urllib.request

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DATA = os.path.join(ROOT, "data")
AUTH_ENV = os.path.join(DATA, "auth.env")
SECRET_FILE = os.path.join(DATA, "session_secret.txt")
APP_SCHEME = "com.personal.assistant"
GOOGLE_AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_CERTS = "https://www.googleapis.com/oauth2/v3/certs"
GOOGLE_ISS = ("https://accounts.google.com", "accounts.google.com")
SESSION_COOKIE = "llm_session"
TX_COOKIE = "llm_oauth_tx"
SESSION_DAYS = 30


def _read_env_file(path):
    out = {}
    try:
        with open(path, encoding="utf-8-sig") as fh:
            for line in fh:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                out[k.strip()] = v.strip().strip('"').strip("'")
    except FileNotFoundError:
        pass
    return out


_FILE = _read_env_file(AUTH_ENV)


def _cfg(name, default=""):
    return (os.environ.get(name) or _FILE.get(name) or default).strip()


CLIENT_ID = _cfg("GOOGLE_CLIENT_ID")
CLIENT_SECRET = _cfg("GOOGLE_CLIENT_SECRET")
ALLOWED = {e.strip().lower() for e in _cfg("ALLOWED_EMAILS").split(",") if e.strip()}
PUBLIC_URL = _cfg("PUBLIC_URL", "https://imaginaldisk.tailf5bb68.ts.net").rstrip("/")
REDIRECT_URI = PUBLIC_URL + "/api/auth/callback"
AUTH_ON = bool(CLIENT_ID)


def _secret():
    s = _cfg("SESSION_SECRET")
    if s:
        return s
    try:
        with open(SECRET_FILE, encoding="utf-8") as fh:
            s = fh.read().strip()
    except FileNotFoundError:
        s = ""
    if not s:
        os.makedirs(DATA, exist_ok=True)
        s = secrets.token_urlsafe(48)
        with open(SECRET_FILE, "w", encoding="utf-8") as fh:
            fh.write(s)
    return s


_signer = None
if AUTH_ON:
    from itsdangerous import BadSignature, URLSafeTimedSerializer  # noqa: E402
    _signer = URLSafeTimedSerializer(_secret(), salt="llm-auth")

router = APIRouter()
_codes: dict[str, tuple[dict, float]] = {}  # 앱용 1회용 코드 → (사용자, 만료 시각)
_codes_lock = threading.Lock()
_jwks = None


def _dumps(obj, kind):
    return _signer.dumps({"k": kind, **obj})


def _loads(token, kind, max_age):
    try:
        d = _signer.loads(token, max_age=max_age)
    except BadSignature:  # SignatureExpired 도 여기에 포함
        return None
    return d if isinstance(d, dict) and d.get("k") == kind else None


def current_user(request: Request):
    """세션 쿠키의 사용자 (없거나 허용 목록에서 빠졌으면 None)"""
    if not AUTH_ON:
        return None
    tok = request.cookies.get(SESSION_COOKIE)
    if not tok:
        return None
    d = _loads(tok, "s", SESSION_DAYS * 86400)
    if not d or (d.get("email") or "").lower() not in ALLOWED:
        return None
    return d


def _set_session(resp, user):
    tok = _dumps({"email": user["email"], "name": user.get("name", ""), "picture": user.get("picture", "")}, "s")
    resp.set_cookie(SESSION_COOKIE, tok, max_age=SESSION_DAYS * 86400, httponly=True, secure=True, samesite="lax", path="/")


def _b64u(b):
    return base64.urlsafe_b64encode(b).rstrip(b"=").decode()


def _page(title, msg, extra="", status=200):
    body = f"""<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(title)}</title><style>body{{font-family:sans-serif;max-width:420px;margin:15vh auto;padding:0 20px;text-align:center;color:#222}}
a.b{{display:inline-block;margin-top:18px;padding:12px 22px;border-radius:10px;background:#222;color:#fff;text-decoration:none}}</style></head>
<body><h2>{html.escape(title)}</h2><p>{html.escape(msg)}</p>{extra}</body></html>"""
    return HTMLResponse(body, status_code=status, headers={"Cache-Control": "no-store"})


@router.get("/api/auth/me")
def me(request: Request):
    u = current_user(request)
    return {"auth": AUTH_ON, "user": ({"email": u["email"], "name": u.get("name", ""), "picture": u.get("picture", "")} if u else None)}


@router.get("/api/auth/login")
def login(app: int = 0):
    if not AUTH_ON:
        return RedirectResponse("/", status_code=302)
    state, verifier, nonce = secrets.token_urlsafe(24), secrets.token_urlsafe(48), secrets.token_urlsafe(24)
    q = {
        "client_id": CLIENT_ID, "redirect_uri": REDIRECT_URI, "response_type": "code", "scope": "openid email profile",
        "state": state, "nonce": nonce, "prompt": "select_account",
        "code_challenge": _b64u(hashlib.sha256(verifier.encode()).digest()), "code_challenge_method": "S256",
    }
    resp = RedirectResponse(GOOGLE_AUTH + "?" + urllib.parse.urlencode(q), status_code=302)
    tx = _dumps({"state": state, "v": verifier, "n": nonce, "app": 1 if app else 0}, "tx")
    resp.set_cookie(TX_COOKIE, tx, max_age=600, httponly=True, secure=True, samesite="lax", path="/api/auth")
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _verify_id_token(id_token, nonce):
    global _jwks
    import jwt  # PyJWT[crypto]
    if _jwks is None:
        _jwks = jwt.PyJWKClient(GOOGLE_CERTS, cache_keys=True)
    key = _jwks.get_signing_key_from_jwt(id_token).key
    claims = jwt.decode(id_token, key, algorithms=["RS256"], audience=CLIENT_ID, options={"require": ["exp", "iat", "iss", "aud", "sub"]}, leeway=60)
    if claims.get("iss") not in GOOGLE_ISS:
        raise ValueError("iss")
    if claims.get("nonce") != nonce:
        raise ValueError("nonce")
    return claims


@router.get("/api/auth/callback")
def callback(request: Request, code: str = "", state: str = "", error: str = ""):
    if not AUTH_ON:
        return RedirectResponse("/", status_code=302)
    tx = _loads(request.cookies.get(TX_COOKIE, ""), "tx", 600)
    if error:
        return _page("로그인 취소됨", "구글 로그인이 끝나지 않았습니다. 다시 시도해 주세요.", '<a class="b" href="/">처음으로</a>', 400)
    if not tx or not code or not secrets.compare_digest(str(tx.get("state", "")), state):
        return _page("로그인 실패", "로그인 요청이 만료됐거나 맞지 않습니다. 다시 시도해 주세요.", '<a class="b" href="/">처음으로</a>', 400)
    form = urllib.parse.urlencode({
        "code": code, "client_id": CLIENT_ID, "client_secret": CLIENT_SECRET, "redirect_uri": REDIRECT_URI,
        "grant_type": "authorization_code", "code_verifier": tx["v"],
    }).encode()
    try:
        req = urllib.request.Request(GOOGLE_TOKEN, data=form, headers={"Content-Type": "application/x-www-form-urlencoded"})
        with urllib.request.urlopen(req, timeout=15) as r:
            tok = json.loads(r.read())
        claims = _verify_id_token(tok["id_token"], tx["n"])
    except Exception as e:  # noqa: BLE001 — 어떤 실패든 같은 안내 (토큰·키 내용은 찍지 않음)
        print(f"[auth] callback 실패: {type(e).__name__}", flush=True)
        return _page("로그인 실패", "구글에서 확인하지 못했습니다. 잠시 뒤 다시 시도해 주세요.", '<a class="b" href="/">처음으로</a>', 400)
    email = (claims.get("email") or "").lower()
    if not claims.get("email_verified") or email not in ALLOWED:
        return _page("허용되지 않은 계정", "이 구글 계정은 이 비서를 쓸 수 없습니다. 다른 계정으로 로그인해 주세요.",
                     f'<a class="b" href="/api/auth/login?app={1 if tx.get("app") else 0}">다른 계정으로</a>', 403)
    user = {"email": email, "name": claims.get("name", ""), "picture": claims.get("picture", "")}
    if tx.get("app"):
        one = secrets.token_urlsafe(32)
        now = time.time()
        with _codes_lock:
            for k in [k for k, (_, exp) in _codes.items() if exp < now]:
                _codes.pop(k, None)
            _codes[one] = (user, now + 60)
        target = f"{APP_SCHEME}://auth?code={one}"
        intent = f"intent://auth?code={one}#Intent;scheme={APP_SCHEME};package={APP_SCHEME};end"
        extra = (f'<a class="b" id="go" href="{html.escape(intent)}">앱으로 돌아가기</a>'
                 f'<script>setTimeout(function(){{location.href={json.dumps(target)}}},150)</script>')
        resp = _page("로그인 완료", "비서 앱으로 돌아갑니다. 자동으로 넘어가지 않으면 아래 버튼을 누르세요.", extra)
    else:
        resp = RedirectResponse("/", status_code=302)
        _set_session(resp, user)
    resp.delete_cookie(TX_COOKIE, path="/api/auth", secure=True, httponly=True, samesite="lax")
    return resp


@router.get("/api/auth/exchange")
def exchange(code: str = ""):
    """앱(WebView)용: 1회용 코드를 세션 쿠키로 바꿈"""
    if not AUTH_ON:
        return RedirectResponse("/", status_code=302)
    with _codes_lock:
        item = _codes.pop(code, None) if code else None
    if not item or item[1] < time.time():
        return _page("로그인 실패", "로그인 코드가 만료됐습니다. 다시 로그인해 주세요.", '<a class="b" href="/">처음으로</a>', 400)
    resp = RedirectResponse("/", status_code=302)
    _set_session(resp, item[0])
    return resp


@router.post("/api/auth/logout")
def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    return resp


def needs_login(path: str) -> bool:
    return AUTH_ON and path.startswith("/api/") and not path.startswith("/api/auth/")


def unauthorized():
    return JSONResponse({"detail": "로그인이 필요합니다"}, status_code=401)

