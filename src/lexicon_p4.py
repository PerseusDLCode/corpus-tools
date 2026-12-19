"""Regenerate a Perseus lexicon/glossary from its TEI P4 source.

One converter for lexica in general (``#process/regenerate-from-p4`` in
canonical-engLit's doc/forum.org); Dyce is the pilot, Onions will reuse it.

The P4 is parsed *without* its DTD: the DOCTYPE is removed and every entity
is resolved here, from the Perseus DTD's own definitions (header entities
such as ``&responsibility;``) or the HTML5/ISO character table, and an entity
found in neither is an error.  Every attribute and element is handled by an
explicit rule; anything not covered raises, so nothing is dropped silently.

Words are checked independently of the conversion: the output is re-parsed
and compared, after whitespace normalisation, with the text of the P4 taken
straight from its raw markup (regexp tag-stripping, not the tree the
converter walked).
"""

from __future__ import annotations

import hashlib
import html
import html.entities
import re
import subprocess
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

TEI_NS = "http://www.tei-c.org/ns/1.0"
XML_NS = "http://www.w3.org/XML/1998/namespace"
XML_ID = f"{{{XML_NS}}}id"
XML_BASE = f"{{{XML_NS}}}base"
SCHEMA_PI = (
    'href="https://raw.githubusercontent.com/PerseusDLCode/perseus-schemas/'
    'main/perseus_lexical.rng" schematypens="http://relaxng.org/ns/structure/1.0"'
)

_NAME_START = (
    "A-Za-z_\u00C0-\u00D6\u00D8-\u00F6\u00F8-\u02FF\u0370-\u037D\u037F-\u1FFF"
    "\u200C-\u200D\u2070-\u218F\u2C00-\u2FEF\u3001-\uD7FF\uF900-\uFDCF"
    "\uFDF0-\uFFFD\U00010000-\U000EFFFF"
)
_NAME_CHAR = _NAME_START + "\\-.0-9\u00B7\u0300-\u036F\u203F-\u2040"
NCNAME_RE = re.compile(f"[{_NAME_START}][{_NAME_CHAR}]*")

# P4 language ids (header langUsage) -> ISO 639-3
LANGUAGE_IDENT = {
    "en": "eng", "la": "lat", "greek": "grc", "de": "deu",
    "fr": "fra", "it": "ita", "anglosaxon": "ang",
}

XML_PREDEFINED = {"amp", "lt", "gt", "quot", "apos"}


class ConversionError(ValueError):
    """The P4 has something this converter has no rule for."""


def q(name: str) -> str:
    return f"{{{TEI_NS}}}{name}"


def norm(s: str) -> str:
    return " ".join(s.split())


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


# ---------------------------------------------------------------- entities


def read_dtd_entities(dtd_paths: list[Path]) -> dict[str, str]:
    """General entities declared with a literal replacement text."""
    out: dict[str, str] = {}
    pat = re.compile(r"""<!ENTITY\s+([^\s%][^\s]*)\s+(?:"([^"]*)"|'([^']*)')\s*>""")
    for path in dtd_paths:
        text = re.sub(r"<!--.*?-->", "", path.read_text(encoding="utf-8", errors="replace"), flags=re.S)
        for m in pat.finditer(text):
            out[m.group(1)] = m.group(2) if m.group(2) is not None else m.group(3)
    return out


def resolve_entities(raw: str, dtd_paths: list[Path]) -> tuple[str, Counter[str], dict[str, str]]:
    """Drop the DOCTYPE, expand every entity reference.

    Returns (text, counts by entity name, {name: where it was defined}).
    """
    text = re.sub(r"<!DOCTYPE[^\[>]*(\[.*?\])?\s*>", "", raw, count=1, flags=re.S)
    dtd = read_dtd_entities(dtd_paths)
    used: Counter[str] = Counter()
    source: dict[str, str] = {}

    def sub(m: re.Match[str]) -> str:
        name = m.group(1)
        if name.startswith("#") or name in XML_PREDEFINED:
            return m.group(0)
        used[name] += 1
        if name in dtd:
            source[name] = "Perseus DTD"
            return dtd[name]
        ch = html.entities.html5.get(name + ";")
        if ch is None:
            raise ConversionError(f"unknown entity &{name};")
        source[name] = "character table"
        return ch

    return re.sub(r"&([#A-Za-z][A-Za-z0-9._#-]*);", sub, text), used, source


