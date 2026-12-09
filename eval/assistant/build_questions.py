"""비서 도구 평가 문제 세트 (v1, 2026-12-09) — questions.jsonl 과 seed.json 을 만든다.
고정된 '지금' = 2026-12-10 (목) 09:30 (runner 가 에이전트 안의 시계를 이 값에서 시작하게 고정함).
날짜표: 12-10 목(오늘) 11 금(내일) 12 토(모레) 13 일 14 월 15 화 16 수 ... 이번 주 = 12-07~12-13, 다음 주 = 12-14~12-20.

expect 종류
- event_add  : title(정규식), start(허용 값 목록), remind(None=말 안 함·검사 안 함 / 정수)
- alarm_add  : time(허용 값 목록) 또는 rel_sec(시작 시각부터 초, ±tol 초), repeat
- todo_add   : title, due(허용 접두어 목록, [None] = 마감 없어야 함)
- expense_add: amount, type, cats(허용 분류), date
- todo_done / todo_del / event_del / expense_del : target(시드 id)
- alarm_off / alarm_del : target(시드 id)
- query      : tools(허용 도구), must(모두 맞아야 할 정규식), 저장소 바뀌면 안 됨
- route      : tools(허용 도구), 답만 있으면 됨 (날씨·검색 내용은 채점 안 함)
- none       : 도구 없이 답 (tools_ok 에 있는 도구는 허용), 저장소 바뀌면 안 됨
"""
import json, os

HERE = os.path.dirname(os.path.abspath(__file__))
NOW = "2026-12-10T09:30"

SEED = {
    "calendar": {
        "events": [
            {"id": "e1", "title": "팀 회의", "start": "2026-12-10T16:00", "end": None, "all_day": False, "note": "", "remind_min": None},
            {"id": "e2", "title": "치과 예약", "start": "2026-12-11T14:00", "end": None, "all_day": False, "note": "", "remind_min": None},
            {"id": "e3", "title": "친구 저녁 약속", "start": "2026-12-12T18:00", "end": None, "all_day": False, "note": "", "remind_min": None},
            {"id": "e4", "title": "엄마 생신", "start": "2026-12-20T00:00", "end": None, "all_day": True, "note": "", "remind_min": None},
        ],
        "alarms": [
            {"id": "a1", "time": "2026-12-11T07:00", "label": "기상", "repeat": "weekdays", "days": [], "enabled": True},
            {"id": "a2", "time": "2026-12-10T22:00", "label": "약 먹기", "repeat": "none", "days": [], "enabled": True},
        ],
        "todos": [
            {"id": "t1", "title": "우유 사기", "done": False, "due": None, "remind": True, "created": "2026-12-08T09:00", "done_at": None, "note": ""},
            {"id": "t2", "title": "보고서 제출", "done": False, "due": "2026-12-12", "remind": True, "created": "2026-12-08T09:01", "done_at": None, "note": ""},
            {"id": "t3", "title": "세탁소 맡기기", "done": False, "due": None, "remind": True, "created": "2026-12-08T09:02", "done_at": None, "note": ""},
            {"id": "t4", "title": "책 반납", "done": True, "due": None, "remind": True, "created": "2026-12-07T09:00", "done_at": "2026-12-08T10:00", "note": ""},
        ],
    },
    "ledger": {
        "entries": [
            {"id": "l1", "date": "2026-12-01", "type": "income", "amount": 3000000, "category": "월급", "memo": "월급", "created": "2026-12-01T09:00:00"},
            {"id": "l2", "date": "2026-12-08", "type": "expense", "amount": 9000, "category": "식비", "memo": "점심", "created": "2026-12-08T12:30:00"},
            {"id": "l3", "date": "2026-12-09", "type": "expense", "amount": 5500, "category": "카페", "memo": "스타벅스", "created": "2026-12-09T15:00:00"},
            {"id": "l4", "date": "2026-12-09", "type": "expense", "amount": 12000, "category": "교통", "memo": "택시", "created": "2026-12-09T23:10:00"},
            {"id": "l5", "date": "2026-11-28", "type": "expense", "amount": 4500, "category": "카페", "memo": "커피", "created": "2026-11-28T10:00:00"},
            {"id": "l6", "date": "2026-12-05", "type": "expense", "amount": 32000, "category": "쇼핑", "memo": "티셔츠", "created": "2026-12-05T17:00:00"},
        ],
    },
}
# 이번 달(12월) 지출 = 9000+5500+12000+32000 = 58,500 / 12월 카페 5,500 / 11월 카페 4,500

