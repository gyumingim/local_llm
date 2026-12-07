# CER 표: python score.py gt.json res_*.json
# CER = 편집거리 / 정답 글자 수 (공백 모두 지우고 NFC 정규화 — 띄어쓰기 차이는 안 셈)
import json, sys, unicodedata


def norm(lines):
    return "".join(unicodedata.normalize("NFC", "".join(lines)).split())


def lev(a, b):
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


gt = json.load(open(sys.argv[1], encoding="utf-8"))
rows = []
for fn in sys.argv[2:]:
    r = json.load(open(fn, encoding="utf-8"))
    cers, E, N = {}, 0, 0
    for im, lines in gt.items():
        g, h = norm(lines), norm(r["text"].get(im, []))
        e = lev(g, h); cers[im] = e / len(g); E += e; N += len(g)
    w = r["warm_s"]
    rows.append((r["engine"], E / N, cers, r["cold_s"], sum(w.values()) / len(w), max(w.values())))
ims = list(gt)
print("engine | total CER | " + " | ".join(i[:2] for i in ims) + " | cold s | warm avg s | warm max s")
for e, c, cs, cold, wa, wm in rows:
    print(f"{e} | {c*100:.1f}% | " + " | ".join(f"{cs[i]*100:.0f}" for i in ims) + f" | {cold:.1f} | {wa:.2f} | {wm:.2f}")
