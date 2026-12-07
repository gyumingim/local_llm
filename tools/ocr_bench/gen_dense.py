import json, random
from PIL import Image, ImageDraw, ImageFont, ImageFilter
random.seed(3)
W = ["회의", "보고서", "예산", "일정", "서버", "배포", "고객", "문의", "계약", "검토", "승인", "Q3", "API", "v2.4.1", "2026-12-15", "₩1,250,000", "12.5%", "담당자", "확인", "완료", "지연", "Kim", "Lee", "ticket#4821", "로그인", "오류", "수정", "테스트"]
lines = [" ".join(random.choice(W) for _ in range(random.randint(5, 8))) for _ in range(28)]
f = ImageFont.truetype("C:/Windows/Fonts/malgun.ttf", 17)
im = Image.new("RGB", (760, 28 * 26 + 30), "white"); d = ImageDraw.Draw(im)
for i, t in enumerate(lines): d.text((15, 12 + i * 26), t, font=f, fill="black")
im.rotate(1.2, expand=True, fillcolor=(110, 110, 110), resample=Image.BICUBIC).filter(ImageFilter.GaussianBlur(0.5)).save("dense/08_dense.jpg", quality=80)
json.dump({"08_dense.jpg": lines}, open("dense/gt.json", "w", encoding="utf-8"), ensure_ascii=False)
