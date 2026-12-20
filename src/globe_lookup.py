"""Look up Globe text by work, act, scene and line, straight from the published Globe TEI.

Reusable by anything that checks a printed Shakespeare citation against the Globe
(``dyce_headwords``; the planned Dyce citation verification).

Plays: unit 0 is whatever precedes the scene's first line (heading, stage directions);
then the text from each ``milestone[@unit='line'][@ed='Globe']`` to the next one,
within the scene it sits in. Poems: the text of each ``l[@n]``; sonnets are keyed by
poem number. Notes are excluded. Files are parsed without DTD loading.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from lxml import etree

TEI = "http://www.tei-c.org/ns/1.0"
XML_PARSER = etree.XMLParser(load_dtd=False, resolve_entities=False, no_network=True)
POEMS_FLAT = {"ven", "luc", "pp", "lc", "pht"}


def _q(tag: str) -> str:
    return f"{{{TEI}}}{tag}"


def _int(n: str | None) -> int | None:
    m = re.match(r"\d+", n or "")
    return int(m.group()) if m else None


@dataclass
class Unit:
    """One run of text beginning at a Globe line number."""
    n: int
    label: str
    text: str
    prose: bool = False        # the line milestone sits in a <p>, not an <l>


@dataclass
class GlobeWork:
    work: str
    path: Path
    kind: str                                  # 'play' | 'sonnets' | 'pp' | 'poem'
    # play: (act, scene) -> [Unit]; sonnets: (poem, 0) -> [Unit]; poem: (0, 0) -> [Unit]
    sections: dict[tuple[int, int], list[Unit]] = field(default_factory=dict)

    def has(self, act: int, scene: int) -> bool:
        return (act, scene) in self.sections

    def window(self, act: int, scene: int, line: int, before: int = 2, after: int = 2) -> tuple[str, list[Unit]]:
        """Text of the lines n in [line-before, line+after] of that section, in order."""
        units = [u for u in self.sections.get((act, scene), []) if line - before <= u.n <= line + after]
        return " ".join(u.text for u in units), units


def _text_runs(root: etree._Element, is_start) -> list[tuple[str, str]]:
    """Walk root in document order; start a new run at each element where is_start(el) is a label."""
    runs: list[tuple[str, list[str]]] = []
    cur: list[str] | None = None

    def add(s: str | None) -> None:
        if s and cur is not None:
            cur.append(s)

    def walk(el: etree._Element) -> None:
        nonlocal cur
        lab = is_start(el)
        if lab is not None:
            cur = []
            runs.append((lab, cur))
        if isinstance(el.tag, str) and el.tag == _q("note"):
            return
        add(el.text)
        for ch in el:
            walk(ch)
            add(ch.tail)

    walk(root)
    return [(lab, re.sub(r"\s+", " ", "".join(parts)).strip()) for lab, parts in runs]


def _load_play(path: Path, work: str) -> GlobeWork:
    tree = etree.parse(str(path), XML_PARSER)
    body = tree.find(f".//{_q('body')}")
    gw = GlobeWork(work, path, "play")
    for act in body.iter(_q("div")):
        if act.get("type") != "act":
            continue
        a = _int(act.get("n"))
        for scene in act.iter(_q("div")):
            if scene.get("type") != "scene":
                continue
            s = _int(scene.get("n"))
            def start(el):
                if el is scene:
                    return "0"     # the scene's opening: heading, setting, entrance direction
                if el.tag == _q("milestone") and el.get("unit") == "line" and el.get("ed") == "Globe":
                    return el.get("n")
                return None
            units = []
            marks = [m for m in scene.iter(_q("milestone")) if m.get("unit") == "line" and m.get("ed") == "Globe"]
            for k, (lab, text) in enumerate(_text_runs(scene, start)):
                n = _int(lab)
                if n is not None:
                    par = marks[k - 1].getparent() if 0 < k <= len(marks) else None
                    units.append(Unit(n, lab, text, prose=par is not None and par.tag == _q("p")))
            gw.sections[(a, s)] = units
    return gw


def _load_lines(path: Path, work: str, kind: str) -> GlobeWork:
    tree = etree.parse(str(path), XML_PARSER)
    body = tree.find(f".//{_q('body')}")
    gw = GlobeWork(work, path, kind)
    def lines(root):
        out = []
        for l in root.iter(_q("l")):
            n = _int(l.get("n"))
            if n is None:
                continue
            txt = re.sub(r"\s+", " ", "".join(
                t for t in l.itertext() if True)).strip()
            out.append(Unit(n, l.get("n"), txt))
        return out
    if kind == "sonnets":
        for d in body.iter(_q("div")):
            if d.get("type") == "poem":
                gw.sections[(_int(d.get("n")), 0)] = lines(d)
    elif work == "pp":
        # Dyce cites The Passionate Pilgrim by poem (roman) and line within the poem;
        # the Globe file numbers its lines continuously, so count within each poem.
        for i, d in enumerate((d for d in body.iter(_q("div")) if d.get("type") == "poem"), 1):
            gw.sections[(i, 0)] = [Unit(k, str(k), u.text) for k, u in enumerate(lines(d), 1)]
    else:
        gw.sections[(0, 0)] = lines(body)
    return gw


class Globe:
    """Lazy per-work index over data/shakespeare/*/shakespeare.*.globe.xml."""

    def __init__(self, shakespeare_dir: Path):
        self.dir = Path(shakespeare_dir)
        self._cache: dict[str, GlobeWork | None] = {}

    def works(self) -> list[str]:
        return sorted(p.name for p in self.dir.iterdir() if (p / f"shakespeare.{p.name}.globe.xml").exists())

    def work(self, code: str) -> GlobeWork | None:
        if code not in self._cache:
            p = self.dir / code / f"shakespeare.{code}.globe.xml"
            if not p.exists():
                self._cache[code] = None
            elif code == "son":
                self._cache[code] = _load_lines(p, code, "sonnets")
            elif code == "pp":
                self._cache[code] = _load_lines(p, code, "pp")
            elif code in POEMS_FLAT:
                self._cache[code] = _load_lines(p, code, "poem")
            else:
                self._cache[code] = _load_play(p, code)
        return self._cache[code]
