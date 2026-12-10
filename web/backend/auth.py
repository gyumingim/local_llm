# PIN 로그인 (주인 한 명만 씀) — main.py 가 불러 씀
# 설정은 노트북 환경변수 또는 data/auth.env (git 에 안 올림) 에서만 읽음:
#   LOGIN_PIN_HASH = pbkdf2_sha256$<반복수>$<salt hex>$<hash hex>   (PIN 자체는 어디에도 저장하지 않음)
#   PUBLIC_URL(선택), SESSION_SECRET(선택 — 없으면 data/session_secret.txt)
# 로그인은 항상 켜져 있음: /api/auth/* 를 뺀 모든 /api/* 는 세션 쿠키가 있어야 함 (없으면 401).
# LOGIN_PIN_HASH 가 없거나 형식이 틀리면 PIN 로그인은 거절 (열린 로그인으로 바뀌지 않음).
# 틀린 PIN 은 IP 별·전체 각각 5 번이면 10 분 잠금 (메모리에만 셈 — 서버를 다시 켜면 초기화).
# 예전 구글 OAuth 코드는 지움 (2026-12-10). 안드로이드 앱(WebView)도 같은 PIN 화면을 씀.
import hashlib
import hmac
import os
import secrets
import threading
import time

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse
from itsdangerous import BadSignature, URLSafeTimedSerializer

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DATA = os.path.join(ROOT, "data")
AUTH_ENV = os.path.join(DATA, "auth.env")
SECRET_FILE = os.path.join(DATA, "session_secret.txt")
SESSION_COOKIE = "llm_session"
SESSION_DAYS = 90
OWNER = "owner"
MAX_FAILS = 5          # 이만큼 틀리면 잠금 (IP 별, 전체 각각)
LOCK_SECONDS = 600     # 10 분
AUTH_ON = True         # 하위 호환 (예전엔 GOOGLE_CLIENT_ID 로 켜고 껐음) — 이제 항상 켜짐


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


def _cfg(name, default=""):
    # 파일은 매번 다시 읽음 → auth.env 의 PIN 을 바꿔도 서버 재시작 없이 적용
    return (os.environ.get(name) or _read_env_file(AUTH_ENV).get(name) or default).strip()


PUBLIC_URL = _cfg("PUBLIC_URL", "https://imaginaldisk.tailf5bb68.ts.net").rstrip("/")  # push.py 가 씀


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


_signer = URLSafeTimedSerializer(_secret(), salt="llm-auth")
router = APIRouter()


def hash_pin(pin: str, iterations: int = 300_000) -> str:
    """auth.env 에 넣을 값 만들기 (노트북에서 한 번만 씀)"""
    salt = secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, iterations)
    return f"pbkdf2_sha256${iterations}${salt.hex()}${dk.hex()}"


def _check_pin(pin: str) -> bool:
    stored = _cfg("LOGIN_PIN_HASH")
    try:
        algo, it, salt_hex, hash_hex = stored.split("$")
        it = int(it)
        salt, want = bytes.fromhex(salt_hex), bytes.fromhex(hash_hex)
        if algo != "pbkdf2_sha256" or it < 100_000 or len(salt) < 8 or len(want) < 16:
            return False
    except ValueError:
        return False
    got = hashlib.pbkdf2_hmac("sha256", pin.encode(), salt, it, dklen=len(want))
    return hmac.compare_digest(got, want)


def pin_configured() -> bool:
    return _cfg("LOGIN_PIN_HASH").startswith("pbkdf2_sha256$")


# ---- 틀린 횟수 세기 (메모리) ----
_lock = threading.Lock()
_fails: dict[str, list] = {}  # 키("*" = 전체, 그 밖은 IP) → [틀린 횟수, 잠금 끝 시각]


def _client_ip(request: Request) -> str:
    # tailscale serve 가 앞에서 127.0.0.1 로 넘겨 주므로 X-Forwarded-For 의 첫 값을 씀 (위조돼도 전체 카운트가 막음)
    xff = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return (xff or (request.client.host if request.client else "?"))[:64]