def space_regs(resolved: str) -> tuple[str, int]:
    """A P4 <reg orig="etc.,"/> sometimes follows its text with no space
    (``Time,</hi><reg orig="etc.,"/>``), which would print as ``Time,etc.,``.
    Put a space at the front of such an @orig. Rule: the character before the
    <reg> (markup skipped when it touches the <reg>) is not whitespace or an
    opening bracket or quote, and @orig starts with a letter or digit."""
    n = 0

    def sub(m: re.Match[str]) -> str:
        nonlocal n
        orig = m.group(1)
        prev = re.sub(r"(?:<[^<>]*>)+\Z", "", resolved[: m.start()])[-1:]
        if prev and not prev.isspace() and prev not in "([{\u201c\u2018" and orig[:1].isalnum():
            n += 1
            return f'<reg orig=" {orig}"/>'
        return m.group(0)

    return re.sub(r'<reg\s+orig="([^"]*)"\s*/>', sub, resolved), n


HEADWORD_NO_SPACE_BEFORE = ",.;:!?)]"


def space_headwords(resolved: str) -> tuple[str, list[str]]:
    """The P4 runs the definition onto the headword (``<orth>abate</orth>to lower``).
    Insert one space after </orth> unless the next character (markup skipped)
    is whitespace or closing punctuation. Returns (text, keys of the entries
    that got a space)."""
    out: list[str] = []
    keys: list[str] = []
    pos = 0
    for m in re.finditer(r"</orth>", resolved):
        nxt = re.compile(r"(?:<[^<>]*>)*").match(resolved, m.end())
        c = resolved[nxt.end(): nxt.end() + 1]
        if c and not c.isspace() and c not in HEADWORD_NO_SPACE_BEFORE:
            out.append(resolved[pos: m.end()] + " ")
            pos = m.end()
            start = resolved.rfind("<entryFree", 0, m.start())
            km = re.compile(r'\bkey="([^"]*)"').search(resolved, start, resolved.index(">", start))
            keys.append(html.unescape(km.group(1)) if km else "?")
    out.append(resolved[pos:])
    return "".join(out), keys


def parse(text: str) -> etree._Element:
    parser = etree.XMLParser(load_dtd=False, resolve_entities=False, no_network=True, remove_comments=False)
    return etree.fromstring(text.encode("utf-8"), parser)


# ------------------------------------------------------------- conversion

# element -> {attribute: disposition}. 'keep' copies; 'drop' discards (and is
# counted); anything missing raises. entryFree and div are special-cased.
ATTR_RULES: dict[str, dict[str, str]] = {
    "orth": {"id": "drop", "opt": "drop", "extent": "drop"},
    "bibl": {"n": "bibl-n"},
    "pb": {"n": "part.page"},
    "hi": {"rend": "keep"},
    "div1": {"type": "keep", "n": "keep", "org": "drop", "sample": "drop"},
    "entryFree": {"n": "drop", "opt": "drop", "type": "drop", "key": "special"},
    "reg": {"orig": "special"},
    "foreign": {"lang": "xml:lang"},
}
PLAIN = {"quote", "cit", "mentioned", "title", "lb", "gap", "head", "p"}
# A bibl whose @n is an editor's surname in capitals (JOHNSON) is an attribution,
# not a reference: the surname(s) in its text become <author corresp="#johnson">
# and the @n is dropped. The surnames are the distinct such @n values of the P4.
NAME_N_RE = re.compile(r"[A-Z]+")

# A bibl with no @n that cites a work by its author's possessive ("Nares's Gloss.",
# "Todd's Johnson's Dict.") gets that author's name wrapped in <author corresp>
# as well. The match is a capitalised word (or one of the listed full names)
# directly followed by 's or '; the 's stays outside the <author>. Matches that
# are not people are listed here (reviewed against every candidate in the Dyce P4).
POSSESSIVE_FULL_NAMES = ["Ulpian Fulwel", "John Davies", "John Heywood", "Thomas Heywood", "Mrs. Sheridan", "Du Cange"]
POSSESSIVE_NOT_AUTHORS = {
    "Winter": "The Winter's Tale",
    "Paul": "St. Paul's",
    "Calf": "Calf's-skin (a quoted headword)",
}
POSSESSIVE_RE = re.compile(
    r"(?<![\w.])(" + "|".join(re.escape(n) for n in POSSESSIVE_FULL_NAMES) + r"|[A-Z][a-z][\w\-]*)(?=['\u2019]s?\b)"
)


