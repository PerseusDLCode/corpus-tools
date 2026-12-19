from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

import lexicon_p4 as L
from lexicon_p4_report import write_report

REPO = Path(__file__).resolve().parents[2]


def main() -> None:
    ap = argparse.ArgumentParser(
        prog="p4-lexicon",
        description="Regenerate a lexicon/glossary as TEI P5 (perseus_lexical) from its P4 source, "
        "with a word check against the P4 and a report of the differences from the P5 it replaces.",
    )
    ap.add_argument("p4", type=Path, help="the P4 source (read-only)")
    ap.add_argument("--dtd", type=Path, action="append", required=True, metavar="DTD",
                    help="DTD file(s) defining the entities the P4 uses (e.g. PersTeiHead.dtd); repeatable")
    ap.add_argument("--urn", required=True, help="edition URN, written to body/@xml:base")
    ap.add_argument("-o", "--out", type=Path, required=True)
    ap.add_argument("--old", type=Path, required=True, help="the P5 being replaced (for the difference report)")
    ap.add_argument("--prev", type=Path, help="the previous regeneration, to list the entry URNs that changed from it "
                    "(default: from --old)")
    ap.add_argument("--report", type=Path, required=True)
    ap.add_argument("--schema", type=Path, required=True, help="perseus_lexical.rng, for jing")
    ap.add_argument("--structure-note", help="text of a <note type=\"structure\"> in sourceDesc/biblStruct")
    ap.add_argument("--work", choices=sorted(L.RAW_FIXES), help="apply that work's listed corrections to the P4's words")
    ap.add_argument("--allow-dirty", action="store_true", help="stamp even if corpus-tools has uncommitted changes")
    a = ap.parse_args()

    commit, cdate, dirty = L.git_stamp_info(REPO)
    if dirty and not a.allow_dirty:
        sys.exit("corpus-tools has uncommitted changes in src/; commit them first (or --allow-dirty)")
    stamp = (f"Regenerated {cdate} from {'/'.join(a.p4.parts[-4:])} (sha256 {L.sha256(a.p4)[:16]}) "
             f"by corpus-tools p4-lexicon, commit {commit}{'+dirty' if dirty else ''}. "
             "Generated file: change the converter or its inputs, not this file.")
    res = L.convert(a.p4, a.dtd, urn=a.urn, filename=a.out.name, stamp=stamp, structure_note=a.structure_note, work=a.work)
    problems = L.word_check(res.resolved, res.xml)
    a.out.write_bytes(res.xml)
    j = subprocess.run(["jing", str(a.schema), str(a.out)], capture_output=True, text=True)
    jing_out = (j.stdout + j.stderr).strip() or None
    write_report(a.report, p4_path=a.p4.resolve(), out_path=a.out.resolve(), old_path=a.old, result=res,
                 problems=problems, stamp=stamp, prev_path=a.prev, jing_output=jing_out, schema_name=a.schema.name, dtd_paths=a.dtd)
    print(f"{res.n_entries} entries; word check: {'passed' if not problems else f'{len(problems)} EXCEPTIONS'}; "
          f"jing: {'no errors' if not jing_out else 'ERRORS'}; report {a.report}", file=sys.stderr)
    if problems or jing_out:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
