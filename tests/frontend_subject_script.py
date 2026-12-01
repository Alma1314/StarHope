"""Shipped multi-subject editor helpers for isolated Node test harnesses."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SUBJECT = (ROOT / "static/js/subject-annotations.js").read_text(encoding="utf-8")


def _section(start, end):
    offset = SUBJECT.index(start)
    return SUBJECT[offset:SUBJECT.index(end, offset)]


# The editor and import bundles call these when they capture or hydrate
# education stage / subject fields. Harnesses that slice editor.js functions
# separately must include the real definitions from subject-annotations.js.
SUBJECT_EDITOR = _section("function readSubjectEditor", "const SubjectAnnotations")
