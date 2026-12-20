from __future__ import annotations

from pathlib import Path

import pytest

import dyce_headwords as D
from globe_lookup import Globe

NS = 'xmlns="http://www.tei-c.org/ns/1.0"'


def globe_play(path: Path, work: str, scenes: dict[tuple[int, int], list[str]]) -> None:
    path.mkdir(parents=True)
    acts: dict[int, list[str]] = {}
    for (a, s), lines in scenes.items():
        body = "".join(f'<l><milestone unit="line" ed="Globe" n="{i}"/>{t}</l>' for i, t in enumerate(lines, 1))
        acts.setdefault(a, []).append(f'<div type="scene" n="{s}">{body}</div>')
    xml = "".join(f'<div type="act" n="{a}">{"".join(ss)}</div>' for a, ss in acts.items())
    (path / f"shakespeare.{work}.globe.xml").write_text(
        f'<TEI {NS}><text><body>{xml}</body></text></TEI>')


@pytest.fixture
def shakespeare(tmp_path: Path) -> Path:
    root = tmp_path / "shakespeare"
    filler = [f"filler line {i} of no account" for i in range(1, 60)]
    mm = list(filler)
    mm[41] = "To one that can my part in him advertise;"
    globe_play(root / "mm", "mm", {(1, 1): mm})
    wiv = list(filler)
    wiv[13] = "They may give the dozen white luces in their coat."
    wiv[18] = "The luce is the fresh fish; the salt fish is an old coat."
    globe_play(root / "wiv", "wiv", {(1, 1): wiv})
    h6 = list(filler)
    h6[5] = "Adonis' gardens That one day bloom'd and fruitful were the next,"
    globe_play(root / "1h6", "1h6", {(1, 6): h6})
    cor = list(filler)
    cor[9] = "As most abated captives to some nation"
    cor[40] = "A far lump of moss"
    globe_play(root / "cor", "cor", {(3, 3): cor})
    (root / "son").mkdir()
    (root / "son" / "shakespeare.son.globe.xml").write_text(
        f'<TEI {NS}><text><body><div type="poem" n="54"><l n="1">O, how much more</l><l n="5">The rose looks fair</l></div></body></text></TEI>')
    return root


def dyce(tmp_path: Path, entries: str) -> Path:
    p = tmp_path / "dyce.xml"
    p.write_text(f'<TEI {NS}><text><body><div><pb n="1.1"/>{entries}</div></body></text></TEI>')
    return p


def run(tmp_path, shakespeare, entries):
    return {r.id: r for r in D.analyze(dyce(tmp_path, entries), shakespeare)}


def test_locators():
    ls = D.find_locs("advertise — To one that can my part in him, MEASURE FOR MEASURE, i. 1. 42. and 2 HENRY IV., iii. 2. 7; SONNETS, liv. 5.; "
                     "VENUS AND ADONIS, 656")
    assert [l.label() for l in ls] == ["mm 1.1.42", "2h4 3.2.7", "son 54.5", "ven 656"]


def test_passage_note_inverted_with_dash_after_headword(tmp_path, shakespeare):
    r = run(tmp_path, shakespeare, '''<entryFree xml:id="advertise"><orth>advertise</orth> —<cit><quote>To one that can my part in him,</quote>
        <bibl n="shak. mm 1.1.42"> MEASURE FOR MEASURE, i. 1. 42.</bibl></cit>
        <cit><quote>To one who is himself</quote><bibl>(<author>MALONE</author>)</bibl></cit></entryFree>''')["advertise"]
    assert (r.cls, r.status, r.rule) == ("passage-note", "exact", "lead:inverted")
    assert r.lemma == "To one that can my part in him advertise"


def test_phrase_gloss_dash_in_running_text_and_two_locations(tmp_path, shakespeare):
    r = run(tmp_path, shakespeare, '''<entryFree xml:id="luces"><orth>luces</orth> <hi rend="ital">in their coat— They may give the dozen white,</hi> THE MERRY WIVES OF WINDSOR, i. 1. 14 ;
        <hi rend="ital">The luce is the fresh fish,</hi> THE MERRY WIVES OF WINDSOR, i. 1. 19.</entryFree>''')["luces"]
    assert r.lemma == "They may give the dozen white luces in their coat"
    assert (r.cls, r.status) == ("phrase-gloss", "exact")


