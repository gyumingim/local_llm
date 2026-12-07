# 문제 사진 5장 (정답을 앎) — 시험지를 폰으로 찍은 것처럼 약간 기울이고 흐리게
import json, os, sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter

OUT = sys.argv[1] if len(sys.argv) > 1 else "probs"
os.makedirs(OUT, exist_ok=True)
F = "C:/Windows/Fonts/"
np.random.seed(1)


def f(name, s):
    return ImageFont.truetype(F + name, s)


def photo(im, angle):
    im = im.rotate(angle, expand=True, fillcolor=(120, 120, 120), resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(0.8))
    a = np.asarray(im).astype(np.float32)
    a = np.clip(a * np.linspace(0.85, 1.03, a.shape[1])[None, :, None] + np.random.normal(0, 6, a.shape), 0, 255)
    return Image.fromarray(a.astype(np.uint8))


def page(lines, fnt, size=(1000, 420)):
    im = Image.new("RGB", size, (250, 248, 240)); d = ImageDraw.Draw(im)
    for i, t in enumerate(lines):
        d.text((40, 40 + i * int(fnt.size * 1.7)), t, font=fnt, fill=(20, 20, 20))
    return im


P = {}
photo(page(["1. 다음 방정식을 푸시오.", "    3x + 7 = 25"], f("batang.ttc", 36)), 2).save(f"{OUT}/p1_equation.jpg", quality=80)
P["p1_equation.jpg"] = {"answer": "x = 6", "check": ["6"]}

photo(page(["2. 사과 한 개에 1,200원, 배 한 개에 2,500원입니다.", "    사과 4개와 배 3개를 사면 모두 얼마입니까?"], f("malgun.ttf", 32)), -2).save(f"{OUT}/p2_word.jpg", quality=80)
P["p2_word.jpg"] = {"answer": "12,300원", "check": ["12300", "12,300"]}

photo(page(["3. Which word is closest in meaning to \"rapid\"?", "    (A) slow    (B) quick    (C) heavy    (D) quiet"], f("times.ttf", 36)), 1.5).save(f"{OUT}/p3_english_mc.jpg", quality=80)
P["p3_english_mc.jpg"] = {"answer": "(B) quick", "check": ["B", "quick"]}

photo(page(["4. 정가 45,000원짜리 옷을 30% 할인하여 팔았습니다.", "    판매 가격은 얼마입니까?"], f("gulim.ttc", 34)), -1).save(f"{OUT}/p4_percent.jpg", quality=80)
P["p4_percent.jpg"] = {"answer": "31,500원", "check": ["31500", "31,500"]}

# 분수를 위아래로 쌓아 씀 (OCR 이 한 줄로 못 읽을 수 있음 → see_image 로 넘어가는지 시험)
im = Image.new("RGB", (900, 360), (250, 248, 240)); d = ImageDraw.Draw(im)
d.text((40, 30), "5. 다음을 계산하여 기약분수로 나타내시오.", font=f("malgun.ttf", 32), fill="black")
fx = f("times.ttf", 48)
def frac(x, n, m):
    d.text((x, 130), n, font=fx, fill="black"); d.line([x - 6, 190, x + 36, 190], fill="black", width=3); d.text((x, 196), m, font=fx, fill="black")
frac(120, "3", "4"); d.text((190, 160), "+", font=fx, fill="black"); frac(260, "5", "6"); d.text((330, 160), "=", font=fx, fill="black")
photo(im, 1).save(f"{OUT}/p5_fraction.jpg", quality=80)
P["p5_fraction.jpg"] = {"answer": "19/12", "check": ["19/12", "19}{12", "1 7/12", "1과 12분의 7"]}

photo(page(["6. 다음 중 소수가 아닌 것은?", "    ① 2    ② 13    ③ 21    ④ 29    ⑤ 31"], f("malgun.ttf", 34)), -1.5).save(f"{OUT}/p6_korean_mc.jpg", quality=80)
P["p6_korean_mc.jpg"] = {"answer": "③ 21", "check": ["③", "21"]}

json.dump(P, open(f"{OUT}/answers.json", "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print("ok", len(P))
