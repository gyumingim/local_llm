"""
가계부 저장소 (에이전트와 웹 백엔드가 같이 씀).
파일: <저장소>/data/ledger.json (LEDGER_FILE 환경변수로 바꿀 수 있음, git 에 안 올림)
- entries: {id, date "YYYY-MM-DD", type "expense"|"income", amount (int, 원), category, memo, created "YYYY-MM-DDTHH:MM"}
- 금액·날짜·분류는 코드가 사용자 글에서 직접 읽음 (parse_amount · parse_day · guess_category · parse_quick) — 9b 가 숫자에 약해서
쓰기: calendar_store 와 같은 방식 — 잠금 파일(.lock, O_EXCL) + 임시 파일에 쓴 뒤 os.replace.
"""
import contextlib
import json
import os
import re
import threading
import time
import uuid
from datetime import date, datetime, timedelta

_ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
PATH = os.path.abspath(os.environ.get("LEDGER_FILE") or os.path.join(_ROOT, "data", "ledger.json"))
_TLOCK = threading.Lock()

EXPENSE_CATS = ("식비", "카페", "교통", "쇼핑", "생활", "주거·통신", "의료", "문화·여가", "기타")
INCOME_CATS = ("월급", "용돈", "기타수입")
ICONS = {"식비": "🍚", "카페": "☕", "교통": "🚌", "쇼핑": "🛍️", "생활": "🧺", "주거·통신": "🏠", "의료": "💊",
         "문화·여가": "🎬", "기타": "📦", "월급": "💰", "용돈": "💵", "기타수입": "💵"}
# 앞에 있는 분류부터 봄 ("편의점 커피" → 카페)
_KEYWORDS = [
    ("카페", "카페 커피 스타벅스 스벅 아메리카노 라떼 이디야 메가커피 투썸 빽다방 컴포즈 폴바셋 디저트 케이크 음료 버블티 스무디"),
    ("의료", "병원 약국 약값 감기약 치과 진료 한의원 안과 피부과 내과 정형외과 검진 영양제"),
    ("주거·통신", "월세 관리비 전기세 전기요금 가스비 가스요금 수도세 수도요금 통신비 핸드폰 휴대폰 폰요금 인터넷 전세 보험"),
    ("교통", "버스 지하철 택시 기차 ktx srt 주유 기름값 기름 교통 톨게이트 통행료 주차 카카오t 항공 비행기 고속버스 따릉이 킥보드"),
    ("문화·여가", "영화 넷플릭스 유튜브 구독 게임 공연 콘서트 책 서점 여행 숙소 호텔 펜션 노래방 pc방 피시방 헬스 운동 전시 티켓 디즈니 왓챠 멜론 스포티파이"),
    ("식비", "점심 저녁 아침 밥 식당 배달 치킨 피자 김밥 라면 고기 술 맥주 소주 식사 떡볶이 햄버거 버거 국밥 분식 쿠팡이츠 배민 요기요 회식 간식 빵 초밥 짜장 짬뽕 마라탕 샐러드 도시락 야식 삼겹살 족발 회 반찬 장보기"),
    ("쇼핑", "옷 신발 쇼핑 쿠팡 무신사 가방 화장품 올리브영 선물 이어폰 전자 노트북 키보드 마우스 액세서리 지그재그 에이블리"),
    ("생활", "마트 편의점 다이소 생필품 세제 휴지 미용실 이발 세탁 이마트 홈플러스 롯데마트 코스트코 샴푸 치약 수건 청소"),
]
# "받았어" 만으로는 수입 아님 ("택배 받았어 3000원" 은 지출) — 돈 말이 분명할 때만
_INCOME_WORDS = re.compile(r"월급|급여|봉급|용돈|수입|들어왔|입금|환급|보너스|상여|이자|알바비|(?:돈|원)\s*(?:을|를)?\s*받")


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
                    raise TimeoutError("ledger 잠금 대기 시간 초과")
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
    d.setdefault("entries", [])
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