def name_slug(name: str) -> str:
    """Pointer target for a printed name: "Du Cange" -> "du-cange"."""
    n = re.sub(r"^Mrs\. ", "", name).lower()
    return re.sub(r"[^a-z0-9]+", "-", n).strip("-")


# Corrections to the P4's text, as (old, new, why); each old must occur once.
# These are the only places the output's words differ from the P4's.
RAW_FIXES: dict[str, list[tuple[str, str, str]]] = {
    "dyce": [
        ('after<bibl n="DOUCE">DOUCE)', 'after <bibl n="DOUCE">DOUCE)',
         "sere: the P4 runs 'after' into 'DOUCE'; the printed citation reads '(SINGER, after DOUCE)'"),
        ("Italian aimZZZe (", 'Italian <foreign lang="it">aim\u00e8</foreign> (',
         "ay: the P4's placeholder ZZZ stands for the accented letter; Cliff, 2026-12-19: <foreign xml:lang> aim\u00e8"),
    ],
}

RENAME = {"div1": "div", "div2": "div", "div3": "div"}

# P5 <cit> takes no loose text, but eight P4 <cit>s have some. Reviewed by hand
# (Cliff, 2026-12-19: "per-case table"); keyed by the entry's P4 @key, one
# action per run of loose text, in document order. Any other entry with loose
# text in a <cit> raises. Words and their order never change.
#   prev  -> append the run inside the element before it
#   next  -> prepend the run inside the element after it
#   split -> end the <cit> before the run and open a new <cit> after it
#   merge -> the element before, the run and the element after become one element
CIT_TEXT_FIXES: dict[str, list[str]] = {
    "carry1": ["prev"],     # ". . ." between two quotes: ends the first
    "giglets": ["prev"],    # ". . ." between two quotes: ends the first
    "marry": ["prev"],      # "[?]." after the quote
    "month's": ["prev"],    # "[?]." after the quote
    "depose1": ["next", "prev"],  # "(" and ")" around the bibl: inside it
    "sere": ["merge"],      # "(SINGER", ", after", "DOUCE)": one bibl, two authors
    "cock4": ["split"],     # "probably referring to the" between two quotes
    "dup": ["split"],       # "which is explained" between two quotes
}


@dataclass
class Stats:
    attr_dispositions: Counter[tuple[str, str, str]] = field(default_factory=Counter)
    reg_expansions: list[tuple[str, str, str]] = field(default_factory=list)  # (entry key, parent, orig)
    regs_spaced: int = 0
    headword_space_keys: list[str] = field(default_factory=list)  # entries given a space after </orth>
    ids_from_key: int = 0
    ids_minted: list[tuple[str, str, str]] = field(default_factory=list)  # (key, xml:id, why)
    cit_fixes: list[tuple[str, str, str]] = field(default_factory=list)  # (entry key, action, loose text)
    names: Counter[str] = field(default_factory=Counter)  # surname -> <author> elements made
    poss_names: Counter[str] = field(default_factory=Counter)  # possessive name -> <author> elements made
    poss_bibls: int = 0
    poss_skipped: Counter[str] = field(default_factory=Counter)  # POSSESSIVE_NOT_AUTHORS matches
    name_bibls: int = 0
    raw_fixes: list[tuple[str, str]] = field(default_factory=list)  # (old, why)


def roman(n: int) -> str:
    out = ""
    for v, s in ((10, "X"), (9, "IX"), (5, "V"), (4, "IV"), (1, "I")):
        while n >= v:
            out, n = out + s, n - v
    return out


def _add_text(el: etree._Element, s: str | None) -> None:
    if not s:
        return
    if len(el):
        el[-1].tail = (el[-1].tail or "") + s
    else:
        el.text = (el.text or "") + s


