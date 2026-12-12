"""Finding terms and patterns in text, located by character position.

Page text is extracted with one bounding box per character. Terms and
regular expressions run on that text, and each match is mapped back to the
boxes of exactly the characters it covers. Compared to searching the page for
the matched string a second time, this keeps regex semantics such as ``\\b``
intact and makes case-insensitive matching work for all letters, not just ASCII.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import NamedTuple

import pymupdf

__all__ = [
    "EMAIL",
    "EMAIL_PATTERN",
    "EVERYWHERE",
    "FREEMAIL_DOMAINS",
    "NAME",
    "ORG",
    "TERM",
    "Matcher",
    "PageText",
    "Span",
    "build_matchers",
    "email_address",
    "email_domain_term",
    "find_in_text",
    "find_on_page",
    "normalise_terms",
    "page_text_variants",
    "redact_text",
    "term_matcher",
    "variants_from_text",
    "whole_word",
]

# Allow a single line break with indentation, never ordinary space or a blank line.
_BREAK = r"[ \t\u00a0]{0,16}\r?\n[ \t\u00a0]{0,16}"
_WRAP = rf"(?:{_BREAK})?"
_LOCAL = r"[\w%+-]{1,64}"
_DOMAIN = r"[\w-]{1,63}"
EMAIL_PATTERN = re.compile(
    rf"""
    (?<![\w%+-])                     # not in the middle of a longer token
    # Join after a local-part dot only for a standalone or delimited address
    # with one component left before @. Keep "Thanks.\njane.parker@..." separate.
    (?:
        (?<!\w[ \t]) {_LOCAL} (?:\. {_LOCAL}){{0,14}} \. {_BREAK} {_LOCAL}
      | {_LOCAL} (?:{_WRAP} \. {_LOCAL}){{0,15}}
    )
    {_WRAP} @ {_WRAP}
    {_DOMAIN} {_WRAP} \. {_WRAP}
    # After a complete domain, don't swallow the next sentence after a full stop.
    (?:{_DOMAIN} {_WRAP} \.){{0,9}}
    [^\W\d_]{{2,63}}                 # top-level domain: letters only (excludes 1.2@3.4)
    (?![\w@-])                       # TLD must end here
    """,
    re.VERBOSE,
)
"""Pragmatic email matcher: covers real-world addresses, not every RFC 5322 edge case.

Repetitions are bounded (using RFC length limits) so matching stays linear-time,
even on adversarial text such as long dot-separated runs without an ``@``.
"""

FREEMAIL_DOMAINS = frozenset(
    {
        # International
        "aol", "fastmail", "gmail", "googlemail", "hey", "hotmail", "icloud", "inbox",
        "live", "mac", "mail", "mailbox", "me", "msn", "outlook", "pm", "proton",
        "protonmail", "tuta", "tutanota", "yahoo", "yandex", "ymail", "zoho",
        # Switzerland, Germany, Austria
        "bluewin", "freenet", "gmx", "hispeed", "posteo", "sunrise", "t-online", "web",
        "1und1", "arcor", "ewetel", "green", "ionos", "kabelmail", "netcologne", "online",
        "quickline", "swissonline", "vodafone",
        # Other European
        "free", "laposte", "libero", "onet", "orange", "seznam", "wanadoo", "wp",
        # Asia
        "126", "163", "naver", "qq", "rediffmail",
        # Reserved for documentation (RFC 2606), common in templates
        "example", "invalid", "localhost", "test",
    }
)  # fmt: skip
"""Domain names that identify a mail provider rather than an organisation.