def test_run_on_headword_is_part_of_the_quotation(tmp_path, shakespeare):
    r = run(tmp_path, shakespeare, '''<entryFree xml:id="Adonis"><orth>Adonis'</orth><cit>
        <quote>gardens That one day bloom'd and fruitful were the next,</quote><bibl n="shak. 1h6 1.6">1 HENRY VI., i. 6. 6.</bibl></cit></entryFree>''')["Adonis"]
    assert (r.cls, r.rule, r.status) == ("passage-note", "lead:run-on", "exact") or (r.cls, r.rule) == ("passage-note", "span:run-on")
    assert r.lemma.startswith("Adonis' gardens")


def test_word_gloss_checks_the_quotation_not_the_gloss(tmp_path, shakespeare):
    r = run(tmp_path, shakespeare, '''<entryFree xml:id="abate"><orth>abate</orth> to lower: <cit><quote>as most Abated captives,</quote>
        <bibl n="shak. cor 3.3">CORIOLANUS, iii. 3. 10.</bibl></cit></entryFree>''')["abate"]
    assert (r.cls, r.rule, r.status) == ("word-gloss", "quotation", "exact")


def test_line_numbering_drift_is_found_in_the_scene(tmp_path, shakespeare):
    r = run(tmp_path, shakespeare, '''<entryFree xml:id="lump"><orth>lump</orth> a mass: <cit><quote>A far lump of moss,</quote>
        <bibl n="shak. cor 3.3">CORIOLANUS, iii. 3. 5.</bibl></cit></entryFree>''')["lump"]
    assert r.status == "not-found" and r.scene_status == "exact" and r.line_offset == 36
    assert r.cls == "word-gloss"


def test_cross_reference_and_no_location(tmp_path, shakespeare):
    rs = run(tmp_path, shakespeare, '''<entryFree xml:id="amort."><orth>amort.</orth> See <mentioned>all amort.</mentioned></entryFree>
        <entryFree xml:id="odd"><orth>odd</orth> strange, queer.</entryFree>''')
    assert rs["amort."].cls == "cross-reference"
    assert (rs["odd"].cls, rs["odd"].status) == ("unclear", "no-location")


def test_no_globe_is_its_own_status(tmp_path, shakespeare):
    r = run(tmp_path, shakespeare, '''<entryFree xml:id="x"><orth>x</orth> a thing: <cit><quote>some x,</quote>
        <bibl n="shak. tnk 3.4.2">THE TWO NOBLE KINSMEN, iii. 4. 2.</bibl></cit></entryFree>''')["x"]
    assert r.status == "no-globe"


def test_page_ends_distinguish_a_straddle_from_a_trailing_pb(tmp_path, shakespeare):
    p = tmp_path / "d.xml"
    p.write_text(f'<TEI {NS}><text><body><pb n="1.1"/>'
                 '<entryFree xml:id="a"><orth>a</orth> one <pb n="1.2"/></entryFree>'              # trailing: ambiguous
                 '<entryFree xml:id="b"><orth>b</orth> two <pb n="1.3"/> and on the next page</entryFree>'  # straddle
                 '<entryFree xml:id="c"><orth>c</orth> three</entryFree></body></text></TEI>')
    rs = {r.id: r for r in D.analyze(p, shakespeare)}
    assert (rs["a"].page_start, rs["a"].page_end, rs["a"].page_end_max, rs["b"].page_start) == ("1.1", "1.1", "1.2", "1.2")
    assert (rs["b"].page_end, rs["b"].page_end_max, rs["c"].page_start) == ("1.3", "1.3", "1.3")


def test_match_text_exact_near_ellipsis():
    from globe_lookup import Unit
    units = [Unit(1, "1", "Knight dubbed with unhatch'd rapier, and on"), Unit(2, "2", "carpet consideration.")]
    assert D.match_text("Knight dubbed . . . on carpet consideration", units).status == "exact"
    assert D.match_text("knight dubbed with unhatcht rapier", units).status in ("exact", "near")
    assert D.match_text("a quite different thing entirely", units).status == "not-found"


def test_globe_lookup_sonnet_window(shakespeare):
    g = Globe(shakespeare)
    text, _ = g.work("son").window(54, 0, 5)
    assert "rose looks fair" in text