class Converter:
    def __init__(self, entry_ids: dict[etree._Element, tuple[str, str, str]], names: set[str] | None = None):
        self.entry_ids = entry_ids  # P4 entryFree -> (n, xml:id, why)
        self.name_re = re.compile(r"\b(" + "|".join(sorted(names or (), key=len, reverse=True)) + r")\b") if names else None
        self.stats = Stats()
        self.entry_key = ""
        self.part = 0  # 1-based number of the P4 <text> being converted; 0 when the P4 has only one

    def conv(self, src: etree._Element, parent_tag: str = "") -> list[etree._Element]:
        new = self._conv(src, parent_tag)
        return self._fix_cit(new) if new.tag == q("cit") else [new]

    def _fix_cit(self, cit: etree._Element) -> list[etree._Element]:
        """Place the loose text of a <cit> as CIT_TEXT_FIXES says."""
        runs = [(c, c.tail) for c in cit if (c.tail or "").strip()]
        if (cit.text or "").strip():
            raise ConversionError(f"text before the first child of a <cit> in entry {self.entry_key!r}")
        if not runs:
            return [cit]
        actions = list(CIT_TEXT_FIXES.get(self.entry_key, []))
        if len(actions) != len(runs):
            raise ConversionError(
                f"<cit> in entry {self.entry_key!r} has {len(runs)} run(s) of loose text "
                f"{[t for _, t in runs]!r}; CIT_TEXT_FIXES has {actions!r}"
            )
        out = [cit]
        for (child, text), how in zip(runs, actions):
            self.stats.cit_fixes.append((self.entry_key, how, norm(text)))
            if how == "prev":
                child.tail = None
                _add_text(child, text)
            elif how == "next":
                child.tail = None
                nxt = child.getnext()
                nxt.text = text + (nxt.text or "")
            elif how == "merge":
                nxt = child.getnext()
                child.tail = None
                _add_text(child, text)
                _add_text(child, nxt.text)
                for c in list(nxt):
                    child.append(c)
                child.tail = nxt.tail
                cit.remove(nxt)
            elif how == "split":
                new_cit = etree.Element(q("cit"))
                new_cit.text = " "
                for later in list(child.itersiblings()):
                    new_cit.append(later)
                # child.tail (the loose text) now sits between the two cits
                tail, child.tail = text, None
                cit.tail = tail
                cit_idx = out.index(cit)
                out.insert(cit_idx + 1, new_cit)
                cit = new_cit
            else:
                raise ConversionError(f"unknown cit fix {how!r}")
        return out

    def _conv(self, src: etree._Element, parent_tag: str = "") -> etree._Element:
        tag = src.tag
        if not isinstance(tag, str):
            raise ConversionError(f"unexpected node {src!r}")
        if tag not in ATTR_RULES and tag not in PLAIN:
            raise ConversionError(f"no rule for element <{tag}>")
        new = etree.Element(q(RENAME.get(tag, tag)))
        rules = ATTR_RULES.get(tag, {})
        name_bibl = False
        for name, val in src.attrib.items():
            how = rules.get(name)
            if how is None:
                raise ConversionError(f"no rule for @{name} on <{tag}>")
            if how != "bibl-n":
                self.stats.attr_dispositions[(tag, name, how)] += 1
            if how == "keep":
                new.set(name, val)
            elif how == "part.page":
                new.set(name, f"{self.part}.{val}" if self.part else val)
            elif how == "bibl-n":
                if NAME_N_RE.fullmatch(val):
                    self.stats.attr_dispositions[(tag, name, "name")] += 1
                    name_bibl = True
                else:
                    self.stats.attr_dispositions[(tag, name, "keep")] += 1
                    new.set(name, val)
                continue
            elif how == "xml:lang":
                if val not in LANGUAGE_IDENT:
                    raise ConversionError(f"unknown language id {val!r} on <{tag}>")
                new.set(f"{{{XML_NS}}}lang", LANGUAGE_IDENT[val])
            elif tag == "entryFree" and name == "key":
                n_val, xml_id, why = self.entry_ids[src]
                new.set("n", n_val)
                new.set(XML_ID, xml_id)
                self.entry_key = n_val
                if why:
                    self.stats.ids_minted.append((n_val, xml_id, why))
                else:
                    self.stats.ids_from_key += 1
            elif how == "drop" and tag == "entryFree" and name == "type" and val != "main":
                raise ConversionError(f"entryFree/@type={val!r}, expected 'main'")
        if tag == "entryFree" and src.get("key") is None:
            raise ConversionError("entryFree without @key")
        _add_text(new, src.text)
        for child in src:
            if child.tag == "reg":
                orig = child.get("orig")
                if orig is None or len(child) or (child.text or "").strip():
                    raise ConversionError("<reg> with content or without @orig")
                self.stats.attr_dispositions[("reg", "orig", "text")] += 1
                self.stats.reg_expansions.append((self.entry_key, tag, orig))
                _add_text(new, orig)
                _add_text(new, child.tail)
                continue
            made = self.conv(child, tag)
            for el in made:
                new.append(el)
            made[-1].tail = child.tail
        if tag == "bibl":
            if name_bibl and self.name_re is not None:
                if self._wrap_names(new, self.name_re, self.stats.names):
                    self.stats.name_bibls += 1
            elif "n" not in new.attrib and self._wrap_names(new, POSSESSIVE_RE, self.stats.poss_names):
                self.stats.poss_bibls += 1
        return new

    def _wrap_names(self, bibl: etree._Element, rx: re.Pattern[str], counter: Counter[str]) -> bool:
        """Wrap each match of rx (group 1 = the name) in the bibl's own text
        and the tails of its children in <author corresp="#slug">."""
        skip = POSSESSIVE_NOT_AUTHORS if rx is POSSESSIVE_RE else {}

        def authors(text: str | None) -> tuple[str | None, list[etree._Element]]:
            if not text:
                return text, []
            out: list[etree._Element] = []
            pos, lead = 0, ""
            for m in rx.finditer(text):
                name = m.group(1)
                if name in skip:
                    self.stats.poss_skipped[name] += 1
                    continue
                if not out:
                    lead = text[: m.start(1)]
                else:
                    out[-1].tail = text[pos : m.start(1)]
                a = etree.Element(q("author"), corresp="#" + name_slug(name))
                a.text = name
                counter[name] += 1
                out.append(a)
                pos = m.end(1)
            if out:
                out[-1].tail = text[pos:]
                return lead, out
            return text, []

        done = False
        lead, auths = authors(bibl.text)
        if auths:
            bibl.text = lead or None
            for i, a in enumerate(auths):
                bibl.insert(i, a)
            done = True
        for child in [c for c in bibl if c.tag != q("author")]:
            lead, auths = authors(child.tail)
            if not auths:
                continue
            done = True
            child.tail = lead or None
            prev = child
            for a in auths:
                prev.addnext(a)
                prev = a
        return done


