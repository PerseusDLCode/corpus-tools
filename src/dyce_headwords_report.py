"""Write the outputs of the Dyce headword analysis: entries.tsv, review.tsv, pagemap.tsv, report.org."""
from __future__ import annotations

import collections
import csv
import random
import statistics
from pathlib import Path

from dyce_headwords import Result
from dyce_pages import STEM

ENTRY_COLS = ["id", "headword", "class", "cues", "lemma", "rule", "location", "n_locations", "match_status", "distance",
              "scene_status", "line_offset", "globe_text", "page_start", "page_end", "page_end_max", "image_start", "image_end", "image_end_max"]
REVIEW_COLS = ["reason", "id", "headword", "class", "lemma", "location", "match_status", "line_offset", "page_start", "page_end", "page_end_max",
               "image_start", "crop", "entry_text", "verdict", "notes"]


def image_name(idx: int | None) -> str:
    return f"{STEM}_{idx:04d}.jp2" if idx is not None else ""


def entry_row(r: Result, pmap: dict[str, int]) -> dict:
    l = r.locs[0] if r.locs else None
    return {
        "id": r.id, "headword": r.headword, "class": r.cls, "cues": ";".join(r.cues), "lemma": r.lemma, "rule": r.rule,
        "location": l.label() if l else "", "n_locations": len({x.key() for x in r.locs}),
        "match_status": r.status, "distance": "" if r.dist is None else r.dist, "scene_status": r.scene_status,
        "line_offset": "" if r.line_offset is None else r.line_offset,
        "globe_text": r.globe_text if (r.status in ("exact", "near") or r.scene_status) else "",
        "page_start": r.page_start, "page_end": r.page_end, "page_end_max": r.page_end_max,
        "image_start": image_name(pmap.get(r.page_start)), "image_end": image_name(pmap.get(r.page_end)),
        "image_end_max": image_name(pmap.get(r.page_end_max)),
    }


def write_tsv(path: Path, cols: list[str], rows: list[dict]) -> None:
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, cols, delimiter="\t", lineterminator="\n", extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def true_not_found(r: Result) -> bool:
    return r.status == "not-found" and not r.scene_status and r.cls != "cross-reference"