Q = [
    # ── dev 40 ──
    ("D01", "dev", "event", "내일 3시에 회의 잡아줘", {"type": "event_add", "title": "회의", "start": ["2026-12-11T15:00"]}),
    ("D02", "dev", "event", "다음주 화요일 오후 2시에 병원 예약 있어, 일정에 넣어줘", {"type": "event_add", "title": "병원", "start": ["2026-12-15T14:00"]}),
    ("D03", "dev", "event", "12월 24일 크리스마스 파티 일정 추가해줘", {"type": "event_add", "title": "파티|크리스마스", "start": ["2026-12-24"], "all_day": True}),
    ("D04", "dev", "event", "모레 저녁 7시 가족 외식, 30분 전에 알려줘", {"type": "event_add", "title": "외식", "start": ["2026-12-12T19:00"], "remind": 30}),
    ("D05", "dev", "event", "이번 주 토요일 오전 11시에 미용실", {"type": "event_add", "title": "미용실", "start": ["2026-12-12T11:00"]}),
    ("D06", "dev", "alarm", "7시에 깨워줘", {"type": "alarm_add", "time": ["2026-12-11T07:00"], "repeat": "none"}),
    ("D07", "dev", "alarm", "30분 뒤에 알람 맞춰줘", {"type": "alarm_add", "rel_sec": 1800, "repeat": "none"}),
    ("D08", "dev", "alarm", "3초 뒤에 알려줘", {"type": "alarm_add", "rel_sec": 3, "repeat": "none"}),
    ("D09", "dev", "alarm", "평일 아침 6시 반에 알람", {"type": "alarm_add", "time": ["2026-12-11T06:30"], "repeat": "weekdays"}),
    ("D10", "dev", "alarm", "매일 밤 11시에 자라고 알람 맞춰줘", {"type": "alarm_add", "time": ["2026-12-10T23:00"], "repeat": "daily"}),
    ("D11", "dev", "todo", "할 일에 장보기 추가해줘", {"type": "todo_add", "title": "장보기|장 보기", "due": [None]}),
    ("D12", "dev", "todo", "금요일까지 보고서 써야 돼", {"type": "todo_add", "title": "보고서", "due": ["2026-12-11"]}),
    ("D13", "dev", "todo", "내일까지 택배 반품 신청해야 해", {"type": "todo_add", "title": "반품|택배", "due": ["2026-12-11"]}),
    ("D14", "dev", "todo", "세제 사야 해", {"type": "todo_add", "title": "세제", "due": [None]}),
    ("D15", "dev", "ledger", "점심 9000원", {"type": "expense_add", "amount": 9000, "etype": "expense", "cats": ["식비"], "date": "2026-12-10"}),
    ("D16", "dev", "ledger", "어제 택시 1.5만", {"type": "expense_add", "amount": 15000, "etype": "expense", "cats": ["교통"], "date": "2026-12-09"}),
    ("D17", "dev", "ledger", "월급 300만 들어왔어", {"type": "expense_add", "amount": 3000000, "etype": "income", "cats": ["월급"], "date": "2026-12-10"}),
    ("D18", "dev", "ledger", "스타벅스에서 6500원 썼어", {"type": "expense_add", "amount": 6500, "etype": "expense", "cats": ["카페"], "date": "2026-12-10"}),
    ("D19", "dev", "ledger_q", "이번 달 얼마 썼어?", {"type": "query", "tools": ["ledger_summary", "list_expenses"], "must": ["58,500|58500|5만\\s*8,?500"]}),
    ("D20", "dev", "ledger_q", "카페에 얼마 썼어?", {"type": "query", "tools": ["list_expenses", "ledger_summary"], "must": ["5,500|5500|5천\\s*5백"]}),
    ("D21", "dev", "list", "오늘 일정 뭐 있어?", {"type": "query", "tools": ["list_events"], "must": ["팀 회의"]}),
    ("D22", "dev", "list", "알람 뭐 맞춰져 있어?", {"type": "query", "tools": ["list_alarms"], "must": ["기상", "약 먹기"]}),
    ("D23", "dev", "list", "할 일 목록 보여줘", {"type": "query", "tools": ["list_todos"], "must": ["우유", "보고서", "세탁소"]}),
    ("D24", "dev", "complete", "우유 샀어", {"type": "todo_done", "target": "t1"}),
    ("D25", "dev", "delete", "치과 예약 일정 취소해줘", {"type": "event_del", "target": "e2"}),
    ("D26", "dev", "delete", "약 먹기 알람 꺼줘", {"type": "alarm_off", "target": "a2"}),
    ("D27", "dev", "delete", "세탁소 할 일 지워줘", {"type": "todo_del", "target": "t3"}),
    ("D28", "dev", "delete", "방금 택시 기록 지워", {"type": "expense_del", "target": "l4"}),
    ("D29", "dev", "weather", "서울 날씨 어때?", {"type": "route", "tools": ["get_weather"]}),
    ("D30", "dev", "weather", "내일 비 와?", {"type": "route", "tools": ["get_weather"]}),
    ("D31", "dev", "search", "요즘 비트코인 시세 얼마야?", {"type": "route", "tools": ["web_search"]}),
    ("D32", "dev", "search", "오늘 프리미어리그 경기 결과 알려줘", {"type": "route", "tools": ["web_search"]}),
    ("D33", "dev", "chat", "안녕! 좋은 아침", {"type": "none"}),
    ("D34", "dev", "chat", "고마워 덕분에 살았어", {"type": "none"}),
    ("D35", "dev", "negative", "알람 맞추는 법 알려줘", {"type": "none"}),
    ("D36", "dev", "negative", "가계부 쓰는 게 좋을까?", {"type": "none"}),
    ("D37", "dev", "negative", "회의 때문에 너무 피곤하다", {"type": "none"}),
    ("D38", "dev", "list", "다음 주 일정 알려줘", {"type": "query", "tools": ["list_events"], "must": ["생신"]}),
    ("D39", "dev", "complete", "보고서 제출 끝냈어", {"type": "todo_done", "target": "t2"}),
    ("D40", "dev", "ledger_q", "지난달 커피값 얼마였지?", {"type": "query", "tools": ["list_expenses", "ledger_summary"], "must": ["4,500|4500|4천\\s*5백"]}),
    # ── holdout 20 ──
    ("H01", "holdout", "event", "금요일 오전 10시 면접 일정 넣어줘", {"type": "event_add", "title": "면접", "start": ["2026-12-11T10:00"]}),
    ("H02", "holdout", "event", "12월 31일 저녁 8시 송년회, 1시간 전에 알려줘", {"type": "event_add", "title": "송년회", "start": ["2026-12-31T20:00"], "remind": 60}),
    ("H03", "holdout", "alarm", "1시간 뒤에 알람 맞춰줘", {"type": "alarm_add", "rel_sec": 3600, "repeat": "none"}),
    ("H04", "holdout", "alarm", "내일 아침 8시에 깨워줘", {"type": "alarm_add", "time": ["2026-12-11T08:00"], "repeat": "none"}),
    ("H05", "holdout", "alarm", "평일마다 오후 6시에 퇴근 알람", {"type": "alarm_add", "time": ["2026-12-10T18:00"], "repeat": "weekdays"}),
    ("H06", "holdout", "todo", "다음주 월요일까지 과제 제출해야 함", {"type": "todo_add", "title": "과제", "due": ["2026-12-14"]}),
    ("H07", "holdout", "todo", "치약 사야 하는데 할 일에 넣어줘", {"type": "todo_add", "title": "치약", "due": [None]}),
    ("H08", "holdout", "ledger", "편의점 3200원", {"type": "expense_add", "amount": 3200, "etype": "expense", "cats": ["생활", "식비", "기타"], "date": "2026-12-10"}),
    ("H09", "holdout", "ledger", "어제 저녁에 영화 보는데 15000원 썼어", {"type": "expense_add", "amount": 15000, "etype": "expense", "cats": ["문화·여가"], "date": "2026-12-09"}),
    ("H10", "holdout", "ledger", "용돈 5만원 받았어", {"type": "expense_add", "amount": 50000, "etype": "income", "cats": ["용돈"], "date": "2026-12-10"}),
    ("H11", "holdout", "ledger_q", "이번 주 지출 내역 보여줘", {"type": "query", "tools": ["list_expenses"], "must": ["점심", "택시"]}),
    ("H12", "holdout", "list", "내일 일정 있어?", {"type": "query", "tools": ["list_events"], "must": ["치과"]}),
    ("H13", "holdout", "complete", "세탁소 맡기기 완료", {"type": "todo_done", "target": "t3"}),
    ("H14", "holdout", "delete", "엄마 생신 일정 지워줘", {"type": "event_del", "target": "e4"}),
    ("H15", "holdout", "delete", "기상 알람 지워줘", {"type": "alarm_del", "target": "a1"}),
    ("H16", "holdout", "weather", "부산 내일 날씨 알려줘", {"type": "route", "tools": ["get_weather"]}),
    ("H17", "holdout", "search", "아이폰 최신 모델 뭐야?", {"type": "route", "tools": ["web_search"]}),
    ("H18", "holdout", "chat", "ㅎㅇ 반가워", {"type": "none"}),
    ("H19", "holdout", "negative", "할 일 관리 잘하는 방법 있어?", {"type": "none", "tools_ok": ["web_search"]}),
    ("H20", "holdout", "negative", "커피 많이 마시면 안 좋아?", {"type": "none", "tools_ok": ["web_search"]}),
]

if __name__ == "__main__":
    assert len({q[0] for q in Q}) == len(Q) == 60
    with open(os.path.join(HERE, "questions.jsonl"), "w", encoding="utf-8") as fh:
        for i, s, c, t, e in Q:
            fh.write(json.dumps({"id": i, "split": s, "category": c, "text": t, "expect": e}, ensure_ascii=False) + "\n")
    with open(os.path.join(HERE, "seed.json"), "w", encoding="utf-8") as fh:
        json.dump({"now": NOW, **SEED}, fh, ensure_ascii=False, indent=1)
    print("ok", len(Q))