def derive_id(key: str) -> str:
    """An XML name made from a P4 @key: whitespace becomes a hyphen, characters
    an XML name cannot hold are dropped, runs of hyphens collapse, and leading
    and trailing hyphens go ("abortive pride" -> "abortive-pride",
    "accomplish'd" -> "accomplishd", "adversity!" -> "adversity")."""
    s = re.sub(r"\s+", "-", key)
    s = "".join(c for c in s if re.fullmatch(f"[{_NAME_CHAR}]", c))
    return re.sub(r"-{2,}", "-", s).strip("-")


def assign_entry_ids(entries: list[etree._Element]) -> dict[etree._Element, tuple[str, str, str]]:
    """P4 @key -> (@n, @xml:id, why-derived-or-empty).

    The key is the @xml:id when it is a valid XML name and the first entry to
    hold it. Otherwise the id is derive_id(key), and a clash with an id already
    given gets -2, -3, ... in document order. A derived id may not equal any
    entry's key. orth/@id plays no part.
    """
    keys = [e.get("key") or "" for e in entries]
    all_keys = set(keys)
    taken: set[str] = set()
    out: dict[etree._Element, tuple[str, str, str]] = {}
    for e, key in zip(entries, keys):  # a valid key keeps its own name (first holder)
        if NCNAME_RE.fullmatch(key) and key not in taken:
            taken.add(key)
            out[e] = (key, key, "")
    for e, key in zip(entries, keys):
        if e in out:
            continue
        base = derive_id(key)
        if not NCNAME_RE.fullmatch(base):
            raise ConversionError(f"entry {key!r}: no valid XML name can be derived (got {base!r})")
        cand, n = base, 1
        while cand in taken or (cand in all_keys and cand != key):
            n += 1
            cand = f"{base}-{n}"
        taken.add(cand)
        out[e] = (key, cand, "duplicate key, numbered" if NCNAME_RE.fullmatch(key) else
                  "derived from key" + (", numbered" if n > 1 else ""))
    return out


