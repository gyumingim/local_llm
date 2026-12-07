OCR 엔진 비교 (2026-12-07, 노트북 RTX 4060 Laptop / CPU 측정)
재현: python gen.py imgs → 각 엔진 가상환경에서 python bench.py <engine> imgs res_<engine>.json → python score.py imgs/gt.json res_*.json
ocr_tool 자체: python t_ocr.py imgs tool.json (에이전트 파이썬에서), 비전 LLM 비교: vis_cmp2.py, 에이전트 전체: run_agent.py
결과 JSON 은 results/ (tool_paddle2 = 최종 ocr_tool, res_vision = see_image(qwen3.5:9b), agent_runs/ = 에이전트 로그, 토큰 스트림 줄 제거)
CER = 공백 지우고 NFC 정규화 후 편집거리 / 정답 글자 수. 그림은 PIL 로 만든 합성 그림(정답을 앎) — 실제 사진보다 쉬움.
