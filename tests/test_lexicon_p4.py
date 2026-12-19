from __future__ import annotations

from pathlib import Path

import pytest
from lxml import etree

import lexicon_p4 as L

DTD = """<!ENTITY responsibility "<sponsor>Perseus</sponsor>">
<!ENTITY Perseus.publish "<publicationStmt><publisher>Tufts</publisher></publicationStmt>">
"""

P4 = """<!DOCTYPE TEI.2 PUBLIC "-//TEI P4//DTD Main DTD Driver File//EN" "x.dtd" [
<!ENTITY % PersDict PUBLIC "-//Perseus P4//DTD Perseus Dictionaries//EN" "y.dtd">
%PersDict;
]>
<TEI.2><teiHeader><fileDesc><titleStmt><title>T</title><author>A</author>&responsibility;</titleStmt>
&Perseus.publish;<sourceDesc><biblStruct><monogr><title>T</title></monogr></biblStruct></sourceDesc></fileDesc>
<profileDesc><langUsage><language id="en">English </language></langUsage></profileDesc>
<revisionDesc><change><date>01-Dec-00</date><respStmt><name>CEW</name><resp>ed.</resp></respStmt><item>log</item></change></revisionDesc>
</teiHeader>
<text><group>
<text n="1"><body><div0 n="1" type="glossary" org="uniform"><pb n="1"/>
<div1 n="A" type="alpha" org="uniform" sample="complete"><head><title>A</title></head>
<entryFree n="1" opt="n" type="main" key="a"><orth id="id1" opt="n">a</orth>one <quote>x</quote><reg orig="etc."/> <bibl n="shak. x 1.1">X. 1</bibl></entryFree>
<entryFree n="2" opt="n" type="main" key="ab&aelig;"><orth id="id2">ab</orth>two</entryFree>
<entryFree n="3" opt="n" type="main" key="it's"><orth id="id3">it</orth>three <cit><quote>q1</quote> which is explained <quote>q2</quote><bibl>B</bibl></cit></entryFree>
<entryFree n="7" opt="n" type="main" key="ed"><orth id="id7">e</orth>seven <cit><quote>q</quote> <bibl n="JOHNSON">(JOHNSON</bibl> and <bibl n="MALONE">MALONE)</bibl></cit></entryFree>
<entryFree n="8" opt="n" type="main" key="poss"><orth id="id8">p</orth>eight <cit><quote>q</quote> <bibl>(Nares's <title>Gloss.</title></bibl></cit> <bibl>Du Cange's <title>Gloss.</title> and The Winter's Tale</bibl></entryFree>
<entryFree n="4" opt="n" type="main" key="dup"><orth id="id4">d</orth>four</entryFree>
<entryFree n="5" opt="n" type="main" key="dup"><orth id="id5">d</orth>five</entryFree>
</div1></div0></body></text>
<text><body><div0 n="1" type="glossary"><pb n="1"/>
<div1 n="B" type="alpha"><head><title>B</title></head>
<entryFree n="6" opt="n" type="main" key="b"><orth id="id6">b</orth>six &mdash; end</entryFree>
</div1></div0></body></text>
</group></text></TEI.2>
"""


@pytest.fixture
def made(tmp_path: Path):
    dtd = tmp_path / "e.dtd"
    dtd.write_text(DTD)
    src = tmp_path / "p4.xml"
    src.write_text(P4)
    # the fixture's "which is explained" cit needs an entry in the fix table
    L.CIT_TEXT_FIXES["it's"] = ["split"]
    L.CIT_TEXT_FIXES["ed"] = ["merge"]
    try:
        yield L.convert(src, [dtd], urn="urn:cts:x:y.z", filename="y.xml", stamp="S")
    finally:
        del L.CIT_TEXT_FIXES["it's"], L.CIT_TEXT_FIXES["ed"]


def tei(res):
    return etree.fromstring(res.xml)


def test_entities_resolved_and_listed(made):
    assert made.entities["mdash"] == 1 and made.entities["responsibility"] == 1
    assert made.entity_source["mdash"] == "character table"
    assert made.entity_source["responsibility"] == "Perseus DTD"