# ------------------------------------------------------------------ header


def _copy(src: etree._Element) -> etree._Element:
    """Namespace-only copy of a header fragment; attributes are an error."""
    if src.attrib:
        raise ConversionError(f"header <{src.tag}> has attributes {dict(src.attrib)}")
    new = etree.Element(q(src.tag))
    new.text = src.text
    for c in src:
        new.append(_copy(c))
        new[-1].tail = c.tail
    return new


def _ser(el: etree._Element) -> str:
    return etree.tostring(el, encoding="unicode", with_tail=False).replace(f' xmlns="{TEI_NS}"', "")


def _ind(el: etree._Element, level: int) -> None:
    """Pretty-print header-only elements (element content only)."""
    pad = "\n" + "  " * level
    if len(el):
        if not (el.text and el.text.strip()):
            el.text = pad + "  "
        for c in el:
            _ind(c, level + 1)
            c.tail = pad + "  "
        el[-1].tail = pad


def _p4_date(s: str) -> str | None:
    m = re.fullmatch(r"(\d\d)-([A-Z][a-z]{2})-(\d\d)", s.strip())
    if not m:
        return None
    mon = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split().index(m.group(2)) + 1
    yy = int(m.group(3))
    return f"{2000 + yy if yy < 50 else 1900 + yy}-{mon:02d}-{int(m.group(1)):02d}"


def build_header(p4: etree._Element, *, filename: str, stamp: str, structure_note: str | None) -> etree._Element:
    h = p4.find("teiHeader")
    assert h is not None
    fd = h.find("fileDesc")
    title_stmt = _copy(fd.find("titleStmt"))
    pub = _copy(fd.find("publicationStmt"))
    etree.SubElement(pub, q("idno"), type="filename").text = filename
    src_desc = etree.Element(q("sourceDesc"))
    for c in fd.find("sourceDesc"):
        src_desc.append(_copy(c))
    if structure_note and len(src_desc):
        etree.SubElement(src_desc[0], q("note"), type="structure").text = structure_note

    file_desc = etree.Element(q("fileDesc"))
    file_desc.extend([title_stmt, pub, src_desc])

    enc = etree.Element(q("encodingDesc"))
    edecl = etree.SubElement(enc, q("editorialDecl"))
    for corr in h.iterfind("encodingDesc/editorialDecl/correction"):
        c = etree.SubElement(edecl, q("correction"))
        for k, v in corr.attrib.items():
            c.set(k, v)
        for p in corr:
            c.append(_copy(p))
            c[-1].tail = None
    refs = etree.SubElement(enc, q("refsDecl"), n="CTS")
    refs.set(XML_ID, "CTS")
    cs0 = etree.SubElement(refs, q("citeStructure"), match="/TEI/text/body", use="@xml:base")
    cs1 = etree.SubElement(cs0, q("citeStructure"), unit="alpha", match=".//div[@type='alpha']", use="@n", delim=":")
    etree.SubElement(cs1, q("citeStructure"), unit="entry", match=".//entryFree", use="@xml:id", delim=".")

    prof = etree.Element(q("profileDesc"))
    lu = etree.SubElement(prof, q("langUsage"))
    for lang in h.iterfind("profileDesc/langUsage/language"):
        lid = lang.get("id")
        if lid not in LANGUAGE_IDENT:
            raise ConversionError(f"unknown language id {lid!r}")
        etree.SubElement(lu, q("language"), ident=LANGUAGE_IDENT[lid]).text = lang.text

    rev = etree.Element(q("revisionDesc"))
    for ch in h.iterfind("revisionDesc/change"):
        date = (ch.findtext("date") or "").strip()
        who = norm(" ".join(f"{n.text} ({r.text})" for n, r in
                            ((rs.find("name"), rs.find("resp")) for rs in ch.iterfind("respStmt"))))
        log = "".join(it.text or "" for it in ch.iterfind("item"))
        when = _p4_date(date)
        c = etree.SubElement(rev, q("change"))
        if when:
            c.set("when", when)
        c.text = f"Perseus P4 revision: {date} {who}. Revision log carried over from the P4 header:\n" + log.rstrip() + "\n"
    c = etree.SubElement(rev, q("change"))
    c.text = stamp

    header = etree.Element(q("teiHeader"))
    header.set(f"{{{XML_NS}}}lang", "eng")
    header.extend([file_desc, enc, prof, rev])
    _ind(header, 1)
    return header


