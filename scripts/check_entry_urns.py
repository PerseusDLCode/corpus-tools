"""Check, with perseus-cts, that every entry of a regenerated lexicon has a
CTS URN that resolves back to that entry.

Run with MinimumViablePerseus's interpreter (it pins perseus-cts; corpus-tools does not depend on it):
    ../MinimumViablePerseus/.venv/bin/python scripts/check_entry_urns.py FILE.xml
"""
import sys
from collections import Counter

from perseus_cts.cts_resolver import CTSResolver
from perseus_cts.models.document import LenientTEIDocument

doc = LenientTEIDocument.from_path(sys.argv[1])
r = CTSResolver(doc, "CTS")
entries = doc.root.xpath("//tei:entryFree", namespaces={"tei": "http://www.tei-c.org/ns/1.0"})
urns, bad = [], []
for e in entries:
    urn = r.generate(e)
    urns.append(urn)
    if r.resolve(urn) is not e:
        bad.append(urn)
dups = [u for u, n in Counter(urns).items() if n > 1]
recs = Counter(rec.unit for rec in r.citation_records())
print(f"{len(entries)} entries; {len(set(urns))} distinct URNs; {len(bad)} do not resolve to their entry; "
      f"{len(dups)} duplicated; citation records {dict(recs)}")
print("first:", urns[0], "| last:", urns[-1])
sys.exit(1 if bad or dups else 0)
