"""
OCR (사진 속 글자 읽기, 한국어+영어) — 비전 LLM 을 거치지 않음.

엔진 (2026-12 노트북 측정, 정답을 아는 그림 7장, 공백 무시 글자 오류율 CER):
  1) PaddleOCR PP-OCRv5 (mobile det + korean_PP-OCRv5_mobile_rec, CPU) — CER 0.4%, 그림당 약 2~3초, 첫 로드 5~7초
  2) Windows 내장 OCR (Windows.Media.Ocr, 한국어 언어팩) — CER 3.3%, 그림당 0.2초. 단 %·①·: 같은 기호를 자주 놓침
  (RapidOCR 한국어 12~15%, EasyOCR 11% 로 탈락)

PaddleOCR 는 numpy 등 버전을 바꿔서 에이전트·웹 서버가 쓰는 파이썬과 섞지 않는다:
따로 만든 가상환경(OCR_PYTHON, 기본 ~/ocr_venv)에서 이 파일을 작업자(worker)로 띄워 표준입출력 JSON 으로 주고받는다.
가상환경이 없으면 지금 파이썬으로 띄우고, 그 안에서 paddleocr → Windows OCR 순서로 쓸 수 있는 것을 쓴다.

설치 (Windows):
  python -m venv %USERPROFILE%\\ocr_venv
  %USERPROFILE%\\ocr_venv\\Scripts\\python -m pip install paddlepaddle==3.3.1 paddleocr==3.8.0
  (가벼운 대안: 에이전트 파이썬에 pip install winrt-runtime winrt-Windows.Media.Ocr winrt-Windows.Graphics.Imaging
   winrt-Windows.Storage winrt-Windows.Storage.Streams winrt-Windows.Foundation winrt-Windows.Foundation.Collections winrt-Windows.Globalization
   + 설정 > 시간 및 언어 > 언어에서 한국어 OCR 기능)
"""
import json, os, subprocess, sys, threading

PIP_HINT = ("OCR 엔진이 없음. 설치: python -m venv %USERPROFILE%\\ocr_venv && "
            "%USERPROFILE%\\ocr_venv\\Scripts\\python -m pip install paddlepaddle==3.3.1 paddleocr==3.8.0 "
            "(자세한 것은 agent/requirements-optional.txt)")


# ───────────────────────── 작업자 (별도 프로세스) ─────────────────────────

def _group_lines(items):
    """items: [(text, score, [x0,y0,x1,y1])] → 같은 줄(세로 가운데가 겹침)끼리 묶어 왼→오, 위→아래 순서로"""
    items = sorted(items, key=lambda t: (t[2][1] + t[2][3]) / 2)
    lines = []
    for it in items:
        cy, h = (it[2][1] + it[2][3]) / 2, it[2][3] - it[2][1]
        if lines:
            last = lines[-1]
            lcy = sum((b[2][1] + b[2][3]) / 2 for b in last) / len(last)
            lh = max(b[2][3] - b[2][1] for b in last)
            if abs(cy - lcy) < 0.5 * min(h, lh):
                last.append(it)
                continue
        lines.append([it])
    return [sorted(l, key=lambda t: t[2][0]) for l in lines]


class _Paddle:
    name = "paddleocr"

    def __init__(self, lang):
        os.environ.setdefault("PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK", "True")  # 시작할 때 모델 서버 접속 확인 생략
        from paddleocr import PaddleOCR
        rec = "korean_PP-OCRv5_mobile_rec" if lang.startswith("ko") else "PP-OCRv5_mobile_rec"  # 후자 = 중·영·일
        # enable_mkldnn=False: paddlepaddle 3.3 Windows CPU 의 oneDNN 버그(ConvertPirAttribute2RuntimeAttribute) 회피
        self.eng = PaddleOCR(text_detection_model_name="PP-OCRv5_mobile_det", text_recognition_model_name=rec,
                             use_doc_orientation_classify=False, use_doc_unwarping=False,
                             use_textline_orientation=False, device="cpu", enable_mkldnn=False)

    def items(self, path):
        r = self.eng.predict(path)[0]
        boxes = r["rec_boxes"].tolist() if hasattr(r["rec_boxes"], "tolist") else list(r["rec_boxes"])
        return [(t, float(s), [float(v) for v in b]) for t, s, b in zip(r["rec_texts"], r["rec_scores"], boxes)
                if t.strip() and s >= 0.5]