def _locked_for(keys, now) -> int:
    left = 0
    for k in keys:
        st = _fails.get(k)
        if st and st[1] > now:
            left = max(left, int(st[1] - now) + 1)
        elif st and st[1] and st[1] <= now:
            _fails.pop(k, None)  # 잠금이 끝나면 다시 0 부터
    return left


def _record_fail(keys, now):
    for k in keys:
        st = _fails.setdefault(k, [0, 0.0])
        st[0] += 1
        if st[0] >= MAX_FAILS:
            st[1] = now + LOCK_SECONDS
    if len(_fails) > 5000:  # 메모리 보호: 잠기지 않은 IP 기록은 버림
        for k in [k for k, st in _fails.items() if k != "*" and st[1] <= now]:
            _fails.pop(k, None)


# ---- 세션 ----
def current_user(request: Request):
    """세션 쿠키가 맞으면 사용자 dict, 아니면 None"""
    tok = request.cookies.get(SESSION_COOKIE)
    if not tok:
        return None
    try:
        d = _signer.loads(tok, max_age=SESSION_DAYS * 86400)
    except BadSignature:  # SignatureExpired 포함
        return None
    if not isinstance(d, dict) or d.get("k") != "s" or d.get("u") != OWNER:
        return None  # 예전 구글 세션 쿠키도 여기서 거절 → PIN 으로 다시 로그인
    return d


def _set_session(resp):
    tok = _signer.dumps({"k": "s", "u": OWNER, "t": int(time.time())})
    resp.set_cookie(SESSION_COOKIE, tok, max_age=SESSION_DAYS * 86400, httponly=True, secure=True, samesite="lax", path="/")


@router.get("/api/auth/me")
def me(request: Request):
    u = current_user(request)
    return JSONResponse({"auth": True, "method": "pin", "configured": pin_configured(),
                         "user": ({"email": "", "name": "주인"} if u else None)},
                        headers={"Cache-Control": "no-store"})


@router.post("/api/auth/pin")
async def pin_login(request: Request):
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        body = {}
    pin = str((body or {}).get("pin", "") if isinstance(body, dict) else "")
    keys = ("*", "ip:" + _client_ip(request))
    now = time.time()
    with _lock:
        left = _locked_for(keys, now)
    if left:
        return JSONResponse({"ok": False, "error": f"여러 번 틀려서 잠겼습니다. {(left + 59) // 60}분 뒤에 다시 해 주세요."},
                            status_code=429, headers={"Retry-After": str(left), "Cache-Control": "no-store"})
    if not pin_configured():
        print("[auth] LOGIN_PIN_HASH 가 없어 PIN 로그인을 거절함", flush=True)
        return JSONResponse({"ok": False, "error": "PIN 이 아직 설정되지 않았습니다 (노트북 data/auth.env)."}, status_code=503)
    ok = 1 <= len(pin) <= 32 and pin.isdigit() and _check_pin(pin)
    with _lock:
        if ok:
            for k in keys:
                _fails.pop(k, None)
        else:
            _record_fail(keys, now)
            left = _locked_for(keys, now)
    if not ok:
        print(f"[auth] PIN 틀림 ({keys[1]})", flush=True)
        msg = f"PIN 이 틀렸습니다. 여러 번 틀려서 {LOCK_SECONDS // 60}분 동안 잠겼습니다." if left else "PIN 이 틀렸습니다."
        return JSONResponse({"ok": False, "error": msg}, status_code=429 if left else 401, headers={"Cache-Control": "no-store"})
    resp = JSONResponse({"ok": True}, headers={"Cache-Control": "no-store"})
    _set_session(resp)
    return resp


@router.post("/api/auth/logout")
def logout():
    resp = JSONResponse({"ok": True})
    resp.delete_cookie(SESSION_COOKIE, path="/", secure=True, httponly=True, samesite="lax")
    return resp


def needs_login(path: str) -> bool:
    return path.startswith("/api/") and not path.startswith("/api/auth/")


def unauthorized():
    return JSONResponse({"detail": "로그인이 필요합니다"}, status_code=401)
