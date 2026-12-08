"""사진 설명 문제용 그림 3장 (합성: 정답이 확실하게). 실행: python eval/make_assets.py"""
import os
import matplotlib; matplotlib.use("Agg")
import matplotlib.pyplot as plt
from PIL import Image, ImageDraw
d = os.path.join(os.path.dirname(os.path.abspath(__file__)), "assets")
os.makedirs(d, exist_ok=True)
im = Image.new("RGB", (640, 400), "white"); g = ImageDraw.Draw(im)
g.ellipse((60, 90, 280, 310), fill=(220, 30, 30)); g.rectangle((370, 100, 580, 310), fill=(30, 60, 220))
im.save(os.path.join(d, "shapes.png"))
plt.figure(figsize=(6, 4)); plt.plot(range(2015, 2027), [3, 4, 4.5, 6, 6.2, 7, 8.5, 9, 10.5, 11, 12.5, 14], marker="o")
plt.xlabel("year"); plt.ylabel("value"); plt.grid(True); plt.savefig(os.path.join(d, "chart_up.png"), dpi=100); plt.close()
plt.figure(figsize=(6, 4)); plt.bar(["A", "B", "C"], [3, 9, 5], color=["gray", "orange", "steelblue"])
plt.savefig(os.path.join(d, "bars.png"), dpi=100); plt.close()
print(os.listdir(d))