def test_unknown_entity_raises(tmp_path):
    with pytest.raises(L.ConversionError, match="unknown entity"):
        L.resolve_entities("<a>&nonesuch;</a>", [])


def test_structure_one_body_two_parts_plain_divs(made):
    t = tei(made)
    ns = {"t": L.TEI_NS}
    assert len(t.xpath("//t:body", namespaces=ns)) == 1
    assert t.xpath("//t:body/@xml:base", namespaces=ns) == ["urn:cts:x:y.z"]
    assert t.xpath("//t:milestone/@n", namespaces=ns) == ["I", "II"]
    assert t.xpath("//t:div/@type", namespaces=ns) == ["alpha", "alpha"]
    assert not t.xpath("//*[starts-with(local-name(), 'div') and local-name() != 'div']")


def test_ids_from_key_else_derived_from_key(made):
    t = tei(made)
    ids = {e.get("n"): e.get(L.XML_ID) for e in t.iter(L.q("entryFree"))}
    assert ids["a"] == "a"
    assert ids["abæ"] == "abæ"          # entity in the key is resolved first
    assert ids["it's"] == "its"          # not a valid name: derived from the key, never orth/@id
    # a duplicated key: the first keeps it, the later ones are numbered
    assert [e.get(L.XML_ID) for e in t.iter(L.q("entryFree")) if e.get("n") == "dup"] == ["dup", "dup-2"]
    assert not [i for i in ids.values() if i.startswith("id")]


def test_derive_id():
    assert L.derive_id("abortive pride") == "abortive-pride"
    assert L.derive_id("accomplish'd") == "accomplishd"
    assert L.derive_id("adversity!") == "adversity"
    assert L.derive_id(" a  - b- ") == "a-b"


def _ids(keys):
    es = [etree.Element("entryFree", key=k) for k in keys]
    got = L.assign_entry_ids(es)
    return [got[e][1] for e in es]


def test_ids_clashes_and_keys():
    assert _ids(["a b", "a-b", "a b"]) == ["a-b-2", "a-b", "a-b-3"]   # a derived id never takes another entry's key
    assert _ids(["x!", "x?"]) == ["x", "x-2"]
    assert _ids(["x-2", "x", "x!", "x?"]) == ["x-2", "x", "x-3", "x-4"]
    with pytest.raises(L.ConversionError, match="no valid XML name"):
        _ids(["!!"])


def test_pb_n_is_part_dot_page(made):
    t = tei(made)
    assert t.xpath("//t:pb/@n", namespaces={"t": L.TEI_NS}) == ["1.1", "2.1"]


def test_pb_n_must_be_unique(tmp_path):
    dtd = tmp_path / "e.dtd"
    dtd.write_text(DTD)
    src = tmp_path / "p4.xml"
    src.write_text(P4.replace('<text n="1"><body><div0 n="1" type="glossary" org="uniform"><pb n="1"/>',
                              '<text n="1"><body><div0 n="1" type="glossary" org="uniform"><pb n="1"/><pb n="1"/>'))
    L.CIT_TEXT_FIXES["it's"] = ["split"]
    L.CIT_TEXT_FIXES["ed"] = ["merge"]
    try:
        with pytest.raises(L.ConversionError, match="not unique"):
            L.convert(src, [dtd], urn="urn:cts:x:y.z", filename="y.xml", stamp="S")
    finally:
        del L.CIT_TEXT_FIXES["it's"], L.CIT_TEXT_FIXES["ed"]


def test_space_headwords():
    f = lambda s: L.space_headwords(s)[0]
    assert f('<entryFree key="k"><orth>a</orth>to lower') == '<entryFree key="k"><orth>a</orth> to lower'
    assert f("<orth>a</orth>, and") == "<orth>a</orth>, and"
    assert f("<orth>a</orth> and") == "<orth>a</orth> and"
    assert f("<orth>a</orth>\nand") == "<orth>a</orth>\nand"
    assert f("<orth>a</orth><bibl>X</bibl>") == "<orth>a</orth> <bibl>X</bibl>"   # markup skipped: next text is X
    assert f("<orth>a</orth><bibl> X</bibl>") == "<orth>a</orth><bibl> X</bibl>"
    assert f("<orth>a</orth>)") == "<orth>a</orth>)"
    assert f("<orth>a</orth>\u2014<cit>") == "<orth>a</orth> \u2014<cit>"
    assert L.space_headwords('<entryFree key="it&apos;s"><orth>a</orth>b')[1] == ["it's"]


