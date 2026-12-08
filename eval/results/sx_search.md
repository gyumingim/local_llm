# SearXNG 측정 (만든 시각 2026-12-08 10:55 KST)
- 입력: 노트북 eval 복사본(agent/codeact_agent.py·harness.py·questions_v1.jsonl·run.cmd 가 889bfc1 과 SHA256 같음 확인), qwen3.5:9b, `run.cmd --split all --reps 3 --ids S1..S9,I1..I3,H1,H2,H3,H7,U1,U2,U5,MT1,H10 --label sx_searxng --env AGENT_DEBUG=1`
- AGENT_DEBUG=1 은 어느 검색 백엔드가 답했는지 stderr 에 한 줄 찍는 것뿐 (모델 입력에는 안 들어감).
- 원자료 results/sx_search.jsonl (09:58~10:45), 실행 로그 results/sx_search.log, 채점 results/sx_search.grade.{txt,json} (grade.py v1.3 + manual.jsonl 5건), 비교 results/sx_compare.json (eval/sx_compare.py)
- 비교 대상(ddgs 시기): results/r2d_flow.jsonl(dev, 07:10~08:18) + results/r2_final_heldout.jsonl(held-out, 08:19~08:35) 중 같은 21문항
- SearXNG 상태(측정 직전 확인): 응답 정상, 단 brave·duckduckgo·google 엔진은 정지(too many requests / CAPTCHA / access denied) → bing·naver·google cse 등 남은 엔진으로 결과
