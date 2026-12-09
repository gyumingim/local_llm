# frames (outF) -> web assets: public/mascot/*.webp|png + app icons
import sys, os, glob
from PIL import Image
O, PUB = sys.argv[1], sys.argv[2]
M = os.path.join(PUB, "mascot"); os.makedirs(M, exist_ok=True)
STATES = {"idle": "idle", "thinking": "think", "happy": "happy", "alarm": "alarm", "sleep": "sleep"}
rep = []
for src, dst in STATES.items():
    fr = [Image.open(f).convert("RGBA") for f in sorted(glob.glob(os.path.join(O, src, "*.png")))]
    for s in (128, 256):
        out = os.path.join(M, f"{dst}_{s}.webp")
        im = [f.resize((s, s), Image.LANCZOS) for f in fr]
        im[0].save(out, save_all=True, append_images=im[1:], duration=42, loop=0, quality=80, method=6, disposal=2)
        rep.append((out, os.path.getsize(out)))
first = Image.open(os.path.join(O, "idle", "000.png")).convert("RGBA")
for s in (128, 256):
    p = os.path.join(M, f"still_{s}.png"); first.resize((s, s), Image.LANCZOS).save(p, optimize=True); rep.append((p, os.path.getsize(p)))
icon = Image.open(os.path.join(O, "icon", "000.png")).convert("RGBA")
for s in (1024, 512, 256):
    p = os.path.join(M, f"icon-{s}.png"); icon.resize((s, s), Image.LANCZOS).save(p, optimize=True); rep.append((p, os.path.getsize(p)))
# tight square crop (body + shadow) for small icons
a = icon.split()[3].point(lambda v: 255 if v > 24 else 0); x0, y0, x1, y1 = a.getbbox()
cx, cy = (x0 + x1) / 2, (y0 + y1) / 2; side = max(x1 - x0, y1 - y0) * 1.06
tight = icon.crop((int(cx - side / 2), int(cy - side / 2), int(cx + side / 2), int(cy + side / 2)))
def save(im, p):
    im.save(p, optimize=True); rep.append((p, os.path.getsize(p)))
for s in (192, 180, 32):
    save(tight.resize((s, s), Image.LANCZOS), os.path.join(M, f"icon-{s}t.png"))
save(tight.resize((192, 192), Image.LANCZOS), os.path.join(PUB, "icon-192.png"))
save(tight.resize((512, 512), Image.LANCZOS), os.path.join(PUB, "icon-512.png"))
def on_bg(size, frac, bg):
    b = Image.new("RGBA", (size, size), bg); s = int(size * frac)
    m = tight.resize((s, s), Image.LANCZOS); b.alpha_composite(m, ((size - s) // 2, (size - s) // 2 + int(size * 0.01)))
    return b.convert("RGB")
save(on_bg(180, 0.84, "#ffffff"), os.path.join(PUB, "apple-touch-icon.png"))
save(on_bg(512, 0.64, "#ffffff"), os.path.join(PUB, "icon-maskable-512.png"))
ico = os.path.join(PUB, "favicon.ico")
tight.resize((256, 256), Image.LANCZOS).save(ico, sizes=[(16, 16), (32, 32), (48, 48)]); rep.append((ico, os.path.getsize(ico)))
for p, n in rep: print(f"{n/1024:7.1f} KB  {os.path.relpath(p, PUB)}")