class _WinOcr:
    name = "windows-ocr"

    def __init__(self, lang):
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.globalization import Language
        self.eng = OcrEngine.try_create_from_language(Language("en" if lang == "en" else "ko"))
        if self.eng is None:
            raise ImportError("Windows 한국어 OCR 언어팩 없음 (설정 > 시간 및 언어 > 언어 > 한국어 > 옵션)")
        self.max_dim = OcrEngine.max_image_dimension

    def items(self, path):
        import asyncio, tempfile
        from PIL import Image
        from winrt.windows.graphics.imaging import BitmapDecoder
        from winrt.windows.storage import StorageFile, FileAccessMode
        im = Image.open(path).convert("RGB")
        # 작은 그림은 키워서 읽어야 정확함 (측정: 그대로 CER 9.1% → 긴 변 2400px 로 키우면 3.3%)
        k = min(4.0, max(1.0, 2400 / max(im.size)), self.max_dim / max(im.size))
        im = im.resize((int(im.width * k), int(im.height * k)), Image.LANCZOS)
        fd, tmp = tempfile.mkstemp(suffix=".png"); os.close(fd)
        im.save(tmp)

        async def go():
            f = await StorageFile.get_file_from_path_async(tmp)
            s = await f.open_async(FileAccessMode.READ)
            bmp = await (await BitmapDecoder.create_async(s)).get_software_bitmap_async()
            return await self.eng.recognize_async(bmp)
        try:
            r = asyncio.run(go())
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
        out = []
        for line in r.lines:
            ws = [w.bounding_rect for w in line.words]
            x0, y0 = min(w.x for w in ws), min(w.y for w in ws)
            x1, y1 = max(w.x + w.width for w in ws), max(w.y + w.height for w in ws)
            out.append((line.text, 1.0, [x0 / k, y0 / k, x1 / k, y1 / k]))
        return out


