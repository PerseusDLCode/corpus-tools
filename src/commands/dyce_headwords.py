from __future__ import annotations

import argparse
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import dyce_headwords as D
import dyce_headwords_report as R
import dyce_pages as P

REPO = Path(__file__).resolve().parents[2]


def _git(*args: str) -> str:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True, text=True).stdout.strip()


def main() -> None:
    ap = argparse.ArgumentParser(
        prog="dyce-headwords",
        description="Classify Dyce's glossary entries and check each reconstructed lemma against the Globe. "
        "Analysis only: reads the Dyce P5 and the Globe editions, writes into --out.")
    ap.add_argument("--dyce", type=Path, required=True, help="dyce.glossary.perseus-eng1.xml")
    ap.add_argument("--shakespeare", type=Path, required=True, help="canonical-engLit data/shakespeare")
    ap.add_argument("--witnesses", type=Path, required=True, help="dyce-witnesses (the JP2 page images)")
    ap.add_argument("--ocr-cache", type=Path, required=True, help="directory for the tesseract text of each JP2 (made if absent)")
    ap.add_argument("-o", "--out", type=Path, required=True, help="doc/dyce-headwords/")
    ap.add_argument("--crops", choices=["none", "review", "sample"], default="review",
                    help="cut page crops for: no rows, the rows to review that are not just offsets, or only the sample")
    ap.add_argument("--seed", type=int, default=1)
    a = ap.parse_args()

    commit, dirty = _git("rev-parse", "--short", "HEAD"), bool(_git("status", "--porcelain", "--", "src"))
    stamp = f"corpus-tools commit {commit}{'+dirty' if dirty else ''}; input {a.dyce.name}."
    a.out.mkdir(parents=True, exist_ok=True)

    print("tesseract on the JP2s (skips pages already done) ...", file=sys.stderr)
    P.ocr_pages(a.witnesses, a.ocr_cache)
    n_img = len(list((a.witnesses / f"{P.STEM}_jp2").glob("*.jp2")))
    infos = P.page_infos(a.ocr_cache, n_img)
    pmap = P.pagemap(infos)

    print("classifying entries and checking the Globe ...", file=sys.stderr)
    results = D.analyze(a.dyce, a.shakespeare)

    # page-break check: the first headword after each <pb> is on that image
    tree = D.etree.parse(str(a.dyce), D.PARSER)
    pairs, cur = [], None
    for el in tree.getroot().iter(D.q("pb"), D.q("entryFree")):
        if el.tag == D.q("pb"):
            cur = el.get("n")
        elif cur:
            o = el.find(D.q("orth"))
            pairs.append((cur, "".join(o.itertext()) if o is not None else ""))
            cur = None
    pagecheck = P.check_pagebreaks(pairs, a.ocr_cache, pmap)
    R.write_tsv(a.out / "pagemap.tsv", ["pb", "headword", "image", "verdict"], pagecheck)

    R.write_tsv(a.out / "entries.tsv", R.ENTRY_COLS, [R.entry_row(r, pmap) for r in results])

    reviews = R.review_rows(results, pmap, seed=a.seed)
    rows, n_crops = [], 0
    def crop_for(item):
        reason, r = item
        idx = pmap.get(r.page_start)
        if idx is None or a.crops == "none":
            return ""
        if a.crops == "sample" and not reason.startswith("sample"):
            return ""
        if a.crops == "review" and reason == "near":      # a near match needs the text, not the page
            return ""
        out = a.out / "crops" / f"{r.id.replace('/', '_')}.jpg"
        return f"crops/{out.name}" if P.entry_crop(a.witnesses, idx, r.headword, out) else ""
    with ThreadPoolExecutor(6) as ex:
        crops = list(ex.map(crop_for, reviews))
    for (reason, r), c in zip(reviews, crops):
        rows.append(R.review_row(reason, r, pmap, c))
        n_crops += bool(c)
    R.write_tsv(a.out / "review.tsv", R.REVIEW_COLS, rows)
    R.write_report(a.out / "report.org", results, stamp=stamp, pagecheck=pagecheck, reviews=reviews, n_crops=n_crops)
    print(f"{len(results)} entries; {len(reviews)} review rows; {n_crops} crops; output in {a.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
