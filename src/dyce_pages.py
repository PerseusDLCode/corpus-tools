"""Map the Dyce P4's page breaks (<pb n="part.page">) to the page images, and cut entry crops.

The witnesses are in ../dyce-witnesses: generalglossaryt0000dyce_jp2/generalglossaryt0000dyce_NNNN.jp2
(300 ppi greyscale; NNNN is also the PDF page number). The PDF's text layer is a JBIG2 mask
that substitutes glyphs, so it is not used to read letters; page numbers and headwords are
read by tesseract from the JP2s (``ocr_pages``), and the P4 is checked against them
(``check_pagebreaks``).

The P4 places a <pb> at the end of the entry in which the break falls, or just after the last
entry of a page: the first entry after <pb n> begins on page n. A <pb> with nothing after it inside
an entry is ambiguous (the entry ends on that page or the one before); one with text after it is a
real straddle. See dyce_headwords.classify_entry (page_start, page_end, page_end_max).
"""
from __future__ import annotations

import csv
import re
import subprocess
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

STEM = "generalglossaryt0000dyce"


def jp2_path(witness_dir: Path, idx: int) -> Path:
    return Path(witness_dir) / f"{STEM}_jp2" / f"{STEM}_{idx:04d}.jp2"


def ocr_pages(witness_dir: Path, cache: Path, jobs: int = 8, only: set[int] | None = None) -> None:
    """tesseract every JP2 (or those in ``only``) into cache/NNNN.txt, skipping those done."""
    cache.mkdir(parents=True, exist_ok=True)
    files = sorted((Path(witness_dir) / f"{STEM}_jp2").glob("*.jp2"))

    def one(p: Path) -> None:
        idx = int(p.stem.rsplit("_", 1)[1])
        if only is not None and idx not in only:
            return
        out = cache / f"{idx:04d}"
        if out.with_suffix(".txt").exists() and out.with_suffix(".txt").stat().st_size:
            return
        subprocess.run(["tesseract", str(p), str(out), "--psm", "4"], capture_output=True, check=False)

    with ThreadPoolExecutor(jobs) as ex:
        list(ex.map(one, files))


def read_ocr(cache: Path, idx: int) -> str:
    for name in (f"{idx:04d}.txt", f"{STEM}_{idx:04d}.txt"):
        p = Path(cache) / name
        if p.exists():
            return p.read_text(errors="replace")
    return ""


def _fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).lower().replace("œ", "oe").replace("æ", "ae")
    return re.sub(r"[^a-z0-9]", "", s)


@dataclass
class PageInfo:
    idx: int
    printed: int | None
    part: int | None
    head: str


def page_infos(cache: Path, n_pages: int) -> list[PageInfo]:
    """Printed page number and running head of each image, from the OCR's first line. The
    number is read per page, so it is noisy; ``pagemap`` does not rely on it page by page."""
    infos: list[PageInfo] = []
    for idx in range(n_pages):
        txt = read_ocr(cache, idx)
        first = next((l.strip() for l in txt.splitlines() if l.strip()), "")
        m = re.match(r"^(\d{1,4})\s+(\D.*)$", first) or re.match(r"^(\D.*?)\s+(\d{1,4})$", first)
        printed, head = None, first
        if m:
            if m.group(1).isdigit():
                printed, head = int(m.group(1)), m.group(2)
            else:
                printed, head = int(m.group(2)), m.group(1)
        infos.append(PageInfo(idx, printed, None, head))
    return infos


def offsets(infos: list[PageInfo]) -> list[tuple[int, int, int]]:
    """The image-minus-printed-number offsets: [(first image, last image, offset)], one per part.
    Within a part the offset is constant, so a misread number is outvoted; a new part begins
    where the (smoothed) offset jumps by more than 50 (the numbers restart in Part II)."""
    pts = [(i.idx, i.idx - i.printed) for i in infos if i.printed is not None]
    if not pts:
        return []
    import statistics
    sm = []
    for k, (idx, _) in enumerate(pts):
        win = [o for _, o in pts[max(0, k - 7): k + 8]]
        sm.append((idx, statistics.median(win)))
    segs: list[list[int]] = []
    for idx, o in sm:
        if segs and abs(o - segs[-1][2]) <= 50:
            segs[-1][1] = idx
        else:
            segs.append([idx, idx, int(o)])
    import collections
    out = []
    for a, b, _ in segs:
        votes = collections.Counter(o for idx, o in pts if a <= idx <= b)
        out.append((a, b, votes.most_common(1)[0][0]))
    return out


def pagemap(infos: list[PageInfo]) -> dict[str, int]:
    """'part.page' -> image index, from the per-part offsets."""
    out: dict[str, int] = {}
    segs = offsets(infos)
    for part, (a, b, off) in enumerate(segs, 1):
        lo = off + 1                                    # printed page 1 of the part
        hi = segs[part][2] if part < len(segs) else b   # up to the image before the next part's page 1
        for idx in range(lo, hi + 1):
            out[f"{part}.{idx - off}"] = idx
    return out


def check_pagebreaks(pb_following_headword: list[tuple[str, str]], cache: Path, pmap: dict[str, int]) -> list[dict]:
    """For each <pb n>, the headword of the first entry after it must be on that image.
    Returns rows (pb, headword, image, verdict) with verdict ok | previous | next | not-found | no-image."""
    rows = []
    for pb, hw in pb_following_headword:
        idx = pmap.get(pb)
        w = _fold(hw)
        if idx is not None and len(w) < 3:
            rows.append({"pb": pb, "headword": hw, "image": idx, "verdict": "too-short-to-check"})
            continue
        if idx is None:
            rows.append({"pb": pb, "headword": hw, "image": "", "verdict": "no-image"})
            continue
        def has(i: int) -> bool:
            return len(w) >= 3 and w in _fold(read_ocr(cache, i))
        if has(idx):
            v = "ok"
        elif has(idx - 1):
            v = "previous"
        elif has(idx + 1):
            v = "next"
        else:
            v = "not-found"
        rows.append({"pb": pb, "headword": hw, "image": idx, "verdict": v})
    return rows


def entry_crop(witness_dir: Path, idx: int, headword: str, out: Path, height: int = 560, work: Path | None = None) -> bool:
    """Crop the page image from the line where the headword begins. Uses tesseract TSV to find
    the headword's box on the page; returns False if it can't be found (the whole page is
    still named in the row)."""
    src = jp2_path(witness_dir, idx)
    res = subprocess.run(["tesseract", str(src), "stdout", "--psm", "4", "tsv"], capture_output=True, text=True)
    want = _fold(headword)
    best = None
    for line in res.stdout.splitlines()[1:]:
        f = line.split("\t")
        if len(f) < 12 or not f[11].strip():
            continue
        left, top, w, h = (int(f[6]), int(f[7]), int(f[8]), int(f[9]))
        if _fold(f[11]) == want and left < 700:           # headwords start the line, near the left margin
            best = (left, top, w, h)
            break
    if best is None:
        return False
    _, top, _, _ = best
    y = max(0, top - 30)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(".tmp.png")
    subprocess.run(["magick", str(src), "-crop", f"1600x{height}+120+{y}", "+repage", "-resize", "75%", "-quality", "70", str(out)],
                   capture_output=True, check=True)
    return out.exists()