def test_headword_space_in_output_and_word_check(made):
    t = tei(made)
    assert [e.find(L.q("orth")).tail[:1] for e in t.iter(L.q("entryFree"))][0] == " "
    assert len(made.stats.headword_space_keys) == 8
    assert L.word_check(made.resolved, made.xml) == []


def test_reg_becomes_text_and_word_check_passes(made):
    t = tei(made)
    assert not list(t.iter(L.q("reg")))
    assert made.stats.reg_expansions == [("a", "entryFree", " etc.")]  # a space is put before it: </quote><reg/> touches
    assert L.word_check(made.resolved, made.xml) == []


def test_word_check_catches_a_change(made):
    bad = made.xml.replace(b"six", b"sex")
    assert L.word_check(made.resolved, bad)


def test_cit_loose_text_split(made):
    t = tei(made)
    e = [x for x in t.iter(L.q("entryFree")) if x.get("n") == "it's"][0]
    assert len(e.findall(L.q("cit"))) == 2
    assert ("it's", "split", "which is explained") in made.stats.cit_fixes


def test_cit_loose_text_without_a_rule_raises(tmp_path):
    dtd = tmp_path / "e.dtd"
    dtd.write_text(DTD)
    src = tmp_path / "p4.xml"
    src.write_text(P4)
    with pytest.raises(L.ConversionError, match="loose text"):
        L.convert(src, [dtd], urn="u", filename="f", stamp="S")


def test_unknown_attribute_raises(tmp_path):
    dtd = tmp_path / "e.dtd"
    dtd.write_text(DTD)
    src = tmp_path / "p4.xml"
    src.write_text(P4.replace('<quote>x</quote>', '<quote rend="z">x</quote>'))
    with pytest.raises(L.ConversionError, match="no rule for @rend"):
        L.convert(src, [dtd], urn="u", filename="f", stamp="S")


def test_space_regs():
    out, n = L.space_regs('<hi>Time,</hi><reg orig="etc.,"/> vol. <quote><reg orig="etc."/>x</quote> y<reg orig=", etc."/>')
    assert n == 1 and '<reg orig=" etc.,"/>' in out and '<reg orig="etc."/>' in out


def test_citestructure_and_pi(made):
    xml = made.xml.decode()
    assert xml.startswith('<?xml version="1.0" encoding="UTF-8"?>\n<?xml-model href="https://raw.githubusercontent.com/PerseusDLCode/perseus-schemas/main/perseus_lexical.rng"')
    assert 'unit="entry" match=".//entryFree" use="@xml:id"' in xml


def test_editor_bibls_become_authors(made):
    t = tei(made)
    e = [x for x in t.iter(L.q("entryFree")) if x.get("n") == "ed"][0]
    bibls = e.findall(f".//{L.q('bibl')}")
    assert len(bibls) == 1 and "".join(bibls[0].itertext()) == "(JOHNSON and MALONE)"  # merged around " and "
    assert [(a.get("corresp"), a.text) for a in e.iter(L.q("author"))] == [("#johnson", "JOHNSON"), ("#malone", "MALONE")]
    assert made.stats.names == {"JOHNSON": 1, "MALONE": 1}
    assert [b.get("n") for b in t.iter(L.q("bibl")) if b.get("n")] == ["shak. x 1.1"]


def test_possessive_authors(made):
    t = tei(made)
    e = [x for x in t.iter(L.q("entryFree")) if x.get("n") == "poss"][0]
    assert [(a.get("corresp"), a.text, a.tail) for a in e.iter(L.q("author"))] == [
        ("#nares", "Nares", "'s "), ("#du-cange", "Du Cange", "'s ")]
    assert made.stats.poss_skipped == {"Winter": 1}  # The Winter's Tale is not an author
    assert made.stats.poss_bibls == 2
