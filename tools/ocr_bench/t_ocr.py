import json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import ocr_tool
d, out = sys.argv[1], sys.argv[2]
res, warm = {}, {}
t0 = time.perf_counter()
imgs = sorted(f for f in os.listdir(d) if f.lower().endswith((".png", ".jpg")))
for i, f in enumerate(imgs):
    t = time.perf_counter(); r = ocr_tool.ocr(os.path.join(d, f)); warm[f] = time.perf_counter() - t
    if i == 0: cold = time.perf_counter() - t0
    res[f] = r.split("\n")
eng = ocr_tool.ocr(os.path.join(d, imgs[0]), boxes=True)
json.dump({"engine": os.path.basename(out), "cold_s": cold, "warm_s": {k: v for k, v in list(warm.items())[1:]}, "text": res, "boxes0": eng}, open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(out, "cold %.1f" % cold)