def test_bare_headword_is_a_word_gloss_not_a_phrase(tmp_path, shakespeare):
    rs = run(tmp_path, shakespeare, '''<entryFree xml:id="lump"><orth>lump</orth><cit><quote></quote>
        <bibl n="shak. cor 3.3">CORIOLANUS, iii. 3. 10.</bibl></cit>
        <cit><quote></quote><bibl n="shak. wiv 1.1">THE MERRY WIVES OF WINDSOR, i. 1. 14.</bibl></cit></entryFree>''')
    r = rs["lump"]
    assert r.cls == "word-gloss" and "bare-headword" in r.cues


def test_scene_opening_stage_direction_is_in_the_globe_index(tmp_path):
    root = tmp_path / "shakespeare"
    (root / "1h6").mkdir(parents=True)
    (root / "1h6" / "shakespeare.1h6.globe.xml").write_text(
        f'<TEI {NS}><text><body><div type="act" n="2"><div type="scene" n="5"><head>SCENE V</head>'
        '<stage type="entrance"> Enter MORTIMER, brought in a chair, and <lb/>Gaolers.</stage>'
        '<sp><speaker>Mor.</speaker><l><milestone unit="line" ed="Globe" n="1"/>Kind keepers of my weak decaying age,</l></sp>'
        '</div></div></body></text></TEI>')
    r = run(tmp_path, root, '''<entryFree xml:id="Mortimer1"><orth>Mortimer</orth><cit>
        <quote>brought in a chair, and Gaolers,—Enter,</quote><bibl n="shak. 1h6 2.5.1">1 HENRY VI., ii. 5. 1.</bibl></cit></entryFree>''')["Mortimer1"]
    assert r.lemma == "Enter Mortimer brought in a chair, and Gaolers"
    assert (r.cls, r.status) == ("passage-note", "exact")


def test_colon_inside_a_quoted_speech_before_the_dash(tmp_path):
    root = tmp_path / "shakespeare"
    globe_play(root / "1h4", "1h4", {(1, 3): [
        "He will, forsooth, have all my prisoners;",
        "Trembling even at the name of Mortimer. Wor.",
        "I cannot blame him: was not he proclaim'd",
        "By Richard that dead is the next of blood? North."]})
    r = run(tmp_path, root, '''<entryFree xml:id="Mortimer."><orth>Mortimer.</orth> Wor. <cit>
        <quote>I cannot blame him: was not he proclaim'd By Richard that dead is the next of blood?—Trembling even at the name of,</quote>
        <bibl n="shak. 1h4 1.3.2">1 HENRY IV., i. 3. 2.</bibl></cit>
        <cit><quote>Shakespeare owes to Holinshed his mistake [<hi rend="ital">Note.</hi> Malone and others have fallen into the same error] in supposing</quote>
        <bibl><author corresp="#courtenay">Courtenay</author>'s <title>Comment.</title> vol. i. p. 92.</bibl></cit></entryFree>''')["Mortimer."]
    assert r.lemma.startswith("Trembling even at the name of Mortimer Wor. I cannot blame him")
    assert (r.cls, r.status, r.rule) == ("passage-note", "exact", "lead:inverted-colon")
    assert {"commentators:courtenay", "bracket-in-commentator-quote", "bracketed-note-in-quote"} <= set(r.cues)


def test_a_colon_gloss_before_a_dash_is_not_taken_for_an_inversion(tmp_path, shakespeare):
    r = run(tmp_path, shakespeare, '''<entryFree xml:id="g"><orth>lump</orth> a mass: <cit><quote>A far lump of moss,</quote>
        <bibl n="shak. cor 3.3">CORIOLANUS, iii. 3. 41.</bibl></cit> — a gloss after a dash</entryFree>''')["g"]
    assert r.cls == "word-gloss"


def test_a_citation_inside_a_commentators_quotation_is_not_dyces(tmp_path, shakespeare):
    r = run(tmp_path, shakespeare, '''<entryFree xml:id="advertise"><orth>advertise</orth> —<cit><quote>To one that can my part in him,</quote>
        <bibl n="shak. mm 1.1.42"> MEASURE FOR MEASURE, i. 1. 42.</bibl></cit>
        <cit><quote>as in MEASURE FOR MEASURE, i. 1. 30, he says the like</quote><bibl>(<author corresp="#malone">MALONE</author>)</bibl></cit></entryFree>''')["advertise"]
    assert len({l.key() for l in r.locs}) == 1 and r.cls == "passage-note"
