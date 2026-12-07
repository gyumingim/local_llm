# OCR 엔진 측정: python bench.py ENGINE IMGDIR OUT.json
# cold = import + 모델 로드 + 첫 그림, warm = 두 번째 바퀴 그림당 평균
import json, os, sys, time
T0 = time.perf_counter()
eng_name, imgdir, out = sys.argv[1], sys.argv[2], sys.argv[3]
imgs = sorted(f for f in os.listdir(imgdir) if f.lower().endswith((".png", ".jpg", ".jpeg")))
info = {}


def make():
    if eng_name.startswith("rapid"):
        from rapidocr import RapidOCR, LangRec, OCRVersion, ModelType
        ver = OCRVersion.PPOCRV4 if eng_name == "rapid4" else OCRVersion.PPOCRV5
        eng = RapidOCR(params={"Rec.lang_type": LangRec.KOREAN, "Rec.ocr_version": ver, "Rec.model_type": ModelType.MOBILE,
                               "Det.ocr_version": ver, "Det.model_type": ModelType.SERVER if "s" in eng_name[5:] else ModelType.MOBILE, "Cls.model_type": ModelType.MOBILE})
        if eng_name.endswith("n"):  # paddle 처럼 det 크기 조정 거의 안 함
            pass
        def f(p):
            r = eng(p)
            return list(r.txts or [])
        return f
    if eng_name.startswith("paddle"):
        from paddleocr import PaddleOCR
        kw = {"text_detection_model_name": "PP-OCRv5_mobile_det", "text_recognition_model_name": "korean_PP-OCRv5_mobile_rec"} if eng_name == "paddlem" else {}
        if eng_name == "paddlemk":
            kw = {"text_detection_model_name": "PP-OCRv5_mobile_det", "text_recognition_model_name": "korean_PP-OCRv5_mobile_rec", "enable_mkldnn": True}
        eng = PaddleOCR(lang="korean", **kw, use_doc_orientation_classify=False, use_doc_unwarping=False,
                        use_textline_orientation=False, device="cpu", **({} if "enable_mkldnn" in kw else {"enable_mkldnn": False}))
        def f(p):
            r = eng.predict(p)
            return list(r[0]["rec_texts"])
        return f
    if eng_name == "easy":
        import easyocr
        eng = easyocr.Reader(["ko", "en"], gpu=False, verbose=False)
        return lambda p: eng.readtext(p, detail=0, paragraph=False)
    if eng_name.startswith("win"):
        import asyncio
        from winrt.windows.media.ocr import OcrEngine
        from winrt.windows.globalization import Language
        from winrt.windows.graphics.imaging import BitmapDecoder
        from winrt.windows.storage import StorageFile, FileAccessMode
        eng = OcrEngine.try_create_from_language(Language("ko"))
        info["win_lang"] = eng.recognizer_language.language_tag if eng else None
        up = eng_name != "win"
        info["max_dim"] = OcrEngine.max_image_dimension

        async def go(p):
            if up:  # 작은 글씨 대비 2배 확대본
                from PIL import Image
                im = Image.open(p).convert("RGB")
                k = {"win2x": 2, "win3x": 3}.get(eng_name) or min(4.0, max(1.0, 2400 / max(im.size)))
                k = min(k, OcrEngine.max_image_dimension / max(im.size))
                im = im.resize((int(im.width * k), int(im.height * k)), Image.LANCZOS)
                p = os.path.join(os.environ["TEMP"], "_win2x.png"); im.save(p)
            fl = await StorageFile.get_file_from_path_async(os.path.abspath(p))
            s = await fl.open_async(FileAccessMode.READ)
            dec = await BitmapDecoder.create_async(s)
            bmp = await dec.get_software_bitmap_async()
            r = await eng.recognize_async(bmp)
            return [l.text for l in r.lines]
        return lambda p: asyncio.run(go(p))
    raise SystemExit("unknown engine")


f = make()
res, times = {}, {}
for i, im in enumerate(imgs):
    t = time.perf_counter()
    res[im] = f(os.path.join(imgdir, im))
    times[im] = time.perf_counter() - t
    if i == 0:
        cold = time.perf_counter() - T0
warm = {}
for im in imgs:
    t = time.perf_counter(); f(os.path.join(imgdir, im)); warm[im] = time.perf_counter() - t
json.dump({"engine": eng_name, "cold_s": cold, "warm_s": warm, "first_pass_s": times, "text": res, "info": info},
          open(out, "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(eng_name, "cold %.1fs" % cold, "warm avg %.2fs" % (sum(warm.values()) / len(warm)))
