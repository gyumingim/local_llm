"""
일정·알람 저장소 (에이전트와 웹 백엔드가 같이 씀).
파일: <저장소>/data/calendar.json (CALENDAR_FILE 환경변수로 바꿀 수 있음, git 에 안 올림)
- 시각은 모두 이 PC 의 현지 시각, 문자열 "YYYY-MM-DDTHH:MM" (시간대 표시 없음)
- events: {id, title, start, end, all_day, note, remind_min}
- alarms: {id, time, label, repeat: none|daily|weekdays|weekly, days: [0..6 (월=0)], enabled}
  반복 알람의 time 은 "처음 울릴 날짜 + 시각" (그 날짜 이전에는 안 울림)
- todos: {id, title, done, due ("YYYY-MM-DDTHH:MM" | "YYYY-MM-DD" | None), remind, created, done_at, note}
  due 에 시각이 있고 remind 이고 안 끝났으면 upcoming() 에 kind "todo" 로 나옴 (웹·푸시·폰 알람이 그대로 울림)
쓰기: 잠금 파일(.lock, O_EXCL) 로 프로세스끼리 순서를 맞추고, 임시 파일에 쓴 뒤 os.replace 로 한 번에 바꿈.
"""
import contextlib
import json
import os
import threading
import time
import uuid
from datetime import date, datetime, timedelta

_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
PATH = os.path.abspath(os.environ.get("CALENDAR_FILE") or os.path.join(_ROOT, "data", "calendar.json"))
_TLOCK = threading.Lock()
REPEATS = ("none", "daily", "weekdays", "weekly")
WD = "월화수목금토일"


# ── 파일 ─────────────────────────────────────────
@contextlib.contextmanager
def _locked(timeout=5.0):
    lock = PATH + ".lock"
    os.makedirs(os.path.dirname(PATH), exist_ok=True)
    with _TLOCK:
        end = time.time() + timeout
        fd = None
        while fd is None:
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:  # 죽은 프로세스가 남긴 잠금 (10초 넘음) 은 치움
                    if time.time() - os.path.getmtime(lock) > 10:
                        os.remove(lock)
                        continue
                except OSError:
                    pass
                if time.time() > end:
                    raise TimeoutError("calendar 잠금 대기 시간 초과")
                time.sleep(0.05)
        try:
            yield
        finally:
            os.close(fd)
            try:
                os.remove(lock)
            except OSError:
                pass


def _read():
    try:
        with open(PATH, encoding="utf-8") as fh:
            d = json.load(fh)
    except (OSError, ValueError):
        d = {}
    if not isinstance(d, dict):
        d = {}
    d.setdefault("events", [])
    d.setdefault("alarms", [])
    d.setdefault("todos", [])
    return d


def _write(d):
    tmp = f"{PATH}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(d, fh, ensure_ascii=False, indent=1)
    os.replace(tmp, PATH)


def load():
    with _locked():
        return _read()


@contextlib.contextmanager
def _edit():
    with _locked():
        d = _read()
        yield d
        _write(d)


# ── 값 다듬기 ─────────────────────────────────────
def parse_dt(s):
    """'YYYY-MM-DD', 'YYYY-MM-DDTHH:MM[:SS]', 'YYYY-MM-DD HH:MM' → datetime (시간대 표시는 버림)"""
    if isinstance(s, datetime):
        return s.replace(tzinfo=None, microsecond=0)  # 초는 남김 ("3초 뒤" 알람)
    s = str(s or "").strip().replace(" ", "T")
    if not s:
        raise ValueError("시각이 비었음")
    if s.endswith("Z"):
        s = s[:-1]
    if len(s) > 19 and s[19] in "+-":
        s = s[:19]
    if len(s) == 10:
        return datetime.fromisoformat(s + "T00:00")
    return datetime.fromisoformat(s).replace(tzinfo=None, microsecond=0)


def fmt_dt(dt):
    return dt.strftime("%Y-%m-%dT%H:%M:%S" if dt.second else "%Y-%m-%dT%H:%M")


def _days(v):
    out = []
    for x in v or []:
        if isinstance(x, int) and 0 <= x <= 6:
            out.append(x)
        elif isinstance(x, str) and x[:1] in WD:
            out.append(WD.index(x[:1]))
        elif isinstance(x, str) and x.isdigit() and 0 <= int(x) <= 6:
            out.append(int(x))
    return sorted(set(out))


def _clean_event(e):
    start = parse_dt(e.get("start"))
    end = e.get("end")
    end = fmt_dt(parse_dt(end)) if end else None
    rm = e.get("remind_min")
    rm = int(rm) if rm not in (None, "") else None
    if rm is not None and rm < 0:
        rm = None
    return {"id": e.get("id") or uuid.uuid4().hex[:8], "title": str(e.get("title") or "").strip()[:200] or "(제목 없음)",
            "start": fmt_dt(start), "end": end, "all_day": bool(e.get("all_day")),
            "note": str(e.get("note") or "")[:1000], "remind_min": rm}