# --------------------------------------------------------------- the whole


@dataclass
class Result:
    xml: bytes
    entities: Counter[str]
    entity_source: dict[str, str]
    stats: Stats
    resolved: str
    n_entries: int


def _build_body(p4: etree._Element, conv: Converter, urn: str) -> etree._Element:
    """One <body>: for each P4 <text> of a <group>, a part milestone, then the
    <pb> that opens its <div0>, then its alphabetic divisions as plain <div>."""
    body = etree.Element(q("body"))
    body.set(XML_BASE, urn)
    group = p4.find("text/group")
    texts = group.findall("text") if group is not None else [p4.find("text")]
    parts: list[etree._Element] = []
    for i, text in enumerate(texts, 1):
        if len(texts) > 1:
            conv.part = i
            ms = etree.Element(q("milestone"), unit="part", type="part", n=roman(i))
            parts.append(ms)
        for b in text.findall("body"):
            for div0 in b:
                if div0.tag != "div0":
                    raise ConversionError(f"<{div0.tag}> directly in <body>")
                extra = set(div0.attrib) - {"n", "type", "org", "sample"}
                if extra:
                    raise ConversionError(f"div0 attributes {extra}")
                for a in ("n", "type", "org", "sample"):
                    if a in div0.attrib:
                        conv.stats.attr_dispositions[("div0", a, "drop")] += 1
                for c in div0:
                    parts.extend(conv.conv(c))
    for el in parts:
        body.append(el)
    pbs = [pb.get("n") for pb in body.iter(q("pb"))]
    dup = sorted(n for n, c in Counter(pbs).items() if c > 1)
    if dup:
        raise ConversionError(f"<pb n> not unique: {dup[:10]}")
    # whitespace around the structural elements only; entry content is the P4's own
    body.text = "\n    "
    for el in body:
        el.tail = "\n    "
    body[-1].tail = "\n  "
    return body


def convert(
    p4_path: Path,
    dtd_paths: list[Path],
    *,
    urn: str,
    filename: str,
    stamp: str,
    structure_note: str | None = None,
    work: str | None = None,
) -> Result:
    resolved, used, source = resolve_entities(p4_path.read_text(encoding="utf-8"), dtd_paths)
    resolved, spaced = space_regs(resolved)
    raw_fixes = []
    for old, new_, why in RAW_FIXES[work] if work else []:
        if resolved.count(old) != 1:
            raise ConversionError(f"RAW_FIXES: {old!r} occurs {resolved.count(old)} times, expected 1")
        resolved = resolved.replace(old, new_)
        raw_fixes.append((old, why))
    resolved, headword_keys = space_headwords(resolved)
    p4 = parse(resolved)
    if p4.tag != "TEI.2":
        raise ConversionError(f"root is <{p4.tag}>, not TEI.2")
    entries = list(p4.iter("entryFree"))
    names = {b.get("n") for b in p4.iter("bibl") if NAME_N_RE.fullmatch(b.get("n") or "")}
    conv = Converter(assign_entry_ids(entries), names)
    conv.stats.raw_fixes = raw_fixes
    body = _build_body(p4, conv, urn)

    tei = etree.Element(q("TEI"), nsmap={None: TEI_NS})
    tei.text = "\n  "
    header = build_header(p4, filename=filename, stamp=stamp, structure_note=structure_note)
    header.tail = "\n  "
    text = etree.SubElement(tei, q("text"))
    text.set(f"{{{XML_NS}}}lang", "eng")
    text.text = "\n  "
    text.append(body)
    body.tail = "\n"
    text.tail = "\n"
    tei.insert(0, header)
    tree = etree.ElementTree(tei)
    tei.addprevious(etree.ProcessingInstruction("xml-model", SCHEMA_PI))
    xml = b'<?xml version="1.0" encoding="UTF-8"?>\n' + etree.tostring(tree, encoding="UTF-8", pretty_print=False)
    xml = xml.replace(b"?><TEI ", b"?>\n<TEI ", 1)
    conv.stats.regs_spaced = spaced
    conv.stats.headword_space_keys = headword_keys
    return Result(xml, used, source, conv.stats, resolved, len(entries))