def _worker():
    """stdin 한 줄 JSON {path, lang} → stdout 한 줄 JSON {engine, lines:[{text, score, box}]} 또는 {error}"""
    proto = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)  # 엔진 로그(print)가 응답 줄을 더럽히지 않게 stdout 을 stderr 로
    sys.stdout = sys.stderr
    engines = {}
    for raw in sys.stdin:
        try:
            req = json.loads(raw)
            lang = req.get("lang") or "ko+en"
            eng = engines.get(lang)
            if eng is None:
                errs = []
                for cls in (_Paddle, _WinOcr):
                    if req.get("engine") and req["engine"] != cls.name:
                        continue
                    try:
                        eng = cls(lang)
                        break
                    except Exception as e:
                        errs.append(f"{cls.name}: {type(e).__name__}: {e}"[:300])
                if eng is None:
                    raise RuntimeError("; ".join(errs))
                engines[lang] = eng
            items = eng.items(req["path"])
            hs = sorted(b[2][3] - b[2][1] for b in items)
            med_h = hs[len(hs) // 2] if hs else 0
            lines = []
            for grp in _group_lines(items):
                x0 = min(b[2][0] for b in grp); y0 = min(b[2][1] for b in grp)
                x1 = max(b[2][2] for b in grp); y1 = max(b[2][3] for b in grp)
                sc = min(b[1] for b in grp)
                # 깨졌을 수 있는 줄: 자신 없음 / 다른 줄보다 훨씬 키 큼 / 세로로 긴 상자 (분수·수식처럼 위아래로 쌓인 글자)
                suspect = sc < 0.8 or any((b[2][3] - b[2][1]) > 1.6 * med_h or
                                          (len(b[0].strip()) >= 2 and (b[2][3] - b[2][1]) > (b[2][2] - b[2][0])) for b in grp)
                lines.append({"text": " ".join(b[0] for b in grp), "score": round(sc, 3),
                              "box": [round(x0), round(y0), round(x1), round(y1)], "suspect": bool(suspect)})
            resp = {"engine": eng.name, "lines": lines}
        except Exception as e:
            resp = {"error": f"{type(e).__name__}: {e}"[:600]}
        proto.write(json.dumps(resp, ensure_ascii=False) + "\n")
        proto.flush()


# ───────────────────────── 에이전트 쪽 ─────────────────────────

_proc = None
_lock = threading.Lock()


def _ocr_python():
    p = os.environ.get("OCR_PYTHON", "").strip()
    if p:
        return p
    home = os.path.expanduser("~")
    for c in (os.path.join(home, "ocr_venv", "Scripts", "python.exe"), os.path.join(home, "ocr_venv", "bin", "python")):
        if os.path.isfile(c):
            return c
    return sys.executable


def _start():
    global _proc
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    _proc = subprocess.Popen([_ocr_python(), "-u", os.path.abspath(__file__), "--worker"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             text=True, encoding="utf-8", creationflags=flags)


def ocr(path, lang="ko+en", boxes=False, engine=None):
    """이미지 속 글자를 읽어 줄 단위 텍스트로 돌려줌 (위→아래, 왼→오).
    boxes=True 면 [{text, score, box:[x0,y0,x1,y1]}] 목록. 엔진은 프로세스 안에서 한 번만 올림(두 번째부터 빠름).
    실패하면 'ocr error: ...' 문자열."""
    if not os.path.isfile(path):
        return f"ocr error: 파일 없음: {path}"
    with _lock:
        for attempt in range(2):
            if _proc is None or _proc.poll() is not None:
                _start()
            try:
                _proc.stdin.write(json.dumps({"path": os.path.abspath(path), "lang": lang, "engine": engine}, ensure_ascii=False) + "\n")
                _proc.stdin.flush()
                line = _proc.stdout.readline()
            except (OSError, ValueError):
                line = ""
            if line:
                break
            if _proc.poll() is None:  # 응답 없이 끊김 → 정리하고 한 번 다시 띄움
                _proc.kill()
            _proc.wait()
    if not line:
        return "ocr error: OCR 작업자가 응답 없이 끝남. " + PIP_HINT
    r = json.loads(line)
    if "error" in r:
        hint = PIP_HINT if ("ImportError" in r["error"] or "ModuleNotFound" in r["error"]) else ""
        return f"ocr error: {r['error']} {hint}".strip()
    if boxes:
        return r["lines"]
    text = "\n".join(l["text"] for l in r["lines"]) or "(글자를 찾지 못함)"
    bad = [l["text"] for l in r["lines"] if l.get("suspect")]
    if bad:  # 9b 모델이 깨진 수식을 지어내지 않게 도구가 직접 알려 줌
        text += (f"\n(주의: {', '.join(repr(b) for b in bad[:3])} 줄은 잘못 읽었을 수 있음 — 수식·분수·그림이면 "
                 f"see_image({path!r}, '수식과 보기를 그대로 적어줘') 로 다시 확인하라)")
    return text


if __name__ == "__main__":
    if "--worker" in sys.argv:
        _worker()
    else:  # 직접 시험: python ocr_tool.py 그림.png [--boxes]
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
        import time
        for p in [a for a in sys.argv[1:] if not a.startswith("--")]:
            t = time.perf_counter()
            res = ocr(p, boxes="--boxes" in sys.argv)
            print(f"== {p} ({time.perf_counter() - t:.1f}s)")
            print(json.dumps(res, ensure_ascii=False, indent=1) if isinstance(res, list) else res)