# ── 글에서 금액·날짜·분류 읽기 ─────────────────────
_NUM = r"\d[\d,]*(?:\.\d+)?"
_U = r"(?:억|만|천|백|십)"
_AMT = re.compile(
    # 3만5천원 · 1.5만 · 5천 · 3만 5000원 · 3천만원 · 1억2천만 · 2백만원 (숫자 없는 단위는 앞 단위에 바로 붙을 때만: 천'만')
    # v10: 앞 숫자 없는 '만2천원'·'만3천5백'·'만3500'·'천5백' (전에는 뒤의 '2천원' 만 읽어 12000 → 2000) — 앞이 한글이 아니고 바로 숫자가 올 때만
    rf"(?<![\d.,])((?<![가-힣])(?:만|천)(?=\d){_NUM}(?:\s*{_U}(?:\s*{_NUM})?)*\s*원?"
    rf"|{_NUM}\s*{_U}(?:\s*{_NUM}\s*{_U}|{_U}(?=[\s\d원억만천백십]|$))*\s*(?:\d[\d,]*)?\s*원?"
    rf"|{_NUM}\s*원"                                                     # 12,000원 · 9000원
    rf"|(?<![가-힣])(?:만|천)\s*원)")                                    # 만원 · 천원
_BARE = re.compile(r"(?<![\d.,:/-])(\d{1,3}(?:,\d{3})+|\d{3,9})(?![\d.,:/]|\s*(?:년|월|일|시|분|초|개|명|번|%|층|호|살|km|kg|g\b|ml|인분|회|주))")
_UNIT = {"억": 100_000_000, "만": 10000, "천": 1000, "백": 100, "십": 10}


def _num(s):
    return float(str(s).replace(",", ""))


def _amt_value(chunk):
    c = re.sub(r"\s+", "", chunk)
    if re.fullmatch(r"(만|천)원", c):
        return _UNIT[c[0]]
    if re.fullmatch(rf"{_NUM}원", c):
        return int(round(_num(c[:-1])))
    # 억·만 묶음마다 천·백·십 아래 자리: 1억2천만 = (1)억 + (2천)만, 3천만 = (3천)만, 3만5000 = 3만 + 5000
    total, cur, pend = 0.0, 0.0, None
    for n, u in re.findall(rf"({_NUM})|(억|만|천|백|십)", c.rstrip("원")):
        if n:
            pend = _num(n)
        elif u in ("천", "백", "십"):
            cur += (1 if pend is None else pend) * _UNIT[u]
            pend = None
        else:
            total += ((cur + (pend or 0)) or 1) * _UNIT[u]
            cur, pend = 0.0, None
    return int(round(total + cur + (pend or 0)))


def find_amount(text):
    """글 속 첫 금액 → (원, (시작, 끝)) 또는 (None, None). '원·만·천' 이 붙은 것을 먼저, 없으면 맨 숫자 (100 이상, 날짜·시각 말 제외)"""
    s = str(text or "")
    m = _AMT.search(s)
    if m:
        v = _amt_value(m.group(1))
        if v > 0:
            return v, m.span(1)
    m = _BARE.search(s)
    if m:
        v = int(_num(m.group(1)))
        if v >= 100:
            return v, m.span(1)
    return None, None


def parse_amount(text):
    """'3만5천원' → 35000, '12,000원' → 12000, '만원' → 10000, '5천' → 5000, '1.5만' → 15000, '3천만원' → 30000000, '1억2천만' → 120000000, '만2천원' → 12000, '만3천5백' → 13500, '천5백' → 1500. 없으면 None"""
    return find_amount(text)[0]


_DAY_RE = re.compile(r"그저께|그제|어제|오늘|(\d{1,2})\s*일\s*전|(\d{1,2})\s*월\s*(\d{1,2})\s*일|(?<![\d/])(\d{1,2})/(\d{1,2})(?![\d/])")


