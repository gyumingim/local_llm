# OCR 시험 그림 생성 — 정답(ground truth)을 아는 그림 7장
import json, os, random, sys
from PIL import Image, ImageDraw, ImageFont, ImageFilter
import numpy as np

OUT = sys.argv[1] if len(sys.argv) > 1 else "imgs"
os.makedirs(OUT, exist_ok=True)
F = "C:/Windows/Fonts/"
random.seed(0); np.random.seed(0)


def font(name, size, idx=0):
    return ImageFont.truetype(F + name, size, index=idx)


def draw_lines(lines, fnt, size=(1000, 600), bg="white", fg="black", x=30, y=30, gap=1.5):
    im = Image.new("RGB", size, bg)
    d = ImageDraw.Draw(im)
    h = fnt.size
    for i, t in enumerate(lines):
        d.text((x, y + i * int(h * gap)), t, font=fnt, fill=fg)
    return im


GT = {}

# 1 한국어 스크린샷 (맑은 고딕)
L1 = ["오늘의 일정", "오전 10시 팀 회의 (3층 회의실)", "점심 약속은 강남역 2번 출구", "오후 4시까지 보고서 제출하기", "저녁에 장보기: 우유, 계란, 사과"]
draw_lines(L1, font("malgun.ttf", 30)).save(f"{OUT}/01_ko_screen.png"); GT["01_ko_screen.png"] = L1

# 2 영어 스크린샷 (Arial)
L2 = ["Settings", "Wi-Fi: Connected to HomeNet_5G", "Battery saver turns on at 15%", "Last backup: 2026-12-01 08:42", "Version 3.14.2 (build 7781)"]
draw_lines(L2, font("arial.ttf", 30)).save(f"{OUT}/02_en_screen.png"); GT["02_en_screen.png"] = L2

# 3 한영 혼합 (굴림)
L3 = ["주문번호 ORD-20261207-0042", "상품: USB-C 충전기 65W 2개", "배송지: 서울시 마포구 월드컵로 12", "결제 금액 ₩58,000 (VAT 포함)", "문의: help@shop.co.kr"]
draw_lines(L3, font("gulim.ttc", 30)).save(f"{OUT}/03_mixed.png"); GT["03_mixed.png"] = L3

# 4 휴대폰으로 찍은 문서 흉내 (바탕, 회전·흐림·잡음·조명)
L4 = ["공지사항", "12월 15일부터 주차장 공사가 시작됩니다.", "공사 기간에는 B2층을 이용해 주세요.", "Contact: 관리사무소 02-123-4567"]
im = draw_lines(L4, font("batang.ttc", 34), size=(1000, 400), bg=(245, 240, 225))
im = im.rotate(4, expand=True, fillcolor=(90, 90, 90), resample=Image.BICUBIC)
im = im.filter(ImageFilter.GaussianBlur(1.2))
a = np.asarray(im).astype(np.float32)
grad = np.linspace(0.75, 1.05, a.shape[1])[None, :, None]
a = np.clip(a * grad + np.random.normal(0, 10, a.shape), 0, 255).astype(np.uint8)
Image.fromarray(a).save(f"{OUT}/04_photo_doc.jpg", quality=70); GT["04_photo_doc.jpg"] = L4

# 5 작은 글씨 UI (맑은 고딕 13px)
L5 = ["파일  편집  보기  도움말", "저장되지 않은 변경 사항이 있습니다.", "Cancel   Save   Don't save", "자동 저장 간격: 5분", "Ln 42, Col 7   UTF-8   CRLF"]
draw_lines(L5, font("malgun.ttf", 13), size=(400, 140), x=8, y=6).save(f"{OUT}/05_small_ui.png"); GT["05_small_ui.png"] = L5

# 6 간판 (배경 무늬 + 색 글자 + 큰 글씨)
im = Image.new("RGB", (900, 400))
a = np.zeros((400, 900, 3), np.uint8)
for c in range(3):
    a[..., c] = (np.sin(np.arange(900)[None, :] / (17 + 9 * c)) * 60 + np.cos(np.arange(400)[:, None] / 23) * 40 + 110).astype(np.uint8)
im = Image.fromarray(a)
d = ImageDraw.Draw(im)
d.rectangle([60, 60, 840, 340], fill=(20, 60, 140))
d.text((110, 90), "행복 분식", font=font("malgunbd.ttf", 90), fill=(255, 230, 0))
d.text((115, 230), "김밥 · 떡볶이 · 라면  OPEN 24H", font=font("malgun.ttf", 40), fill="white")
im = im.filter(ImageFilter.GaussianBlur(0.6))
im.save(f"{OUT}/06_sign.jpg", quality=80); GT["06_sign.jpg"] = ["행복 분식", "김밥 · 떡볶이 · 라면  OPEN 24H"]

# 7 어두운 배경 앱 화면 (흰 글씨, 맑은 고딕 18px)
L7 = ["메시지", "엄마: 저녁 먹었니? 7시에 전화해", "Kim: Meeting moved to Friday 3pm", "택배가 문 앞에 도착했습니다", "읽지 않은 메시지 12개"]
draw_lines(L7, font("malgun.ttf", 18), size=(520, 200), bg=(30, 30, 34), fg=(235, 235, 235), x=14, y=10).save(f"{OUT}/07_dark_app.png"); GT["07_dark_app.png"] = L7

json.dump(GT, open(f"{OUT}/gt.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("ok", len(GT))
