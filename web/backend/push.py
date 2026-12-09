# 웹 푸시 (데스크톱 브라우저 — 탭을 닫아도 알람·일정 알림이 옴) — main.py 가 불러 씀
# - VAPID 키: data/vapid_private.pem (처음 한 번 자동 생성, git 에 안 올림)
# - 구독: data/push_subs.json, 보낸 알림 키: data/push_sent.json (같은 알림을 두 번 안 보냄)
# - GET /api/push/key, POST /api/push/subscribe, POST /api/push/unsubscribe
# - 백그라운드: 20초마다 calendar_store.upcoming 에서 시각이 된 것을 모든 구독에 보냄 (404·410 이면 구독 지움)
# 알림 tag 는 웹 화면 알람(Calendar.jsx AlarmRinger)과 같은 "kind:id@fire_at" → 화면이 열려 있어도 브라우저가 하나로 합침
import asyncio
import base64
import json
import os
import threading
import time
import urllib.parse

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

import calendar_store

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
DATA = os.path.join(ROOT, "data")
KEY_FILE = os.path.join(DATA, "vapid_private.pem")
SUBS_FILE = os.path.join(DATA, "push_subs.json")
SENT_FILE = os.path.join(DATA, "push_sent.json")
INTERVAL = 20
PAST_MIN = 10  # 백엔드가 잠깐 꺼져 있다 켜지면 10분 안에 놓친 것은 보냄
# 구독 주소는 알려진 푸시 서비스만 (다른 곳으로 요청을 보내게 하지 않도록)
PUSH_HOSTS = ("fcm.googleapis.com", "updates.push.services.mozilla.com", "push.services.mozilla.com",
              "notify.windows.com", "push.apple.com")

router = APIRouter()
_lock = threading.Lock()
_pub = None


def _load(path, default):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _save(path, obj):
    os.makedirs(DATA, exist_ok=True)
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, path)


def public_key():
    """브라우저 applicationServerKey (비압축 P-256 점, base64url). 키가 없으면 만듦"""
    global _pub
    if _pub:
        return _pub
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    with _lock:
        if os.path.isfile(KEY_FILE):
            with open(KEY_FILE, "rb") as fh:
                priv = serialization.load_pem_private_key(fh.read(), password=None)
        else:
            os.makedirs(DATA, exist_ok=True)
            priv = ec.generate_private_key(ec.SECP256R1())
            pem = priv.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
            with open(KEY_FILE, "wb") as fh:
                fh.write(pem)
        raw = priv.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    _pub = base64.urlsafe_b64encode(raw).rstrip(b"=").decode()
    return _pub


class SubIn(BaseModel):
    endpoint: str
    keys: dict[str, str] | None = None


def _ok_endpoint(url):
    try:
        u = urllib.parse.urlparse(url)
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    return u.scheme == "https" and any(host == h or host.endswith("." + h) for h in PUSH_HOSTS)


@router.get("/api/push/key")
def push_key():
    return {"key": public_key()}


@router.post("/api/push/subscribe")
def push_subscribe(s: SubIn):
    keys = s.keys or {}
    if not _ok_endpoint(s.endpoint) or not keys.get("p256dh") or not keys.get("auth") or len(s.endpoint) > 2000:
        raise HTTPException(400, "구독 정보가 잘못됨")
    with _lock:
        subs = [x for x in _load(SUBS_FILE, []) if x.get("endpoint") != s.endpoint]
        subs.append({"endpoint": s.endpoint, "keys": {"p256dh": keys["p256dh"], "auth": keys["auth"]}, "created": int(time.time())})
        _save(SUBS_FILE, subs[-20:])
    return {"ok": True, "count": len(subs[-20:])}


@router.post("/api/push/unsubscribe")
def push_unsubscribe(s: SubIn):
    with _lock:
        subs = _load(SUBS_FILE, [])
        left = [x for x in subs if x.get("endpoint") != s.endpoint]
        _save(SUBS_FILE, left)
    return {"ok": True, "removed": len(subs) - len(left)}


def _payload(x, key):
    if x["kind"] == "event":
        body = f"{x['start'][11:16] + ' ' if len(x.get('start') or '') >= 16 else ''}{x['label']} ({x.get('remind_min')}분 전 알림)"
        title = "일정 알림"
    elif x["kind"] == "todo":
        body = f"{(x.get('fire_at') or '')[11:16]} {x['label'].removeprefix('할 일: ')} (마감)"
        title = "✅ 할 일"
    else:
        body = f"{(x.get('fire_at') or '')[11:16]} {x['label']}"
        title = "⏰ 알람"
    return json.dumps({"title": title, "body": body, "tag": key, "url": "/"}, ensure_ascii=False)


def check_once():
    """시각이 된 알람·일정 알림을 구독한 브라우저마다 한 번씩 보냄. 보낸 개수를 돌려줌"""
    subs = _load(SUBS_FILE, [])
    if not subs:
        return 0
    from pywebpush import WebPushException, webpush
    public_key()  # 키 파일 보장
    items = calendar_store.upcoming(0, PAST_MIN)
    now = time.time()
    sent = {k: v for k, v in _load(SENT_FILE, {}).items() if now - v < 3 * 86400}
    due = [(x, f"{x['kind']}:{x['id']}@{x['fire_at']}") for x in items if x["epoch"] <= now + 1]
    due = [(x, k) for x, k in due if k not in sent]
    n, dead = 0, set()
    for x, key in due:
        data = _payload(x, key)
        for s in subs:
            if s["endpoint"] in dead:
                continue
            try:
                webpush(subscription_info={"endpoint": s["endpoint"], "keys": s["keys"]}, data=data,
                        vapid_private_key=KEY_FILE, vapid_claims={"sub": PUBLIC_SUB},
                        ttl=600, headers={"Urgency": "high"}, timeout=10)
                n += 1
            except WebPushException as e:
                code = getattr(getattr(e, "response", None), "status_code", None)
                if code in (404, 410):
                    dead.add(s["endpoint"])
                print(f"[push] 보내기 실패 ({code})", flush=True)
            except Exception as e:  # noqa: BLE001 — 네트워크 등. 다음 알림은 계속
                print(f"[push] 보내기 실패: {type(e).__name__}", flush=True)
        sent[key] = now  # 실패해도 다시 보내지 않음 (10분 지나면 의미 없음)
    if due:
        _save(SENT_FILE, sent)
    if dead:
        with _lock:
            _save(SUBS_FILE, [x for x in _load(SUBS_FILE, []) if x.get("endpoint") not in dead])
    return n


PUBLIC_SUB = "https://imaginaldisk.tailf5bb68.ts.net"  # VAPID sub (연락처) — main.py 가 PUBLIC_URL 로 바꿔 줌


async def sender_loop():
    while True:
        try:
            await asyncio.to_thread(check_once)
        except Exception as e:  # noqa: BLE001 — 루프는 죽지 않게
            print(f"[push] 확인 실패: {type(e).__name__}: {e}", flush=True)
        await asyncio.sleep(INTERVAL)
