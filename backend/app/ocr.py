"""Turn a PDF or photo into straightened page images and lines of text with positions."""
import os
import subprocess
import tempfile
from pathlib import Path

os.environ.setdefault("OMP_THREAD_LIMIT", "1")  # one Tesseract = one CPU core

import cv2

import numpy as np
import pypdfium2 as pdfium
from PIL import Image, ImageOps

cv2.setNumThreads(1)  # each worker already uses one core
MAX_PAGES = 60
LONG_SIDE = 2200  # pixels; enough for clear text without using much memory
Image.MAX_IMAGE_PIXELS = 60_000_000


def load_pages(path: str):
    """Yield each page as a colour image, one at a time to keep memory low."""
    with open(path, "rb") as fh:
        is_pdf = b"%PDF" in fh.read(1024)
    if is_pdf:
        pdf = pdfium.PdfDocument(path)
        if len(pdf) > MAX_PAGES:
            raise ValueError(f"file has more than {MAX_PAGES} pages")
        for page in pdf:
            scale = LONG_SIDE / max(page.get_size())
            yield page.render(scale=scale).to_pil().convert("RGB")
    else:
        image = ImageOps.exif_transpose(Image.open(path)).convert("RGB")
        image.thumbnail((LONG_SIDE, LONG_SIDE))
        yield image


def crop_background(rgb: np.ndarray) -> np.ndarray:
    """Phone photos have a coloured table around the paper. Cut it off."""
    corner = np.median(rgb[:12, :12].reshape(-1, 3), axis=0)
    if corner.min() > 200:
        return rgb  # a scan: the corner is already paper
    different = (np.abs(rgb.astype(int) - corner).max(axis=2) > 30).astype(np.uint8)
    rows = np.where(different.mean(axis=1) > 0.3)[0]
    cols = np.where(different.mean(axis=0) > 0.3)[0]
    if len(rows) < 200 or len(cols) < 200:
        return rgb
    return rgb[rows[0]:rows[-1] + 1, cols[0]:cols[-1] + 1]


def find_tilt(gray: np.ndarray) -> float:
    """Try small angles. Text rows line up best at the right one."""
    small = cv2.resize(gray, None, fx=0.35, fy=0.35, interpolation=cv2.INTER_AREA)
    margin = [int(s * 0.03) for s in small.shape]
    small = small[margin[0]:-margin[0], margin[1]:-margin[1]]
    ink = (small < 130).astype(np.float32)
    h, w = ink.shape

    def score(angle):
        turn = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
        rows = cv2.warpAffine(ink, turn, (w, h)).sum(axis=1)
        return float(((rows[1:] - rows[:-1]) ** 2).sum())

    best = max(np.arange(-5, 5.1, 0.5), key=score)
    return float(max(np.arange(best - 0.4, best + 0.41, 0.1), key=score))


def straighten(image: Image.Image) -> Image.Image:
    rgb = crop_background(np.array(image))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    angle = find_tilt(gray)
    h, w = gray.shape
    turn = cv2.getRotationMatrix2D((w / 2, h / 2), angle, 1)
    return Image.fromarray(cv2.warpAffine(rgb, turn, (w, h), borderValue=(255, 255, 255)))


def read_lines(image: Image.Image, variant: int = 0, lang: str = "eng") -> list[dict]:
    """Run Tesseract. `variant` changes size and mode, to get an independent second reading."""
    scale, mode = [(1.0, 4), (1.4, 6), (0.75, 4)][variant]
    gray = image.convert("L")
    if scale != 1.0:
        gray = gray.resize((int(gray.width * scale), int(gray.height * scale)), Image.LANCZOS)
    with tempfile.TemporaryDirectory() as folder:
        source = Path(folder) / "page.png"
        gray.save(source)
        run = subprocess.run(
            ["tesseract", str(source), "-", "--psm", str(mode), "-l", lang, "tsv"],
            capture_output=True, text=True, timeout=90, check=True)
    words = []
    for row in run.stdout.splitlines()[1:]:
        cells = row.split("\t")
        if len(cells) < 12 or not cells[11].strip() or float(cells[10]) < 0:
            continue
        x, y, w, h = (int(c) / scale for c in cells[6:10])
        if h > image.height * 0.08 or h < 6:
            continue  # page borders and specks
        words.append(dict(text=cells[11].strip(), x=x, y=y, w=w, h=h, conf=float(cells[10])))
    return group_lines(words)


def group_lines(words: list[dict]) -> list[dict]:
    """Words at the same height belong to one line."""
    rows: list[list[dict]] = []
    for word in sorted(words, key=lambda w: w["y"] + w["h"] / 2):
        middle = word["y"] + word["h"] / 2
        if rows:
            last = rows[-1]
            last_middle = sum(w["y"] + w["h"] / 2 for w in last) / len(last)
            if middle - last_middle < 14:
                last.append(word)
                continue
        rows.append([word])
    lines = []
    for row in rows:
        row.sort(key=lambda w: w["x"])
        x, y = min(w["x"] for w in row), min(w["y"] for w in row)
        right, bottom = max(w["x"] + w["w"] for w in row), max(w["y"] + w["h"] for w in row)
        lines.append(dict(
            text=" ".join(w["text"] for w in row),
            box=[round(x), round(y), round(right - x), round(bottom - y)],
            conf=round(sum(w["conf"] for w in row) / len(row), 1)))
    return lines