def _clean_alarm(a):
    rep = a.get("repeat") or "none"
    if rep not in REPEATS:
        raise ValueError(f"repeat 는 {REPEATS} 중 하나")
    days = _days(a.get("days"))
    if rep == "weekly" and not days:
        raise ValueError("weekly 는 days 가 필요함 (0=월 … 6=일)")
    return {"id": a.get("id") or uuid.uuid4().hex[:8], "time": fmt_dt(parse_dt(a.get("time"))),
            "label": str(a.get("label") or "").strip()[:200], "repeat": rep,
            "days": days if rep == "weekly" else [], "enabled": bool(a.get("enabled", True))}


def _clean_due(v):
    """None/'' → None, 날짜만 → 'YYYY-MM-DD', 시각 있음 → 'YYYY-MM-DDTHH:MM'"""
    if v in (None, ""):
        return None
    s = str(v).strip()
    if not s:
        return None
    dt = parse_dt(s)
    return dt.strftime("%Y-%m-%d") if len(s) == 10 else dt.strftime("%Y-%m-%dT%H:%M")


def _clean_todo(t):
    now = datetime.now().strftime("%Y-%m-%dT%H:%M")
    done = bool(t.get("done"))
    rem = t.get("remind")
    return {"id": t.get("id") or uuid.uuid4().hex[:8], "title": str(t.get("title") or "").strip()[:200] or "(제목 없음)",
            "done": done, "due": _clean_due(t.get("due")), "remind": True if rem is None else bool(rem),
            "created": t.get("created") or now, "done_at": (t.get("done_at") or now) if done else None,
            "note": str(t.get("note") or "")[:1000]}


def _sort_key(e):
    return e["start"]


# ── 일정 ─────────────────────────────────────────
def list_events(start=None, end=None):
    """start·end: 날짜(또는 날짜시각) 문자열, 둘 다 포함. 없으면 전체"""
    s = parse_dt(start) if start else None
    e = parse_dt(end) if end else None
    if e is not None and len(str(end).strip()) == 10:
        e = e + timedelta(days=1) - timedelta(minutes=1)  # 끝 날짜 하루 전체
    out = []
    for ev in load()["events"]:
        try:
            t = parse_dt(ev["start"])
        except (ValueError, KeyError):
            continue
        if (s is None or t >= s) and (e is None or t <= e):
            out.append(ev)
    return sorted(out, key=_sort_key)


def add_event(**fields):
    ev = _clean_event({**fields, "id": None})
    with _edit() as d:
        d["events"].append(ev)
    return ev


def update_event(eid, **fields):
    with _edit() as d:
        for i, ev in enumerate(d["events"]):
            if ev.get("id") == eid:
                d["events"][i] = _clean_event({**ev, **fields, "id": eid})
                return d["events"][i]
    return None


def delete_event(eid):
    with _edit() as d:
        n = len(d["events"])
        d["events"] = [e for e in d["events"] if e.get("id") != eid]
        return len(d["events"]) < n


# ── 알람 ─────────────────────────────────────────
def list_alarms():
    return sorted(load()["alarms"], key=lambda a: (a.get("time", "")[11:], a.get("time", "")))


def add_alarm(**fields):
    a = _clean_alarm({**fields, "id": None})
    with _edit() as d:
        d["alarms"].append(a)
    return a


def update_alarm(aid, **fields):
    with _edit() as d:
        for i, a in enumerate(d["alarms"]):
            if a.get("id") == aid:
                d["alarms"][i] = _clean_alarm({**a, **fields, "id": aid})
                return d["alarms"][i]
    return None


def delete_alarm(aid):
    with _edit() as d:
        n = len(d["alarms"])
        d["alarms"] = [a for a in d["alarms"] if a.get("id") != aid]
        return len(d["alarms"]) < n


# ── 할 일 ────────────────────────────────────────
def _todo_key(t):
    # 마감 있는 것 (이른 순) 먼저, 그다음 만든 순
    due = t.get("due") or ""
    return ((due + "T23:59")[:16] if due else "9999", t.get("created") or "")


def list_todos(status="all"):
    """status: all | open | done — 안 끝난 것(마감 순) 다음에 끝난 것(최근에 끝낸 순)"""
    ts = load()["todos"]
    op = sorted([t for t in ts if not t.get("done")], key=_todo_key)
    dn = sorted([t for t in ts if t.get("done")], key=lambda t: t.get("done_at") or "", reverse=True)
    return op if status == "open" else dn if status == "done" else op + dn


def add_todo(**fields):
    t = _clean_todo({**fields, "id": None, "created": None, "done": False, "done_at": None})
    with _edit() as d:
        d["todos"].append(t)
    return t


