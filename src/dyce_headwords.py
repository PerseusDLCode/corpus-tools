"""Classify Dyce's glossary entries and test each entry's lemma against the Globe.

Dyce files a phrase under its key word and moves the words that precede the key word
after a dash. The printed lemma is: the words after the dash, then the headword, then
any words between the headword and the dash ("advertise — To one that can my part in
him," is the lemma "To one that can my part in him advertise"). See
canonical-engLit doc/forum.org #p4/dyce-headwords and agenda #p4/dyce-headword-classes.

Analysis only: reads the regenerated P5 Dyce and the Globe editions, writes nothing to them.

Method, in the order the code does it
  1. Flatten each entry to plain text with spans (quote, italic, bibl).
  2. Find every Shakespeare citation in the printed text (title + act. scene. line, or the
     poems' forms), whether or not the P4 wrapped it in <cit>/<bibl>.
  3. For the first citation build candidate lemmas from the text before it and look for each
     at the cited line and two lines either side. The first candidate that matches wins; that
     the hypothesis matched is what classifies the entry (a "word-gloss" lemma is the
     headword, and what is checked is the quotation).
  4. Classify from the cues.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

from globe_lookup import Globe, GlobeWork

TEI = "http://www.tei-c.org/ns/1.0"
XMLNS = "http://www.w3.org/XML/1998/namespace"
PARSER = etree.XMLParser(load_dtd=False, resolve_entities=False, no_network=True)


def q(tag: str) -> str:
    return f"{{{TEI}}}{tag}"


# ---------------------------------------------------------------------------------------
# Titles as Dyce prints them -> corpus work code. Keys are squashed (A-Z0-9 only).
# ---------------------------------------------------------------------------------------
TITLES: dict[str, str] = {
    "HAMLET": "ham", "KINGLEAR": "lr", "1HENRYIV": "1h4", "2HENRYIV": "2h4", "HENRYIV": "1h4",
    "1HENRYVI": "1h6", "2HENRYVI": "2h6", "3HENRYVI": "3h6", "HENRYV": "h5", "HENRYVIII": "h8",
    "KINGHENRYVIII": "h8", "2KINGHENRYIV": "2h4", "THEMERRYWIVESOFWINDSOR": "wiv",
    "OTHELLO": "oth", "TROILUSANDCRESSIDA": "tro", "ANTONYANDCLEOPATRA": "ant",
    "LOVESLABOURSLOST": "lll", "ROMEOANDJULIET": "rom", "CYMBELINE": "cym", "TWELFTHNIGHT": "tn",
    "RICHARDIII": "r3", "RICHARDII": "r2", "THEWINTERSTALE": "wt", "ASYOULIKEIT": "ayl",
    "THETEMPEST": "tmp", "MEASUREFORMEASURE": "mm", "CORIOLANUS": "cor", "MACBETH": "mac",
    "KINGJOHN": "jn", "MUCHADOABOUTNOTHING": "ado", "ALLSWELLTHATENDSWELL": "aww",
    "THETAMINGOFTHESHREW": "shr", "TAMINGOFTHESHREW": "shr", "TIMONOFATHENS": "tim",
    "THEMERCHANTOFVENICE": "mv", "MERCHANTOFVENICE": "mv", "MIDSUMMERNIGHTSDREAM": "mnd",
    "THETWOGENTLEMENOFVERONA": "tgv", "JULIUSCAESAR": "jc", "TITUSANDRONICUS": "tit",
    "THETWONOBLEKINSMEN": "tnk", "THECOMEDYOFERRORS": "err", "COMEDYOFERRORS": "err",
    "PERICLES": "per", "SONNETS": "son", "THEPASSIONATEPILGRIM": "pp", "PASSIONATEPILGRIM": "pp",
    "PILGRIM": "pp", "VENUSANDADONIS": "ven", "THERAPEOFLUCRECE": "luc", "LUCRECE": "luc",
    "ALOVERSCOMPLAINT": "lc", "THEPHNIXANDTURTLE": "pht", "THEPHOENIXANDTURTLE": "pht",
    "THEPHENIXANDTURTLE": "pht",
}
# OCR-damaged spellings seen in the P4
TITLES.update({"THEWINTERSTALE": "wt", "COMEDYOFERRORS": "err", "CORIOLANUS": "cor", "CORIOLANUS": "cor",
               "THEWINTERSTALE": "wt"})
POEM_CODES = {"son", "ven", "luc", "lc", "pht", "pp"}
ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}


def roman(s: str) -> int | None:
    s = s.lower()
    if not s or any(c not in ROMAN for c in s):
        return None
    tot = 0
    for i, c in enumerate(s):
        v = ROMAN[c]
        tot += -v if i + 1 < len(s) and ROMAN[s[i + 1]] > v else v
    return tot


def squash(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).upper().replace("Œ", "OE").replace("Æ", "AE")
    return re.sub(r"[^A-Z0-9]", "", s)


_TITLE_KEYS = sorted(TITLES, key=len, reverse=True)

# act. scene. line | act. scene | roman. line (sonnets, pp) | bare line (poems)
LOC_PLAY = re.compile(r"(?<![A-Za-z])([ivxl]{1,5})\s?\.\s?(\d{1,2})\s?\.?\s?(\d{1,4})?(?!\d)")
LOC_ROMAN_LINE = re.compile(r"(?<![A-Za-z])([ivxlc]{1,7})\s?\.\s?(\d{1,4})(?!\d)")
LOC_LINE = re.compile(r"\s?,?\s?(\d{1,4})(?!\d)")


@dataclass
class Loc:
    work: str
    act: int | None          # act; sonnet/pp poem number; 0 for flat poems
    scene: int | None        # scene; 0 for poems
    line: int | None
    printed: str
    start: int               # offset of the title in the entry text
    end: int                 # offset of the end of the locator
    ok: bool = True          # False: title found but no readable locator

    def key(self) -> tuple:
        return (self.work, self.act, self.scene, self.line)

    def label(self) -> str:
        if self.work in {"ven", "luc", "lc", "pht"}:
            return f"{self.work} {self.line}"
        if self.work in {"son", "pp"}:
            return f"{self.work} {self.act}.{self.line}"
        return f"{self.work} {self.act}.{self.scene}.{self.line if self.line is not None else '?'}"


@dataclass
class Flat:
    text: str
    spans: list[tuple[int, int, str]]   # (start, end, kind): quote, ital, bibl, bibl-shak, author, orth


def flatten(entry: etree._Element) -> tuple[Flat, str]:
    """Plain text of an entry with kinds of spans. Spaces are put at the edges of orth,
    cit, quote and bibl (the P4 has none there); inline markup inside a word is left alone."""
    out: list[str] = []
    spans: list[tuple[int, int, str]] = []
    pos = 0

    def put(s: str | None) -> None:
        nonlocal pos
        if not s:
            return
        s = re.sub(r"\s+", " ", s)
        if s.startswith(" ") and (not out or out[-1].endswith(" ")):
            s = s[1:]
        if not s:
            return
        out.append(s)
        pos += len(s)

    def space() -> None:
        put(" ")

    def walk(el: etree._Element, top: bool = False) -> None:
        tag = etree.QName(el).localname if isinstance(el.tag, str) else None
        if tag == "pb":
            return
        kind = None
        if tag in ("orth", "cit", "quote", "bibl"):
            space()
        if tag == "quote":
            kind = "quote"
            cit = el.getparent()
            b = cit.find(q("bibl")) if cit is not None and cit.tag == q("cit") else None
            # a quotation whose bibl names no Shakespeare locator is a commentator's or editor's words
            if b is not None and not find_locs(re.sub(r"\s+", " ", "".join(b.itertext()))):
                kind = "quote-ed"
        elif tag == "hi" and el.get("rend") == "ital":
            kind = "ital"
        elif tag == "bibl":
            kind = "bibl-shak" if (el.get("n") or "").startswith("shak") else "bibl"
        elif tag == "orth":
            kind = "orth"
        start = pos
        put(el.text)
        for ch in el:
            walk(ch)
            if ch.tail:
                put(ch.tail)
        if tag in ("orth", "cit", "quote", "bibl"):
            space()
        if kind:
            spans.append((start, pos, kind))

    walk(entry, True)
    text = "".join(out)
    # trim and keep offsets valid by only stripping the right side
    lead = len(text) - len(text.lstrip())
    spans = [(max(0, a - lead), max(0, b - lead), k) for a, b, k in spans]
    text = text.strip()
    return Flat(text, spans), entry.get(f"{{{XMLNS}}}id") or ""


def find_locs(text: str) -> list[Loc]:
    """Shakespeare citations in the printed text. A citation is a title followed by a locator."""
    locs: list[Loc] = []
    # candidate locator starts: every roman-numeral locator and every ', NNN' after a poem title
    cands: list[tuple[int, re.Match, str]] = []
    for m in LOC_PLAY.finditer(text):
        cands.append((m.start(), m, "play"))
    for m in LOC_ROMAN_LINE.finditer(text):
        cands.append((m.start(), m, "romanline"))
    for m in re.finditer(r"(?<=[A-Za-zŒœ\.]),\s?(\d{1,4})(?!\d)", text):
        cands.append((m.start(), m, "line"))
    taken = -1
    for st, m, kind in sorted(cands, key=lambda c: (c[0], -c[1].end())):
        if st < taken:
            continue
        look = text[max(0, st - 60):st]
        look_trim = re.sub(r"[\s,.;:()\[\]]+$", "", look)
        sq = squash(look_trim)
        key = next((k for k in _TITLE_KEYS if sq.endswith(k)), None)
        if key is None:
            continue
        code = TITLES[key]
        # find the title's start in the text
        need, i = len(key), len(look_trim)
        while i > 0 and need > 0:
            i -= 1
            if re.match(r"[A-Za-z0-9ŒœÆæ]", look_trim[i]):
                need -= 1
        tstart = max(0, st - 60) + i
        printed = text[tstart:m.end()]
        if kind == "play" and code not in POEM_CODES:
            a, s, ln = roman(m.group(1)), int(m.group(2)), m.group(3)
            if a is None:
                continue
            locs.append(Loc(code, a, s, int(ln) if ln else None, printed, tstart, m.end()))
        elif kind == "romanline" and code in ("son", "pp"):
            a = roman(m.group(1))
            if a is None:
                continue
            locs.append(Loc(code, a, 0, int(m.group(2)), printed, tstart, m.end()))
        elif kind == "line" and code in ("ven", "luc", "lc", "pht"):
            locs.append(Loc(code, 0, 0, int(m.group(1)), printed, tstart, m.end()))
        else:
            continue
        taken = m.end()
    # titles with no readable locator ("THE TWO NOBLE KINSMEN, v. 1." cut by a page break, etc.)
    return locs


# ---------------------------------------------------------------------------------------
# Matching against the Globe
# ---------------------------------------------------------------------------------------
def norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", s).lower()
    s = s.replace("œ", "oe").replace("æ", "ae").replace("ſ", "s")
    s = re.sub(r"[’‘'`´]", "", s)
    s = re.sub(r"[-‐‑–—_/]", " ", s)
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def best_substring(pat: str, text: str) -> tuple[int, int, int]:
    """Approximate substring match (Sellers). Returns (distance, start, end) of the best
    substring of text for pat, character-level; empty pat or text -> distance len(pat)."""
    m, n = len(pat), len(text)
    if m == 0:
        return 0, 0, 0
    if n == 0:
        return m, 0, 0
    prev = list(range(m + 1))              # column for text[0:0]
    prev_start = [0] * (m + 1)
    best = (m, 0, 0)
    # dp over text positions j; row over pattern i
    col = prev
    col_start = prev_start
    for j in range(1, n + 1):
        new = [0] * (m + 1)
        new_start = [j] * (m + 1)
        for i in range(1, m + 1):
            cost = 0 if pat[i - 1] == text[j - 1] else 1
            c_sub = col[i - 1] + cost
            c_del = col[i] + 1            # text char extra
            c_ins = new[i - 1] + 1        # pattern char missing
            v = min(c_sub, c_del, c_ins)
            new[i] = v
            if v == c_sub:
                new_start[i] = col_start[i - 1]
            elif v == c_del:
                new_start[i] = col_start[i]
            else:
                new_start[i] = new_start[i - 1]
        if new[m] < best[0]:
            best = (new[m], new_start[m], j)
        col, col_start = new, new_start
    return best


@dataclass
class Match:
    status: str                 # exact | near | not-found
    dist: int = 0
    text: str = ""              # the Globe text matched
    line: int | None = None     # Globe line at the start of the match


_UNITS_CACHE: dict[int, tuple] = {}


def _units_text(units) -> tuple[str, list[tuple[int, int]]]:
    hit = _UNITS_CACHE.get(id(units))
    if hit is not None and hit[0] is units:
        return hit[1], hit[2]
    parts, offs, pos = [], [], 0
    for u in units:
        t = norm(u.text)
        offs.append((pos, u.n))
        parts.append(t)
        pos += len(t) + 1
    res = " ".join(parts), offs
    _UNITS_CACHE[id(units)] = (units, res[0], res[1])
    return res


def _line_at(offs: list[tuple[int, int]], pos: int) -> int | None:
    n = None
    for o, ln in offs:
        if o <= pos:
            n = ln
        else:
            break
    return n


def match_text(lemma: str, units) -> Match:
    """Look for lemma (printed form) in the Globe units. '. . .' splits it into fragments,
    each of which must be found, in order."""
    frags = [norm(f) for f in re.split(r"\s*(?:\.\s?){2,}\s*|…", lemma)]
    frags = [f for f in frags if f]
    hay, offs = _units_text(units)
    if not frags:
        return Match("not-found")
    if not hay:
        return Match("not-found")
    total, found, first_line, cursor = 0, [], None, 0
    for f in frags:
        i = (" " + hay + " ").find(" " + f + " ", cursor)
        if i >= 0:
            d, a, b = 0, i, i + len(f)
        else:
            d, a, b = best_substring(f, hay[cursor:])
            a, b = a + cursor, b + cursor
            lim = 0 if len(f) < 5 else max(1, round(0.16 * len(f)))
            if d > lim:
                return Match("not-found", d, hay[a:b])
        total += d
        found.append(hay[a:b])
        if first_line is None:
            first_line = _line_at(offs, a)
        cursor = b
    return Match("exact" if total == 0 else "near", total, " … ".join(found), first_line)


def headword_check(hw: str, units) -> Match:
    """For entries with no quotation: is the headword (or a word beginning with its stem,
    to allow for inflection) in the text? 'exact' = the whole word; 'near' = the stem."""
    hay, offs = _units_text(units)
    w = norm(hw)
    if not w or not hay:
        return Match("not-found")
    toks = hay.split(" ")
    pos, starts = 0, []
    for t in toks:
        starts.append(pos)
        pos += len(t) + 1
    if " " in w:
        return match_text(hw, units)
    stem = w[:-1] if len(w) > 4 and w[-1] in "ey" else w
    for t, st in zip(toks, starts):
        if t == w:
            return Match("exact", 0, t, _line_at(offs, st))
    for t, st in zip(toks, starts):
        if len(stem) >= 3 and t.startswith(stem):
            return Match("near", abs(len(t) - len(w)), t, _line_at(offs, st))
    return Match("not-found")


# ---------------------------------------------------------------------------------------
# Entries
# ---------------------------------------------------------------------------------------
@dataclass
class Result:
    id: str
    headword: str
    cls: str = "unclear"
    cues: list[str] = field(default_factory=list)
    lemma: str = ""
    rule: str = ""
    locs: list[Loc] = field(default_factory=list)
    status: str = ""
    dist: int | None = None
    globe_text: str = ""
    scene_status: str = ""
    line_offset: int | None = None
    page_start: str = ""
    page_end: str = ""          # last page the entry certainly reaches
    page_end_max: str = ""      # the P4's last <pb> in the entry: the page it ends on, or the page after
    n_cit_editor: int = 0
    text: str = ""
    n_disagree: int = 0
    prose: bool | None = None      # the Globe line the words were found at is prose (True) or verse (False)


DASH = re.compile(r"\s*(?:—|–|--|―|\s-\s)\s*")
SEE = re.compile(r"\bSee\b")


def clean_edge(s: str) -> str:
    return re.sub(r"^[\s,;:.—–-]+|[\s,;:—–-]+$", "", s)


def lemma_candidates(headword: str, rest: str, first_span: str | None, gloss_q: str | None) -> list[tuple[str, str]]:
    """Candidate lemmas, most specific first, as (rule, lemma). rest is the text between the
    headword and the first citation's title; first_span the italic/quote span that directly
    follows the headword, if any."""
    hw = headword
    out: list[tuple[str, str]] = []

    def inversion(src: str, tag: str) -> None:
        m = DASH.search(src)
        if not m:
            return
        before, after = src[:m.start()], src[m.end():]
        before, after = clean_edge(before), clean_edge(after)
        if not after:
            return
        # A colon before the dash usually ends a gloss ("a decoy: quote—more"), but can be inside a
        # quoted speech ("Wor. I cannot blame him: ... blood?—Trembling even at the name of").
        # Keep it as a candidate under its own name; it only counts if the Globe confirms it.
        kind = "inverted-colon" if ":" in before else "inverted"
        out.append((f"{tag}:{kind}", " ".join(x for x in (after, hw, before) if x)))

    inversion(rest, "lead")
    if first_span:
        inversion(first_span, "span")
    lead = clean_edge(rest)
    if ":" not in lead and not DASH.search(lead):
        out.append(("lead:run-on", f"{hw} {lead}".strip()))
    if first_span and not DASH.search(first_span):
        out.append(("span:run-on", f"{hw} {clean_edge(first_span)}"))
    if gloss_q:
        out.append(("quotation", clean_edge(gloss_q)))
    return out


def classify_entry(entry: etree._Element, globe: Globe, page: str) -> Result:
    flat, _ = flatten(entry)
    text = flat.text
    xid = entry.get(f"{{{XMLNS}}}id") or entry.get("n") or ""
    orth = entry.find(q("orth"))
    hw_raw = re.sub(r"\s+", " ", "".join(orth.itertext())).strip() if orth is not None else ""
    hw = re.sub(r"[.,;:]+$", "", hw_raw)
    r = Result(id=xid, headword=hw_raw, text=text)
    r.page_start = page
    # The P4 puts a <pb> at the end of the entry in which the break falls (or just after the last
    # entry of the page), so a <pb> with no text after it inside the entry is ambiguous: the entry
    # ends on that page, or on the one before. A <pb> with text after it is a real straddle.
    xml = etree.tostring(entry, encoding="unicode")
    pbs = re.findall(r'<pb\b[^>]*\bn="([^"]*)"', xml)
    certain = page
    for m in re.finditer(r'<pb\b[^>]*\bn="([^"]*)"[^>]*/>', xml):
        after = re.sub(r"<[^>]+>", "", xml[m.end():])
        if re.search(r"\w", after):
            certain = m.group(1)
    r.page_end = certain
    r.page_end_max = pbs[-1] if pbs else page
    ostart = next((a for a, b, k in flat.spans if k == "orth"), 0)
    oend = next((b for a, b, k in flat.spans if k == "orth"), 0)
    rest_all = text[oend:]
    locs = find_locs(rest_all)
    # offsets are relative to rest_all; shift to text
    for l in locs:
        l.start += oend
        l.end += oend
    # a citation inside a commentator's quotation is the commentator's, not Dyce's
    ed = [(a, b) for a, b, k in flat.spans if k == "quote-ed"]
    locs = [l for l in locs if not any(a <= l.start < b for a, b in ed)]
    r.locs = locs

    # editors / other citations
    r.n_cit_editor = sum(1 for c in entry.findall(q("cit")) if c.find(q("bibl")) is not None
                         and not (c.find(q("bibl")).get("n") or "").startswith("shak"))

    # bibl/@n disagreement with the printed title
    for b in entry.iter(q("bibl")):
        n = b.get("n") or ""
        mm = re.match(r"shak\.\s+(\S+)", n)
        if not mm:
            continue
        bl = find_locs(re.sub(r"\s+", " ", "".join(b.itertext())))
        if bl and bl[0].work != mm.group(1):
            r.n_disagree += 1
    if r.n_disagree:
        r.cues.append(f"bibl-n-disagrees:{r.n_disagree}")
    shak_bibls = [b for b in entry.iter(q("bibl")) if (b.get("n") or "").startswith("shak")]
    # who is quoted: a <cit> whose bibl is not a Shakespeare citation is a commentator's or editor's words
    names: list[str] = []
    for c in entry.findall(q("cit")):
        b = c.find(q("bibl"))
        if b is None or (b.get("n") or "").startswith("shak"):
            continue
        for a in b.iter(q("author")):
            nm = (a.get("corresp") or "").lstrip("#") or "".join(a.itertext()).strip().lower()
            if nm and nm not in names:
                names.append(nm)
        quote = c.find(q("quote"))
        qt = "".join(quote.itertext()) if quote is not None else ""
        if "[" in qt:
            if "bracket-in-commentator-quote" not in r.cues:
                r.cues.append("bracket-in-commentator-quote")
            if re.search(r"\[\s*Note\b", qt):
                r.cues.append("bracketed-note-in-quote")
    if names:
        r.cues.append("commentators:" + ",".join(names))
    # The 1904 adapter inserts "(close, Cambridge)" where the Cambridge text differs from Dyce's
    if re.search(r"\bCambridge\b", text):
        r.cues.append("cambridge-reading")

    distinct = sorted({l.key() for l in locs}, key=str)
    after_orth = rest_all.strip()
    first_words = after_orth.split()[:7]

    if not locs:
        if SEE.search(" ".join(first_words)) or after_orth[:1] in ("—", "–") and SEE.search(after_orth[:60]):
            r.cls = "cross-reference"
            r.cues.append("see-at-start")
            n_before = len(after_orth[:after_orth.find("See")].split()) if "See" in after_orth else 0
            if n_before:
                r.cues.append(f"words-before-see:{n_before}")
            r.status = "no-lemma"
            return r
        if shak_bibls:
            r.cues.append("shak-bibl-unreadable")
            r.status = "no-location"
        else:
            r.cues.append("no-shakespeare-location")
            r.status = "no-location"
        if r.n_cit_editor:
            r.cues.append("editor-citation-only")
        r.cls = "unclear"
        r.lemma = hw
        return r

    first = locs[0]
    r.cues.append(f"locations:{len(distinct)}")
    lead_raw = text[oend:first.start]
    # the bibl that holds the citation starts the citation: stop the lead there if it is earlier
    for a, b, k in flat.spans:
        if k == "bibl-shak" and a <= first.start < b + 1 and a > oend:
            lead_raw = text[oend:min(a, first.start)]
            break
    rest = lead_raw.strip()
    # span directly after the headword
    first_span = None
    for a, b, k in flat.spans:
        if k in ("quote", "ital") and a >= oend and text[oend:a].strip() in ("", "—", "–", "-", "—"):
            if a - oend < 4:
                first_span = text[a:b].strip()
                break
    # the quotation, for the gloss case: the quote span that closes the lead, else after last colon
    gloss_q = None
    for a, b, k in reversed(flat.spans):
        if k in ("quote", "ital") and a >= oend and b <= first.start and first.start - b < 12:
            gloss_q = text[a:b].strip()
            r.cues.append(f"quotation-from-{k}")
            break
    if gloss_q is None and ":" in rest:
        # a colon inside parentheses is part of a cited source, not the start of the quotation
        depth, cut = 0, -1
        for i, ch in enumerate(rest):
            depth += (ch == "(") - (ch == ")")
            if ch == ":" and depth <= 0:
                cut = i
        if cut >= 0:
            gloss_q = rest[cut + 1:].strip()
            if gloss_q:
                r.cues.append("quotation-after-colon")
    if gloss_q is not None and len(gloss_q.split()) < 1:
        gloss_q = None

    dash_at_start = bool(re.match(r"\s*(?:—|–|--|―|-)", rest))
    dash_in_lead = bool(DASH.search(rest))
    if dash_at_start:
        r.cues.append("dash-after-headword")
    elif dash_in_lead:
        r.cues.append("dash-in-lead")
    if first_span and DASH.search(first_span):
        r.cues.append("dash-in-first-span")
    if first_span and not dash_at_start:
        r.cues.append("span-after-headword")
    if ":" in rest:
        r.cues.append("colon-gloss")
    if not rest:
        r.cues.append("quote-directly-after-headword")

    # --- locate in the Globe -------------------------------------------------------------
    def lookup(loc: Loc) -> tuple[GlobeWork | None, str]:
        if loc.work not in globe.works():
            return None, "no-globe"
        gw = globe.work(loc.work)
        if gw is None:
            return None, "no-globe"
        return gw, ""

    gw, why = lookup(first)
    if gw is None:
        r.status = "no-globe"
        r.cues.append(f"no-globe-edition:{first.work}")
        r.lemma, r.rule = hw, "none"
        _finish_class(r, flat, locs, distinct, matched=False, hyp=None, hw=hw, first_span=first_span, dash_at_start=dash_at_start,
                      dash_in_lead=dash_in_lead)
        return r

    sec = (first.act, first.scene) if gw.kind == "play" else (first.act or 0, 0)
    if sec not in gw.sections:
        r.status = "not-found"
        r.cues.append("no-such-section-in-globe")
        r.lemma = hw
        _finish_class(r, flat, locs, distinct, matched=False, hyp=None, hw=hw, first_span=first_span, dash_at_start=dash_at_start,
                      dash_in_lead=dash_in_lead)
        return r

    units = gw.sections[sec]
    if first.line is None:
        win = units
        r.cues.append("scene-only-location")
    elif gw.kind in ("play", "sonnets", "pp"):
        win = [u for u in units if first.line - 2 <= u.n <= first.line + 2]
    else:
        win = [u for u in units if first.line - 2 <= u.n <= first.line + 2]
    if not win:
        r.cues.append("cited-line-absent-in-globe")

    cands = lemma_candidates(hw, rest, first_span, gloss_q)
    chosen: tuple[str, str, Match] | None = None
    for rule, lem in cands:
        m = match_text(lem, win)
        if m.status == "exact" or (m.status == "near" and chosen is None):
            if chosen is None or m.status == "exact":
                chosen = (rule, lem, m)
            if m.status == "exact":
                break
    scene_hit: tuple[str, str, Match] | None = None
    if chosen is None and first.line is not None:
        for rule, lem in cands:
            m = match_text(lem, units)
            if m.status in ("exact", "near"):
                scene_hit = (rule, lem, m)
                if m.status == "exact":
                    break

    def hypothesis(rule: str) -> str:
        return "gloss" if rule == "quotation" else "inverted" if "inverted" in rule else "run-on"

    matched = False
    if chosen:
        rule, lem, m = chosen
        r.rule, r.lemma, r.status, r.dist, r.globe_text = rule, lem, m.status, m.dist, m.text
        r.line_offset = (m.line - first.line) if (m.line is not None and first.line is not None) else None
        r.prose = next((u.prose for u in units if u.n == m.line), None) if gw.kind == "play" else None
        hyp, matched = hypothesis(rule), True
    elif scene_hit:
        rule, lem, m = scene_hit
        r.rule, r.lemma, r.status = rule, lem, "not-found"
        r.scene_status, r.dist, r.globe_text = m.status, m.dist, m.text
        r.line_offset = (m.line - first.line) if m.line is not None else None
        r.prose = next((u.prose for u in units if u.n == m.line), None) if gw.kind == "play" else None
        r.cues.append(f"found-in-scene-{m.status}:offset{r.line_offset:+d}" if r.line_offset is not None else "found-in-scene")
        hyp, matched = hypothesis(rule), True
    else:
        # nothing matched: the primary reading is the one the cues point to
        if dash_at_start or dash_in_lead or (first_span and DASH.search(first_span)):
            pick = next((c for c in cands if c[0].endswith("inverted")), None)
            hyp = "inverted"
        elif not rest:
            pick = next((c for c in cands if c[0].endswith("run-on")), None)
            hyp = "run-on"
        elif gloss_q:
            pick = next((c for c in cands if c[0] == "quotation"), None)
            hyp = "gloss"
        else:
            pick = None
            hyp = "gloss"
        if pick and hyp != "gloss":
            r.rule, r.lemma = pick
            r.status = "not-found"
            r.dist = match_text(pick[1], win).dist
        else:
            # a word-gloss: the lemma is the headword. If a quotation was taken and is not in the
            # scene, it was probably a gloss or an editor's words tagged as <quote>; check the headword.
            if pick:
                r.cues.append("quotation-not-in-scene")
            else:
                r.cues.append("no-quotation-to-test")
            r.rule, r.lemma = "headword", hw
            hm = headword_check(hw, win)
            if hm.status != "not-found":
                r.status, r.dist, r.globe_text = hm.status, hm.dist, hm.text
                r.cues.append("headword-at-cited-line")
            else:
                hs = headword_check(hw, units) if first.line is not None else Match("not-found")
                r.status = "not-found"
                if hs.status != "not-found":
                    r.scene_status, r.globe_text = hs.status, hs.text
                    r.line_offset = (hs.line - first.line) if hs.line is not None else None
                    r.cues.append("headword-in-scene-only")
    _finish_class(r, flat, locs, distinct, matched=matched, hyp=hyp, hw=hw, first_span=first_span, dash_at_start=dash_at_start,
                  dash_in_lead=dash_in_lead)
    return r


def _finish_class(r: Result, flat: Flat, locs, distinct, *, matched: bool, hyp: str | None, hw: str, first_span, dash_at_start, dash_in_lead) -> None:
    inverted_or_runon = hyp in ("inverted", "run-on")
    shak_locs = len(distinct)
    if hyp == "run-on" and norm(r.lemma) == norm(hw):
        # the "run-on" reading added nothing to the headword: a bare headword and its citation(s)
        r.cues.append("bare-headword")
        inverted_or_runon = False
        hyp = "gloss"
    if inverted_or_runon:
        if not matched and r.rule in ("headword", "none"):
            r.cls = "unclear"
            r.cues.append("dash-but-no-reading-matched")
        elif shak_locs >= 2:
            r.cls = "phrase-gloss"
        elif matched:
            r.cls = "passage-note"
        else:
            r.cls = "unclear"
            r.cues.append("inverted-single-location-not-found")
    elif hyp == "gloss" or hyp is None:
        r.cls = "word-gloss"
        if not matched and r.status in ("not-found", "no-lemma", "no-globe") and (dash_at_start or dash_in_lead):
            r.cls = "unclear"
            r.cues.append("dash-but-no-reading-matched")
    r.cues.insert(0, f"hypothesis:{hyp}")


def analyze(dyce: Path, shakespeare_dir: Path) -> list[Result]:
    """Every entryFree of the Dyce glossary, classified and checked against the Globe."""
    tree = etree.parse(str(dyce), PARSER)
    globe = Globe(shakespeare_dir)
    page = ""
    results: list[Result] = []
    entries = set(tree.iter(q("entryFree")))
    for el in tree.getroot().iter(q("pb"), q("entryFree")):
        if el.tag == q("pb"):
            if el not in {pb for e in () for pb in e}:
                inside = any(a in entries for a in el.iterancestors())
                if not inside:
                    page = el.get("n")
            continue
        # the page the entry starts on is the last pb before it
        start_page = page
        results.append(classify_entry(el, globe, start_page))
        pbs = [pb.get("n") for pb in el.iter(q("pb"))]
        if pbs:
            page = pbs[-1]
    return results