def review_rows(results: list[Result], pmap: dict[str, int], seed: int = 1, sample: int = 42) -> list[tuple[str, Result]]:
    """Every row whose lemma was not found anywhere in the scene, every near, unclear and
    no-location row, and a stratified sample of the rest."""
    out: list[tuple[str, Result]] = []
    taken: set[str] = set()
    def add(reason: str, r: Result) -> None:
        if r.id not in taken:
            taken.add(r.id)
            out.append((reason, r))
    for r in results:
        if r.cls == "unclear":
            add("unclear", r)
        elif r.status == "no-location":
            add("no-location", r)
        elif (r.status == "near" or r.scene_status == "near") and r.rule != "headword":
            add("near", r)
        elif true_not_found(r) and r.status != "no-globe":
            add("not-found-in-scene", r)
    strata: dict[str, list[Result]] = collections.defaultdict(list)
    for r in results:
        if r.id in taken or r.status == "no-globe":
            continue
        if r.cls == "cross-reference":
            strata["cross-reference"].append(r)
        elif r.status == "exact":
            strata[f"{r.cls}/exact-at-line"].append(r)
        elif r.scene_status == "exact":
            strata[f"{r.cls}/exact-off-line"].append(r)
        elif r.cls == "word-gloss":
            strata["word-gloss/no-quotation"].append(r)
    rng = random.Random(seed)
    keys = sorted(strata)
    per = max(1, sample // max(1, len(keys)))
    for k in keys:
        for r in rng.sample(strata[k], min(per, len(strata[k]))):
            add(f"sample:{k}", r)
    return out


def review_row(reason: str, r: Result, pmap: dict[str, int], crop: str = "") -> dict:
    e = entry_row(r, pmap)
    return {"reason": reason, "id": r.id, "headword": r.headword, "class": r.cls, "lemma": r.lemma, "location": e["location"],
            "match_status": r.status + (f"/{r.scene_status}-in-scene" if r.scene_status else ""),
            "line_offset": e["line_offset"], "page_start": r.page_start, "page_end": r.page_end, "page_end_max": r.page_end_max,
            "image_start": e["image_start"], "crop": crop,
            "entry_text": r.text[:320], "verdict": "", "notes": ""}


def _table(rows: list[list], header: list[str]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "+".join("-" * (len(h) + 2) for h in header) + "|"]
    for r in rows:
        lines.append("| " + " | ".join(str(c) for c in r) + " |")
    return "\n".join(lines)


def write_report(path: Path, results: list[Result], *, stamp: str, pagecheck: list[dict], reviews: list[tuple[str, Result]],
                 n_crops: int) -> None:
    n = len(results)
    by_cls = collections.Counter(r.cls for r in results)
    st = collections.Counter(r.status for r in results)
    cross = collections.Counter((r.cls, (r.status if r.status in ("exact", "near") else
                                        "off-line (in scene)" if r.scene_status else r.status)) for r in results)
    classes = ["passage-note", "phrase-gloss", "word-gloss", "cross-reference", "unclear"]
    cols = ["exact", "near", "off-line (in scene)", "not-found", "no-lemma", "no-location", "no-globe"]
    rows = [[c, by_cls[c]] + [cross.get((c, k), 0) for k in cols] for c in classes]
    rows.append(["total", n] + [sum(cross.get((c, k), 0) for c in classes) for k in cols])

    # offsets: how far the printed (Cambridge-numbered) lines are from the Globe's, by work
    off: dict[str, list[int]] = collections.defaultdict(list)
    for r in results:
        if r.locs and r.line_offset is not None and (r.status in ("exact", "near") or r.scene_status):
            off[r.locs[0].work].append(r.line_offset)
    orows = []
    for w in sorted(off, key=lambda w: -len(off[w])):
        v = off[w]
        within = sum(1 for x in v if abs(x) <= 2)
        orows.append([w, len(v), f"{100 * within / len(v):.0f}%", statistics.median(v), min(v), max(v)])

    cue_counts = collections.Counter(c.split(":")[0] for r in results for c in r.cues)
    rule_counts = collections.Counter((r.cls, r.rule) for r in results if r.rule)
    page_counts = collections.Counter(p["verdict"] for p in pagecheck)
    review_counts = collections.Counter(reason.split(":")[0] for reason, _ in reviews)
    tnf = [r for r in results if true_not_found(r) and r.status != "no-globe"]
    nowork = collections.Counter(r.locs[0].work for r in results if r.status == "no-globe" and r.locs)
    disagree = sum(1 for r in results if r.n_disagree)
    gloss_quote_missing = sum(1 for r in results if r.cls == "word-gloss" and "quotation-not-in-scene" in r.cues)

    with open(path, "w", encoding="utf-8") as f:
        w = f.write
        w("#+TITLE: Dyce headwords: classes and lemma check against the Globe\n")
        w("#+PROPERTY: header-args :eval never\n\n")
        w(f"Generated by corpus-tools =dyce-headwords=. {stamp}\n\n")
        w("Task =p4/dyce-headword-classes=; question =p4/dyce-headwords= in =forum.org=. "
          "Analysis only: nothing in =data/= is changed.\n\n")
        w("* Counts\n\n")
        w(f"{n} entries. Rows are the class; columns the match status of the first citation's reading, "
          "against the Globe text at the cited line (±2 lines). /off-line (in scene)/ means that the window "
          "did not match but the same words are elsewhere in the cited scene.\n\n")
        w(_table(rows, ["class"] + ["entries"] + cols) + "\n\n")
        w("* The rule as implemented\n\n")
        w("Dyce files a phrase under its key word and moves the words that precede it after a dash. The printed "
          "lemma is /the words after the dash + the headword + the words between the headword and the dash/ "
          "(trailing comma dropped). The code (=src/dyce_headwords.py=) works on the entry's printed text, because "
          "the P4 leaves many citations as bare text (1,471 entries have no =<cit>=):\n\n")
        w("1. Flatten the entry; find every Shakespeare citation as a title followed by a locator "
          "(=i. 1. 42=; =SONNETS, liv. 5=; =VENUS AND ADONIS, 656=). The work comes from the printed title; "
          "=bibl/@n= is only compared.\n")
        w("2. For the first citation, take the text between the headword and the citation. Candidate lemmas, in this order: "
          "(a) /inverted/: the dash is in the lead or in the italic/quote span that follows the headword (a colon before "
          "the dash, as in a quoted speech, makes it =inverted-colon=, accepted only if the Globe confirms it); "
          "(b) /run-on/: headword + that text, when there is no dash and no colon; "
          "(c) /quotation/: the quotation that closes the lead (the P4 =<quote>=, an italic span, or the text after the "
          "last colon outside parentheses); (d) /headword/: if there is no quotation, the headword or its stem.\n")
        w("3. Each candidate is looked for at the cited line ±2 (normalized: case, punctuation, apostrophes, hyphens; "
          "'. . .' splits a lemma into fragments that must occur in order). =exact= is a whole match, =near= an "
          "approximate one within about 16% edit distance (the distance is given), =not-found= neither. If the window "
          "fails, the same is tried over the whole scene and recorded (=scene_status=, =line_offset=). The first "
          "candidate that matches fixes the entry's reading.\n")
        w("4. Class: =cross-reference= (no Shakespeare location; =See= within the first words); =phrase-gloss= "
          "(inverted or run-on reading, two or more distinct Shakespeare locations); =passage-note= (inverted or "
          "run-on reading, one location, lemma found at it or in its scene); =word-gloss= (the reading is the headword "
          "and its quotation); =unclear= (no usable location, or a dash reading that matched nowhere with one location).\n\n")
        w("Which reading matched, by class (=rule=: =lead:= text before the citation, =span:= the italic/quote span after the headword):\n\n")
        rc = sorted(rule_counts.items())
        w(_table([[c, ru, k] for (c, ru), k in rc], ["class", "rule", "entries"]) + "\n\n")
        w("* The citations are in Cambridge numbering, not the Globe's\n\n")
        w("The title page reads /Adapted for reference to the Cambridge Text/, and the Prefatory Note (image 0011) says: "
          "Dyce's references to Shakespeare were only to volume and page of his own edition; /references to the particular "
          "play, with act, scene, and line (Cambridge numbering), or the particular poem, with title and line, have been "
          "substituted/; /references to the Cambridge text have been inserted when the word defined, as given in that text, "
          "varies from Dyce's text/; and where Dyce referred to his notes for an explanation, /the information in the notes "
          "has been transferred to the Glossary/. So the act, scene and line numbers are the 1904 adapter's, in the Cambridge "
          "edition's numbering, and the Globe's differs from it. The signed offset (Globe line minus the printed line) is by "
          "work below; the work is the printed title of the first citation.\n\n")
        w(_table(orows, ["work", "found", "within ±2", "median offset", "min", "max"]) + "\n\n")
        pv = {True: [0, 0], False: [0, 0]}
        for r in results:
            if r.prose is not None and r.line_offset is not None and (r.status in ("exact", "near") or r.scene_status):
                pv[r.prose][1] += 1
                pv[r.prose][0] += abs(r.line_offset) <= 2
        w("Where the words are found, by whether the Globe line is verse or prose:\n\n")
        w(_table([[("prose" if k else "verse"), t, f"{100 * n / t:.0f}%" if t else "-"] for k, (n, t) in sorted(pv.items(), reverse=True)],
                 ["Globe line", "found", "within ±2 of the printed line"]) + "\n\n")
        w("Large minima and maxima include coincidences (a short quotation found at some other place in the scene); "
          "the medians and the share within ±2 are the signal. Verse lines mostly agree and prose lines often do not, and "
          "the works that agree worst are the prose-heavy ones: this fits two systems that count prose by their own printed "
          "lines. Not every offset is explained by that (verse also drifts, and the Cambridge-to-Globe correspondence has "
          "not been established here). The ±2 window is too strict for checking the printed citations against the Globe: "
          "the scene is the safe unit, and the offset is recorded for =p4/dyce-verification=.\n\n")
        w("* What the failures have in common\n\n")
        w(f"- {len(tnf)} entries have a reading whose words are not in the cited scene at all (=not-found-in-scene= in =review.tsv=).\n")
        if nowork:
            w("- No Globe edition exists for " + ", ".join(f"=%s= (%d entries)" % kv for kv in sorted(nowork.items()))
              + "; those entries are =no-globe=, not failures.\n")
        w(f"- {disagree} entries have a =bibl/@n= whose work code differs from the printed title "
          "(confirms that the P4 =@n= is unreliable, as AGENTS.md says).\n")
        w(f"- {gloss_quote_missing} word-glosses have a quotation that is not in the cited scene, so the check fell back to the "
          "headword. Many of these are glosses or editors' words the P4 tagged as =<quote>= (e.g. =palter=: /to shuffle, "
          "to equivocate .../); not yet read against the page.\n")
        com = collections.Counter(c.split(":", 1)[1] for r in results for c in r.cues if c.startswith("commentators:"))
        names = collections.Counter(nm for k, v in com.items() for nm in k.split(",") for _ in range(v))
        n_com = sum(1 for r in results if any(c.startswith("commentators:") for c in r.cues))
        n_br = sum(1 for r in results if "bracket-in-commentator-quote" in r.cues)
        n_note = sum(1 for r in results if "bracketed-note-in-quote" in r.cues)
        w(f"- Voices: {n_com} entries quote a named commentator or editor in a =<cit>= (most often "
          + ", ".join(f"{k} {v}" for k, v in names.most_common(6)) + f"); in {n_br} of them the quotation has square "
          f"brackets, and in {n_note} a bracketed /Note/, a bracketed insertion inside the commentator's quotation (unattributed: in =Mortimer.= the page "
          "shows the commentator brackets his own remarks, so it is probably his) "
          "(cues =commentators:=, =bracket-in-commentator-quote=, =bracketed-note-in-quote=).\n")
        n_cam = sum(1 for r in results if "cambridge-reading" in r.cues)
        w(f"- {n_cam} entries mention /Cambridge/: the 1904 adapter's note that the Cambridge text reads differently from "
          "Dyce's. A word that differs from the Globe in those entries is a variant the page already records, not an error.\n")
        w("- Cue frequencies: " + ", ".join(f"=%s= %d" % kv for kv in cue_counts.most_common(14)) + ".\n\n")
        w("* Page images\n\n")
        w("The page images are the JP2s in =../dyce-witnesses= (300 ppi; the PDF's text layer is JBIG2 and "
          "substitutes glyphs, so it is not used for letters). Each JP2 was read by tesseract; "
          "the printed page number and running head give the map =pagemap.tsv= from the P4's =<pb n=\"part.page\">= to "
          "an image. The P4 puts a =<pb>= at the end of the entry in which the break falls, or just after the last entry "
          "of a page, not at the break itself. So =page_start= (the last =<pb>= before the entry) is reliable: the first "
          "entry after a =<pb>= begins on that page. A =<pb>= with text after it inside an entry is a real straddle; "
          "one with nothing after it is ambiguous, because the entry ends on that page or on the one before (=Mortimer.= "
          "ends at the foot of page 41 and carries =<pb n=\"2.42\">=). =page_end= is the last page certainly reached "
          "(the last =<pb>= with text after it, else =page_start=); =page_end_max= is the P4's last =<pb>=. Where they "
          "differ, look at both images. Check: the first headword after each =<pb>= should be on that image.\n\n")
        w(_table([[k, v] for k, v in sorted(page_counts.items())], ["verdict", "page breaks"]) + "\n\n")
        w("* The review sheet\n\n")
        w(f"=review.tsv= has {len(reviews)} rows: " + ", ".join(f"{k} {v}" for k, v in sorted(review_counts.items())) +
          f". {n_crops} rows have a crop of the page from the entry's headword (=crops/=); every row names the image. "
          "Columns =verdict= and =notes= are for Cliff. Things to look at on the page: whether the bold runs over the "
          "reconstructed lemma or only the headword; whether the italic runs over the words before or after the dash; "
          "whether editors' notes are in roman inside quotation marks; the entry's first and last page.\n\n")
        w("The rows that stand for /offset/ (words found in the scene, not at the cited line) are not in the sheet "
          "except in the sample: they are a numbering matter, listed in =entries.tsv=.\n")