def parse_day(text, today=None):
    """'어제'·'그제'·'3일 전'·'12월 3일'·'12/3' → date, 없으면 None. 앞으로 올 날짜면 작년으로 봄"""
    today = today or date.today()
    m = _DAY_RE.search(str(text or ""))
    if not m:
        return None
    w = m.group(0)
    if w == "오늘":
        return today
    if w == "어제":
        return today - timedelta(days=1)
    if w in ("그제", "그저께"):
        return today - timedelta(days=2)
    if m.group(1):
        return today - timedelta(days=int(m.group(1)))
    mo, dd = (m.group(2), m.group(3)) if m.group(2) else (m.group(4), m.group(5))
    try:
        d = date(today.year, int(mo), int(dd))
    except ValueError:
        return None
    return d.replace(year=today.year - 1) if d > today + timedelta(days=1) else d


def guess_type(text):
    return "income" if _INCOME_WORDS.search(str(text or "")) else "expense"


def guess_category(memo, type="expense"):
    s = str(memo or "").lower()
    if type == "income":
        if re.search(r"월급|급여|봉급|상여|보너스", s):
            return "월급"
        if "용돈" in s:
            return "용돈"
        return "기타수입"
    for cat, words in _KEYWORDS:
        if any(w in s for w in words.split()):
            return cat
    return "기타"


_FILLER = re.compile(r"가계부\s*(?:에|에다)?|기록\s*(?:해\s*줘|해줘|해|하기)?|적어\s*(?:줘|둬)?|추가\s*(?:해\s*줘|해줘|해)?|넣어\s*줘?|"
                     r"썼어요?|썼다|썼음|씀|샀어요?|샀다|결제\s*(?:했어요?|함)?|지출\s*(?:했어요?)?|냈어요?|나갔어요?|들어왔어요?|받았어요?|"
                     r"그저께|그제|어제|오늘|\d{1,2}\s*일\s*전|\d{1,2}\s*월\s*\d{1,2}\s*일|요\b")