Their names are not added as terms: ``web.de`` would otherwise remove every
"web", and ``me.com`` every "me".
"""

# Second-level labels used under country-code TLDs: acme.co.uk -> acme
_SECOND_LEVEL = frozenset({"ac", "co", "com", "edu", "gov", "gv", "ltd", "net", "or", "org", "plc"})

# Text extraction flags: keep whitespace, expand ligatures into separate
# letters (so "fi" in a term matches the "ﬁ" glyph).
TEXT_FLAGS: int = pymupdf.TEXT_PRESERVE_WHITESPACE | pymupdf.TEXT_CID_FOR_UNKNOWN_UNICODE
EVERYWHERE = pymupdf.Rect(-1e6, -1e6, 1e6, 1e6)
"""Extraction area that includes text outside the visible page: cropped-off
or beyond the page edge, it is still in the file and must be searched too."""
_LINE_END_HYPHENS = "-\u00ad\u2010"  # hyphen-minus, soft hyphen, hyphen


# What a match is. Each kind can get its own redaction label.
TERM = "term"  # a term or regex supplied by the user
EMAIL = "email"  # an email address
NAME = "name"  # a person's name taken from an email address
ORG = "org"  # an organisation's name taken from an email domain


@dataclass(frozen=True)
class Matcher:
    """A compiled pattern plus the name used for its matches in reports.

    ``key=None`` reports the matched text itself (used for regexes and emails).
    ``capitalised=True`` only accepts matches starting with an uppercase
    letter, as names are written (used for names taken from email addresses).
    ``kind`` is what the pattern finds: :data:`TERM`, :data:`EMAIL`,
    :data:`NAME` or :data:`ORG`.
    """

    pattern: re.Pattern[str]
    key: str | None = None
    capitalised: bool = False
    kind: str = TERM

    def name(self, match: re.Match[str]) -> str:
        if self.kind == EMAIL:
            return email_address(match)
        return self.key if self.key is not None else " ".join(match.group(0).split())


def email_address(match: re.Match[str]) -> str:
    """Keep original match offsets for boxes, but use the joined address everywhere else."""
    return "".join(match.group(0).split())


def normalise_terms(terms: Iterable[str]) -> list[str]:
    """Deduplicate and sort longest-first, for stable, readable reports."""
    unique = {t.strip() for t in terms if t and t.strip()}
    return sorted(unique, key=lambda t: (-len(t), t))


def _literal(word: str) -> str:
    """Regex for ``word`` that accepts accented letters in either Unicode form.

    "ö" can be stored as one character (U+00F6) or as "o" plus a combining
    diaeresis (U+0308). Both look the same, so both are matched, whichever
    form the term was typed in.
    """
    parts = []
    for char in unicodedata.normalize("NFC", word):
        decomposed = unicodedata.normalize("NFD", char)
        if decomposed == char:
            parts.append(re.escape(char))
        else:
            parts.append(f"(?:{re.escape(char)}|{re.escape(decomposed)})")
    return "".join(parts)


def whole_word(body: str) -> str:
    """No letter, digit or combining accent directly before or after the match."""
    return rf"(?<![^\W_])(?<![\u0300-\u036f]){body}(?![^\W_]|[\u0300-\u036f])"


def term_matcher(term: str, *, whole_word_only: bool = True, kind: str = TERM) -> Matcher:
    """Case-insensitive literal match, bounded by whole words by default.

    Any whitespace in ``term`` also matches line breaks and repeated spaces,
    so "John Smith" is found across lines.
    """
    term = unicodedata.normalize("NFC", term)
    body = r"\s+".join(map(_literal, term.split()))
    if whole_word_only:
        body = whole_word(body)
    return Matcher(re.compile(body, re.IGNORECASE), term, kind=kind)


def build_matchers(
    terms: Iterable[str], patterns: Iterable[str | re.Pattern[str]], *, emails: bool
) -> list[Matcher]:
    matchers = [term_matcher(t) for t in normalise_terms(terms)]
    matchers += [Matcher(p if isinstance(p, re.Pattern) else re.compile(p)) for p in patterns]
    if emails:
        matchers.append(Matcher(EMAIL_PATTERN, kind=EMAIL))
    return matchers


def email_domain_term(address: str) -> str | None:
    """The organisation name in an email address's domain, or ``None``.

    ``john@apple.com`` -> ``apple``, ``a@mail.acme.co.uk`` -> ``acme``.
    Mail providers (see :data:`FREEMAIL_DOMAINS`) and one-letter names give ``None``.
    """
    labels = address.rpartition("@")[2].lower().split(".")
    if len(labels) < 2:
        return None
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL:
        name = labels[-3]
    else:
        name = labels[-2]
    if len(name) < 2 or name in FREEMAIL_DOMAINS:
        return None
    return name


class Span(NamedTuple):
    """A match: its name in reports, its position and its kind."""

    name: str
    start: int
    end: int
    kind: str = TERM


def _protected(text: str, protect: Iterable[str]) -> list[tuple[int, int]]:
    return [
        (m.start(), m.end())
        for label in protect
        if label
        for m in re.finditer(re.escape(label), text)
    ]


def _inside(start: int, end: int, ranges: Sequence[tuple[int, int]]) -> bool:
    return any(lo <= start and end <= hi for lo, hi in ranges)


def find_in_text(
    text: str,
    matchers: Sequence[Matcher],
    protect: Iterable[str] = (),
    *,
    unmatched: set[str] | None = None,
) -> list[Span]:
    """All non-blank matches in ``text``. Matches lying entirely inside an
    occurrence of one of ``protect`` (the redaction labels) are ignored."""
    protected = _protected(text, protect)
    spans: list[Span] = []
    for matcher in matchers:
        for m in matcher.pattern.finditer(text):
            if matcher.capitalised and not m.group(0)[:1].isupper():
                continue
            if m.group(0).strip() and not _inside(m.start(), m.end(), protected):
                # A literal inside a longer match still occurred, even if it gets no box.
                if unmatched and matcher.kind == TERM and matcher.key is not None:
                    unmatched.discard(matcher.key)
                spans.append(Span(matcher.name(m), m.start(), m.end(), matcher.kind))
    return spans


def select(spans: Iterable[Span]) -> tuple[Counter[str], dict[int, str]]:
    """Merge overlapping matches.

    Returns the per-name counts and the covered positions with the kind of
    match covering each. Longer matches are taken first, and among equal
    ones the first given, so a user's own term decides before anything the
    tool derived. A match entirely inside an earlier one (e.g. "Smith"
    inside "John Smith") is not counted separately.
    """
    counts: Counter[str] = Counter()
    covered: dict[int, str] = {}
    for name, start, end, kind in sorted(spans, key=lambda s: (s.start - s.end, s.start)):
        new = [p for p in range(start, end) if p not in covered]
        if new:
            counts[name] += 1
            covered.update(dict.fromkeys(new, kind))
    return counts, covered


def _runs(covered: Mapping[int, str]) -> list[tuple[int, int, str]]:
    """Group positions into ``(start, end, kind)`` runs of consecutive values
    of one kind."""
    runs: list[tuple[int, int, str]] = []
    for p in sorted(covered):
        kind = covered[p]
        if runs and runs[-1][1] == p and runs[-1][2] == kind:
            runs[-1] = (runs[-1][0], p + 1, kind)
        else:
            runs.append((p, p + 1, kind))
    return runs


def redact_text(
    text: str,
    matchers: Sequence[Matcher],
    labels: Mapping[str, str],
    *,
    unmatched: set[str] | None = None,
) -> tuple[str, Counter[str]]:
    """Replace every match (merged into runs) by the label of its kind.

    ``labels`` maps each kind of match to a safe replacement. Treat existing
    label-like text as ordinary input. Return the new text and per-name counts.
    """
    counts, covered = select(find_in_text(text, matchers, unmatched=unmatched))
    if not covered:
        return text, counts
    out, pos = [], 0
    for start, end, kind in _runs(covered):
        out += [text[pos:start], labels[kind]]
        pos = end
    out.append(text[pos:])
    return "".join(out), counts


class _TextVariant(NamedTuple):
    """Page text and the source character range contributed by each line."""

    text: str
    lines: list[tuple[range, bool]]  # source characters, followed by an inserted newline?

    @property
    def char_indices(self) -> list[int]:
        indices: list[int] = []
        for chars, newline in self.lines:
            indices.extend(chars)
            if newline:
                indices.append(-1)
        return indices


def _text_variants(lines: Sequence[str]) -> list[_TextVariant]:
    """Render the same line breaks and hyphen joins for search and box placement."""
    laid_out = [line + "\n" for line in lines]
    joined = laid_out.copy()
    ranges = []
    joined_ranges = []
    offset = 0
    for n, line in enumerate(lines):
        chars = range(offset, offset + len(line))
        offset = chars.stop
        ranges.append((chars, True))
        tail = line.rstrip()
        if (
            len(tail) >= 2
            and tail[-1] in _LINE_END_HYPHENS
            and tail[-2].isalpha()
            and n + 1 < len(lines)
            and lines[n + 1][:1].isalpha()
        ):
            joined[n] = tail[:-1]
            joined_ranges.append((chars[: len(tail) - 1], False))
        else:
            joined_ranges.append((chars, True))

    variants = [_TextVariant("".join(laid_out), ranges)]
    if joined != laid_out:
        variants.append(_TextVariant("".join(joined), joined_ranges))
    return variants


def page_text_variants(page: pymupdf.Page) -> list[_TextVariant]:
    """Extract searchable text, including off-page content, without glyph boxes."""
    return variants_from_text(page.get_text("text", clip=EVERYWHERE, flags=TEXT_FLAGS))


def variants_from_text(text: str) -> list[_TextVariant]:
    """Recover line mappings from extracted text, including cached discovery text."""
    lines = text.removesuffix("\n").split("\n") if text else []
    return _text_variants(lines)


def find_on_page(
    variants: Sequence[_TextVariant],
    matchers: Sequence[Matcher],
    protect: Iterable[str] = (),
    *,
    unmatched: set[str] | None = None,
) -> list[Span]:
    """Keep the first match for each source range across both text variants."""
    found: dict[tuple[int, int], tuple[str, str]] = {}
    for variant in variants:
        hits = find_in_text(variant.text, matchers, protect, unmatched=unmatched)
        if not hits:
            continue
        indices = variant.char_indices
        for name, start, end, kind in hits:
            chars = [i for i in indices[start:end] if i >= 0]
            if chars:
                found.setdefault((chars[0], chars[-1] + 1), (name, kind))
    return [Span(name, start, end, kind) for (start, end), (name, kind) in found.items()]


class PageText:
    """A page's text with one bounding box per character.

    Text outside the visible page is included; it is still in the file.
    Matching runs on two renderings of the text: as laid out (lines joined
    by newlines), and with words hyphenated at a line end joined back
    together, so "Mül-" + "ler" is found by the term "Müller".
    """

    def __init__(self, page: pymupdf.Page) -> None:
        self.chars: list[str] = []
        self.boxes: list[tuple[float, float, float, float]] = []
        self.line_of: list[int] = []
        lines: list[str] = []

        raw = page.get_text("rawdict", clip=EVERYWHERE, flags=TEXT_FLAGS)
        for block in raw["blocks"]:
            for line in block.get("lines", ()):
                start = len(self.chars)
                for span in line["spans"]:
                    for char in span["chars"]:
                        self.chars.append(char["c"])
                        self.boxes.append(tuple(char["bbox"]))
                        self.line_of.append(len(lines))
                lines.append("".join(self.chars[start:]))

        self.variants = _text_variants(lines)

    def find(
        self,
        matchers: Sequence[Matcher],
        protect: Iterable[str] = (),
        *,
        unmatched: set[str] | None = None,
    ) -> list[Span]:
        """Matches with their first and end character index on the page."""
        return find_on_page(self.variants, matchers, protect, unmatched=unmatched)

    def rects(self, covered: Mapping[int, str]) -> list[tuple[pymupdf.Rect, str]]:
        """One rectangle, with its kind of match, per run of consecutive
        covered characters of one kind on a line.

        Whitespace at either end of a run does not widen the rectangle.
        """
        rects: list[tuple[pymupdf.Rect, str]] = []
        for start, end, kind in _runs(covered):
            run: list[int] = []
            for i in range(start, end):
                if run and self.line_of[i] != self.line_of[run[0]]:
                    rects += [(rect, kind) for rect in self._box(run)]
                    run = []
                run.append(i)
            rects += [(rect, kind) for rect in self._box(run)]
        return rects

    def _box(self, run: Sequence[int]) -> list[pymupdf.Rect]:
        boxes = [self.boxes[i] for i in run if not self.chars[i].isspace()]
        if not boxes:
            return []
        rect = pymupdf.Rect(
            min(b[0] for b in boxes),
            min(b[1] for b in boxes),
            max(b[2] for b in boxes),
            max(b[3] for b in boxes),
        )
        if rect.is_empty:  # degenerate glyph boxes: still cover the spot
            rect.x1 = max(rect.x1, rect.x0 + 1)
            rect.y1 = max(rect.y1, rect.y0 + 1)
        return [rect]
