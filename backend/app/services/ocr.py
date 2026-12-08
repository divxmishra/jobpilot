"""Self-hosted OCR with Tesseract (approved resolution 9) for scanned PDFs and resume images.

Memory-safety on the 512 MB server:
- OCR runs only when normal text extraction finds nothing.
- One OCR job at a time (process-wide lock); pages are processed sequentially.
- Images are converted to greyscale and downscaled before OCR; pixel count is capped (decompression bombs).
- Tesseract runs as a subprocess with a timeout and OMP_THREAD_LIMIT=1.
- Nothing is sent to an external provider.
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import tempfile
import threading

MAX_OCR_PAGES = 3
MAX_SIDE = 1600                 # px, longest side after downscaling (measured: same accuracy as 2200, ~25% faster)
MAX_PIXELS = 40_000_000         # reject absurd images before decoding them fully
PAGE_TIMEOUT = 240              # seconds per page (measured 65-90 s/page at Render free 0.1 CPU)
PDF_SCALE = 200 / 72            # render scanned PDF pages at ~200 DPI

_lock = threading.Lock()


class OcrError(Exception):
    pass


def available() -> bool:
    return bool(shutil.which("tesseract"))


def _prepare(img):
    from PIL import ImageOps
    img = ImageOps.exif_transpose(img)
    img = img.convert("L")
    w, h = img.size
    scale = min(1.0, MAX_SIDE / max(w, h))
    if scale < 1.0:
        img = img.resize((max(1, int(w * scale)), max(1, int(h * scale))))
    return img


def _tesseract(img) -> str:
    with tempfile.TemporaryDirectory(prefix="jp-ocr-") as d:
        path = os.path.join(d, "page.png")
        img.save(path, "PNG")
        env = dict(os.environ, OMP_THREAD_LIMIT="1")
        try:
            r = subprocess.run(["tesseract", path, "stdout", "-l", "eng", "--psm", "3"], capture_output=True, timeout=PAGE_TIMEOUT,
                               env=env, check=False)
        except subprocess.TimeoutExpired:
            raise OcrError("Reading the scanned page took too long.")
        if r.returncode != 0:
            raise OcrError("The text recogniser could not read this file.")
        return r.stdout.decode("utf-8", errors="replace")


def image_text(data: bytes) -> str:
    if not available():
        raise OcrError("Reading text from images isn't available on this server.")
    from PIL import Image
    Image.MAX_IMAGE_PIXELS = MAX_PIXELS
    try:
        with Image.open(io.BytesIO(data)) as probe:
            w, h = probe.size
            if w * h > MAX_PIXELS:
                raise OcrError("The image is too large. Please upload a smaller image (under 40 megapixels).")
            probe.verify()
        img = Image.open(io.BytesIO(data))
        img.load()
    except OcrError:
        raise
    except Exception as e:
        raise OcrError("The image could not be opened. It may be damaged or in an unsupported format.") from e
    with _lock:
        return _tesseract(_prepare(img))


def pdf_text(data: bytes, max_pages: int = MAX_OCR_PAGES) -> str:
    if not available():
        raise OcrError("Reading scanned PDFs isn't available on this server.")
    import pypdfium2 as pdfium
    out = []
    with _lock:
        doc = pdfium.PdfDocument(data)
        try:
            for i in range(min(len(doc), max_pages)):
                page = doc[i]
                bmp = page.render(scale=PDF_SCALE, grayscale=True)
                img = bmp.to_pil()
                out.append(_tesseract(_prepare(img)))
                del img, bmp
                page.close()
        finally:
            doc.close()
    return "\n".join(out)