def clean_memo(text, span=None):
    """금액·날짜·'썼어' 같은 말을 뺀 메모"""
    s = str(text or "")
    if span:
        s = s[:span[0]] + " " + s[span[1]:]
    s = _FILLER.sub(" ", s)
    s = re.sub(r"[.,!?~·]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    s = re.sub(r"\s*(?:에서|으로|로|에|을|를|이|가|은|는|으로만)$", "", s).strip()
    return s[:100]


def parse_quick(text, today=None):
    """한 줄 입력 '점심 9000' · '어제 택시 1.5만' · '월급 300만원 들어왔어' → add_entry 에 넣을 값. 금액이 없으면 ValueError"""
    amount, span = find_amount(text)
    if not amount:
        raise ValueError("금액이 없음")
    typ = guess_type(text)
    memo = clean_memo(text, span)
    day = parse_day(text, today) or (today or date.today())
    return {"amount": amount, "memo": memo, "category": guess_category(memo or text, typ), "date": str(day), "type": typ}


# ── 값 다듬기 ─────────────────────────────────────
def _clean_date(v):
    if v in (None, ""):
        return str(date.today())
    s = str(v).strip()[:10]
    return str(datetime.strptime(s, "%Y-%m-%d").date())


def _clean(e):
    typ = "income" if str(e.get("type") or "").lower() == "income" else "expense"
    amt = e.get("amount")
    if isinstance(amt, str):
        amt = parse_amount(amt) or (int(_num(amt)) if re.fullmatch(r"[\d,]+(\.\d+)?", amt.strip()) else 0)
    amt = int(round(float(amt or 0)))
    if amt <= 0 or amt > 10_000_000_000:
        raise ValueError(f"금액이 이상함: {e.get('amount')!r}")
    memo = str(e.get("memo") or "").strip()[:200]
    cats = INCOME_CATS if typ == "income" else EXPENSE_CATS
    cat = str(e.get("category") or "").strip()
    if cat not in cats:
        cat = guess_category(memo, typ)
    return {"id": e.get("id") or uuid.uuid4().hex[:8], "date": _clean_date(e.get("date")), "type": typ, "amount": amt,
            "category": cat, "memo": memo, "created": e.get("created") or datetime.now().strftime("%Y-%m-%dT%H:%M:%S")}


def _key(e):
    return (e.get("date") or "", e.get("created") or "")


# ── 읽기·쓰기 ─────────────────────────────────────
def list_entries(start=None, end=None, type=None, category=None):
    """start·end: 'YYYY-MM-DD' (둘 다 포함). 최근 것 먼저"""
    out = []
    for e in load()["entries"]:
        d = e.get("date") or ""
        if (start and d < str(start)[:10]) or (end and d > str(end)[:10]):
            continue
        if type and e.get("type") != type:
            continue
        if category and e.get("category") != category:
            continue
        out.append(e)
    return sorted(out, key=_key, reverse=True)


def add_entry(**fields):
    e = _clean({**fields, "id": None, "created": None})
    with _edit() as d:
        d["entries"].append(e)
    return e


def update_entry(eid, **fields):
    with _edit() as d:
        for i, e in enumerate(d["entries"]):
            if e.get("id") == eid:
                new = {**e, **{k: v for k, v in fields.items() if v is not None}, "id": eid}
                if "memo" in fields and "category" not in fields and fields.get("memo") is not None:
                    new["category"] = guess_category(new["memo"], new.get("type"))
                d["entries"][i] = _clean(new)
                return d["entries"][i]
    return None


def delete_entry(eid):
    with _edit() as d:
        n = len(d["entries"])
        d["entries"] = [e for e in d["entries"] if e.get("id") != eid]
        return len(d["entries"]) < n


def month_range(month):
    """'YYYY-MM' → ('YYYY-MM-01', 'YYYY-MM-말일')"""
    y, m = (int(x) for x in str(month)[:7].split("-"))
    first = date(y, m, 1)
    last = (first + timedelta(days=32)).replace(day=1) - timedelta(days=1)
    return str(first), str(last)


def summary(month=None):
    """month 'YYYY-MM' (없으면 이번 달) → {month, expense, income, balance, count, by_category: [{category, amount, count}] (지출, 큰 순), income_by_category}"""
    month = str(month or date.today().strftime("%Y-%m"))[:7]
    a, b = month_range(month)
    es = list_entries(a, b)
    exp, inc = {}, {}
    cnt = {}
    for e in es:
        bag = inc if e["type"] == "income" else exp
        bag[e["category"]] = bag.get(e["category"], 0) + e["amount"]
        cnt[e["category"]] = cnt.get(e["category"], 0) + 1
    te, ti = sum(exp.values()), sum(inc.values())
    return {"month": month, "expense": te, "income": ti, "balance": ti - te, "count": len(es),
            "by_category": [{"category": k, "amount": v, "count": cnt[k]} for k, v in sorted(exp.items(), key=lambda x: -x[1])],
            "income_by_category": [{"category": k, "amount": v, "count": cnt[k]} for k, v in sorted(inc.items(), key=lambda x: -x[1])]}


# ── 한국어 표시 ───────────────────────────────────
def k_won(n):
    return f"{int(n):,}원"


def k_entry(e, with_date=True):
    d = e.get("date") or ""
    head = f"{int(d[5:7])}/{int(d[8:10])} " if with_date and len(d) == 10 else ""
    memo = f" · {e['memo']}" if e.get("memo") and e["memo"] != e.get("category") else ""
    sign = "+" if e.get("type") == "income" else ""
    return f"{head}{ICONS.get(e.get('category'), '📦')} {e.get('category')}{memo} {sign}{k_won(e['amount'])}"
