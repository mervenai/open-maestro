"""Tolerant parser for an audit report's ``RESULT k=v ...`` line (MAE-243).

Personas are told to end with a plain ``RESULT k=v ...`` line, but models
dress it up: ``**RESULT blockers=0 ...**``, a backticked line, a ``> `` quote,
a list or heading marker, ``Result:``, commas between pairs, a trailing
full stop. A strict ``^RESULT`` match rejected all of these and the gate
discarded a valid audit. This module strips that formatting before matching.

Rules, per line:

* ``*`` and backticks are removed anywhere on the line (bold/italic/code
  spans cannot be part of a key or a count).
* Leading quote, list and heading markers (``>``, ``-``, ``+``, ``#``,
  ``1.``/``1)``) and surrounding whitespace, quotes and ``_`` are stripped,
  as is trailing punctuation (``. , ; : !``).
* What remains must start with ``RESULT`` (any case) as a word, optionally
  followed by ``:``, and contain at least one ``key=<int>`` pair (spaces or
  commas between pairs; ``n/10`` keeps ``n``). Keys are lower-cased.
  A line starting with uppercase ``RESULT `` that has no pairs still counts
  (as before) and yields ``{}``, so the gate reports the missing keys.
* The last such line in the report wins.

Stdlib only.
"""

from __future__ import annotations

import re

_MARKERS_RE = re.compile(r"^(?:\s*(?:[>#+\-]+|\d+[.)])\s+|\s*>+)*")
_EDGE_CHARS = " \t\"'_“”‘’"
_TRAILING_PUNCT = ".,;:!"
_HEAD_RE = re.compile(r"result\b\s*:?\s*(.*)$", flags=re.I)
_PAIR_RE = re.compile(r"(\w+)\s*=\s*(\d+)(?:/\d+)?")


def normalise_line(line: str) -> str:
    """Strip markdown dressing from one report line.

    Why: models wrap the RESULT line in bold, code, quotes or list markers.
    What: removes ``*``/backticks, leading markers, edge quotes/underscores
    and trailing punctuation.
    Test: ``normalise_line("> **RESULT a=1**.") == "RESULT a=1"``.
    """
    s = line.replace("*", "").replace("`", "").strip()
    s = _MARKERS_RE.sub("", s)
    prev = None
    while prev != s:
        prev = s
        s = s.strip(_EDGE_CHARS).rstrip(_TRAILING_PUNCT)
    return s


def parse_result_line(text: str) -> dict[str, int] | None:
    """Extract the counts from the last ``RESULT k=v ...`` line, or None.

    Why: the review gate must read an audit's verdict however the model
    formatted it (MAE-243), without mistaking prose for a verdict.
    What: applies :func:`normalise_line` to every line and returns the pairs
    of the last line that is a RESULT line (see the module rules).
    Test: ``"**Result:** `a=1, b=2/10`."`` -> ``{"a": 1, "b": 2}``;
    ``"Result: fine."`` -> None.
    """
    found: dict[str, int] | None = None
    for raw in text.splitlines():
        s = normalise_line(raw)
        m = _HEAD_RE.match(s)
        if m is None:
            continue
        pairs = _PAIR_RE.findall(m.group(1))
        if pairs or raw.startswith("RESULT "):
            found = {k.lower(): int(v) for k, v in pairs}
    return found
