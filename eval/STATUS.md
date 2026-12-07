# 평가 진행 상황 (eval/assistant)

마지막 갱신: 2026-12-07 21:40 KST

## 지금 하는 일
- 기준선(baseline) 실행 중: dev 43문항 + held-out 13문항 × 3회, 현재 코드(8a00650 의 agent/)

## 준비된 것
- 문제 세트 v1: `eval/questions_v1.jsonl` (만드는 스크립트 `eval/build_questions.py`, 정답 확인일 2026-12-07)
- 하네스 `eval/harness.py` (노트북에서 실행, 이벤트 시각으로 모델/도구 시간 측정 — 에이전트 코드는 안 고침)
- 채점기 `eval/grade.py` (+ 직접 본 판정은 `eval/manual.jsonl`)
- 물리 시험(4문항 1회): 하네스·채점 동작 확인. C3(메타 질문)은 실제로 틀림 — "어떻게 안 거임?" 에 수도를 다시 답함

## 점수
| 실행 | dev 정답률 | dev 지어냄 | 멈춤 | held-out 정답률 |
|---|---|---|---|---|
| baseline | (실행 중) | | | |