# -------------------------------------------------------------- word check


def p4_texts_from_raw(resolved: str) -> tuple[list[str], str]:
    """(per-entry text, whole-text) of the P4 from its raw markup, with each
    <reg orig="X"/> read as X. No tree: regexps over the resolved string."""
    start = resolved.index("<group>")
    raw = resolved[start : resolved.index("</group>")]
    raw = re.sub(r'<reg\s+orig="([^"]*)"\s*/>', lambda m: m.group(1), raw)
    if re.search(r"<reg\b", raw):
        raise ConversionError("a <reg> the word check does not understand")

    def strip(s: str) -> str:
        s = re.sub(r"<[^>]*>", "", s)
        s = s.replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"').replace("&apos;", "'").replace("&amp;", "&")
        return norm(s)

    entries = [strip(m.group(1)) for m in re.finditer(r"<entryFree\b[^>]*>(.*?)</entryFree>", raw, flags=re.S)]
    return entries, strip(raw)


def p5_texts(tei: etree._Element) -> tuple[list[str], str]:
    ns = {"t": TEI_NS}
    body = tei.find(".//t:body", ns)
    entries = [norm("".join(e.itertext())) for e in body.iter(q("entryFree"))]
    return entries, norm("".join(body.itertext()))


def word_check(resolved: str, xml: bytes) -> list[str]:
    """Exceptions: empty when every entry and the whole body agree."""
    import difflib

    a_entries, a_all = p4_texts_from_raw(resolved)
    b_entries, b_all = p5_texts(etree.fromstring(xml))
    problems: list[str] = []
    if len(a_entries) != len(b_entries):
        problems.append(f"entry count: P4 {len(a_entries)}, output {len(b_entries)}")
    for i, (a, b) in enumerate(zip(a_entries, b_entries), 1):
        if a != b:
            sm = difflib.SequenceMatcher(None, a, b, autojunk=False)
            ops = [(t, a[i1:i2], b[j1:j2]) for t, i1, i2, j1, j2 in sm.get_opcodes() if t != "equal"]
            problems.append(f"entry #{i}: {ops[:3]}")
    if a_all != b_all:
        sm = difflib.SequenceMatcher(None, a_all, b_all, autojunk=False)
        ops = [(t, a_all[i1:i2], b_all[j1:j2]) for t, i1, i2, j1, j2 in sm.get_opcodes() if t != "equal"]
        problems.append(f"whole body differs: {ops[:5]}")
    return problems


# --------------------------------------------------------------- inventory


def inventory(root: etree._Element) -> tuple[Counter[str], Counter[str]]:
    """(element counts, 'element/@attr' counts) by local name, namespace ignored."""
    els: Counter[str] = Counter()
    attrs: Counter[str] = Counter()
    for e in root.iter():
        if not isinstance(e.tag, str):
            continue
        name = etree.QName(e).localname
        els[name] += 1
        for a in e.attrib:
            qa = etree.QName(a)
            attrs[f"{name}/@{'xml:' if qa.namespace == XML_NS else ''}{qa.localname}"] += 1
    return els, attrs


def git_stamp_info(repo: Path) -> tuple[str, str, bool]:
    """(short commit, commit date, dirty?) of the converter's repository."""
    def run(*a: str) -> str:
        return subprocess.run(["git", "-C", str(repo), *a], capture_output=True, text=True, check=True).stdout.strip()

    return run("rev-parse", "--short", "HEAD"), run("log", "-1", "--format=%cs"), bool(run("status", "--porcelain", "--", "src", "pyproject.toml"))