def update_todo(tid, **fields):
    with _edit() as d:
        for i, t in enumerate(d["todos"]):
            if t.get("id") == tid:
                new = {**t, **fields, "id": tid}
                if "done" in fields and bool(fields["done"]) != bool(t.get("done")):
                    new["done_at"] = None  # 다시 끝내면 지금 시각, 되돌리면 비움
                d["todos"][i] = _clean_todo(new)
                return d["todos"][i]
    return None


def delete_todo(tid):
    with _edit() as d:
        n = len(d["todos"])
        d["todos"] = [t for t in d["todos"] if t.get("id") != tid]
        return len(d["todos"]) < n


def _matches(a, day):
    rep = a.get("repeat") or "none"
    if rep == "daily":
        return True
    if rep == "weekdays":
        return day.weekday() < 5
    if rep == "weekly":
        return day.weekday() in (a.get("days") or [])
    return False


def fire_times(a, after, until):
    """after < t <= until 에 울릴 시각들 (꺼진 알람은 없음)"""
    if not a.get("enabled", True):
        return []
    try:
        t0 = parse_dt(a["time"])
    except (ValueError, KeyError):
        return []
    if (a.get("repeat") or "none") == "none":
        return [t0] if after < t0 <= until else []
    out, day = [], max(after.date(), t0.date())
    while day <= until.date():
        t = datetime.combine(day, t0.time())
        if t >= t0 and after < t <= until and _matches(a, day):
            out.append(t)
        day += timedelta(days=1)
    return out


def next_fire(a, now=None):
    now = now or datetime.now().replace(second=0, microsecond=0)
    ts = fire_times(a, now, now + timedelta(days=8))
    return ts[0] if ts else None


def upcoming(hours=48, past_min=0, now=None):
    """정해진 시간 안에 울릴 것 (반복 펼침) — 알람과 일정 알림(remind_min).
    past_min: 이만큼 지난 것도 포함 (웹 화면이 놓친 알람을 다시 울리는 데 씀)"""
    now = now or datetime.now().replace(microsecond=0)
    after = now - timedelta(minutes=max(0, past_min)) - timedelta(seconds=1)
    until = now + timedelta(hours=max(0, hours))
    d = load()
    out = []
    for a in d["alarms"]:
        for t in fire_times(a, after, until):
            out.append({"kind": "alarm", "id": a["id"], "label": a.get("label") or "알람", "fire_at": fmt_dt(t),
                        "epoch": int(t.timestamp()), "repeat": a.get("repeat", "none")})
    for e in d["events"]:
        if e.get("remind_min") is None:
            continue
        try:
            t = parse_dt(e["start"]) - timedelta(minutes=int(e["remind_min"]))
        except (ValueError, KeyError, TypeError):
            continue
        if after < t <= until:
            out.append({"kind": "event", "id": e["id"], "label": e.get("title") or "일정", "fire_at": fmt_dt(t),
                        "epoch": int(t.timestamp()), "start": e["start"], "remind_min": e["remind_min"]})
    for td in d.get("todos", []):
        due = str(td.get("due") or "")
        if td.get("done") or not td.get("remind", True) or len(due) < 16:
            continue
        try:
            t = parse_dt(due)
        except ValueError:
            continue
        if after < t <= until:
            out.append({"kind": "todo", "id": td["id"], "label": f"할 일: {td.get('title') or ''}", "fire_at": fmt_dt(t),
                        "epoch": int(t.timestamp()), "due": due})
    return sorted(out, key=lambda x: x["epoch"])


# ── 사람에게 보여 줄 글 ────────────────────────────
def k_date(dt):
    return f"{dt.month}월 {dt.day}일({WD[dt.weekday()]})"


def k_event(e):
    t = parse_dt(e["start"])
    s = k_date(t) + ("" if e.get("all_day") else f" {t:%H:%M}")
    return f"{s} {e.get('title', '')}"


def k_due(due, today=None):
    """마감 → '오늘 18:00' · '내일' · '12월 3일(수) 09:00'"""
    if not due:
        return ""
    t = parse_dt(due)
    today = today or date.today()
    day = "오늘" if t.date() == today else "내일" if t.date() == today + timedelta(days=1) else k_date(t)
    return day + (f" {t:%H:%M}" if len(str(due)) > 10 else "")


def k_todo(t):
    s = ("☑ " if t.get("done") else "") + (t.get("title") or "")
    return s + (f" ({k_due(t['due'])}까지)" if t.get("due") and not t.get("done") else "")


def k_repeat(a):
    rep = a.get("repeat") or "none"
    if rep == "daily":
        return "매일"
    if rep == "weekdays":
        return "평일마다"
    if rep == "weekly":
        return "매주 " + "·".join(WD[i] for i in a.get("days") or [])
    return ""


def k_alarm(a):
    t = parse_dt(a["time"])
    rep = k_repeat(a)
    when = f"{rep} {t:%H:%M}" if rep else f"{k_date(t)} {t:%H:%M}"
    return when + (f" {a['label']}" if a.get("label") else "") + ("" if a.get("enabled", True) else " (꺼짐)")
