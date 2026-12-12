"""Core redaction, verification and flattening logic.

All functions operate on file paths and never modify the input file.
"""

from __future__ import annotations

import logging
import re
from collections import Counter
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf

# Re-export the shared names from their original module for API compatibility.
from redact_pdf.document import (
    REDACT_IMAGE_PIXELS,
    REDACTED_SUFFIX,
    RedactionError,
    check_output_path,
    default_output_path,
    open_pdf,
    staged_output,
)
from redact_pdf.document import clean_and_save as clean_and_save
from redact_pdf.images import HIDDEN_IMAGE, blank_hidden_image_areas, hidden_image_pages
from redact_pdf.matching import (
    EMAIL,
    EMAIL_PATTERN,
    NAME,
    ORG,
    TERM,
    Matcher,
    PageText,
    build_matchers,
    email_address,
    email_domain_term,
    find_in_text,
    find_on_page,
    page_text_variants,
    redact_text,
    select,
    term_matcher,
    variants_from_text,
)
from redact_pdf.metadata import MetadataReport, strip_metadata
from redact_pdf.names import NameTerms, email_name_terms
from redact_pdf.pdfstrings import iter_object_strings

__all__ = [
    "DEFAULT_LABEL",
    "DOCUMENT_LEVEL",
    "EMAIL_PATTERN",
    "FLATTENED_SUFFIX",
    "KIND_LABELS",
    "REDACTED_SUFFIX",
    "RedactionError",
    "RedactionReport",
    "default_output_path",
    "flatten_pdf",
    "load_terms",
    "redact_pdf",
    "verify_pdf",
]

logger = logging.getLogger(__name__)

DEFAULT_LABEL = "REDACTED"
"""Label for the user's own terms and regexes."""
KIND_LABELS = {EMAIL: "EMAIL", NAME: "NAME", ORG: "ORG"}
"""Labels for what the tool finds by itself: email addresses, and the person
and organisation names taken from them."""
UNLABELLED = "***"
"""Replaces matches in text strings outside the pages when boxes have no label."""
FLATTENED_SUFFIX = "_FLATTENED"
LABEL_FONT = "helv"
MIN_LABEL_FONTSIZE = 4.0
"""Below this size the label is unreadable, so a plain black box is drawn instead."""
DOCUMENT_LEVEL = 0
"""Page number used in leftovers for text found outside the pages' text."""

BLACK = (0.0, 0.0, 0.0)
WHITE = (1.0, 1.0, 1.0)


@dataclass
class RedactionReport:
    """Summary of a redaction run.

    Attributes:
        output: Requested destination. Published only if verification passes.
        hits: ``{page_number: {matched_text: count}}`` (1-based page numbers).
        image_pages: ``{page_number: image_count}``. Text inside images is not
            detected, so these pages should be reviewed manually.
        leftovers: ``{page_number: [matched_text, ...]}`` found when re-checking
            the output. Page :data:`DOCUMENT_LEVEL` (0) collects matches outside
            the page text, e.g. in layer names. Should be empty.
        unmatched_terms: Requested literals with no match, even inside a longer match.
        dry_run: Whether this is a preview without a verified output.
        page_count: Number of pages in the input.
        bookmarks: Number of bookmark (outline) titles that were redacted.
        hidden_text: ``{matched_text: count}`` redacted in strings outside the
            pages: layer names, page labels, link targets, form values, comments.
        domain_terms: ``{term: email}``, organisation names taken from the
            domains of email addresses found in the document, and redacted
            as whole words.
        name_terms: ``{email: [name, ...]}``, person names taken from the
            email addresses found in the document (see :mod:`redact_pdf.names`).
        metadata: What was removed by :func:`redact_pdf.metadata.strip_metadata`,
            plus alternate text in marked content.
        hidden_images: Number of images whose areas that no page shows
            (cropped off, or off the page) were blanked.
    """

    output: Path
    hits: dict[int, dict[str, int]] = field(default_factory=dict)
    image_pages: dict[int, int] = field(default_factory=dict)
    leftovers: dict[int, list[str]] = field(default_factory=dict)
    bookmarks: int = 0
    hidden_text: dict[str, int] = field(default_factory=dict)
    domain_terms: dict[str, str] = field(default_factory=dict)
    name_terms: dict[str, list[str]] = field(default_factory=dict)
    metadata: MetadataReport = field(default_factory=MetadataReport)
    hidden_images: int = 0
    unmatched_terms: set[str] = field(default_factory=set)
    dry_run: bool = False
    page_count: int = 0

    @property
    def total(self) -> int:
        """Total number of redacted areas."""
        return sum(sum(page.values()) for page in self.hits.values())

    @property
    def is_clean(self) -> bool:
        """True if the saved output passed verification."""
        return not self.dry_run and not self.leftovers


def load_terms(path: str | Path) -> list[str]:
    """Read one term per line, ignoring blank lines and ``#`` comments."""
    lines = Path(path).read_text(encoding="utf-8-sig").splitlines()
    return [s for line in lines if (s := line.strip()) and not s.startswith("#")]


def _label_fontsize(rect: pymupdf.Rect, label: str) -> float:
    """Largest font size at which ``label`` fits inside ``rect``."""
    width_at_1pt = pymupdf.get_text_length(label, fontname=LABEL_FONT, fontsize=1)
    return float(min(rect.height * 0.7, rect.width * 0.95 / width_at_1pt))


def redact_pdf(
    input_path: str | Path,
    output_path: str | Path | None = None,
    terms: Iterable[str] = (),
    patterns: Iterable[str | re.Pattern[str]] = (),
    *,
    emails: bool = True,
    email_domains: bool = True,
    email_names: bool = True,
    label: str | None = DEFAULT_LABEL,
    kind_labels: bool = True,
    scrub: bool = True,
    keep_annotations: bool = False,
    dry_run: bool = False,
) -> RedactionReport:
    """Permanently remove terms and regex matches from a PDF.

    Matched text is deleted from the content stream (not just covered) and
    replaced by a black box with a label saying what was there: ``label``
    for your terms and regexes, and EMAIL, NAME or ORG for email addresses
    and the names taken from them. Image pixels under a box are
    blanked, as are image areas that no page shows (cropped off, or off the
    page; see :mod:`redact_pdf.images`). Matches are also replaced in
    bookmark titles and other text strings outside the pages (layer names,
    page labels, link targets).
    Alternate text that would reveal redacted words and all metadata are
    removed (see :mod:`redact_pdf.metadata`).

    By default, annotations and form fields are first merged into the page
    ("baked"): their visible text becomes searchable and redactable, and their
    hidden data (comment text, authors, timestamps) disappears.

    Args:
        input_path: Source PDF. Never modified.
        output_path: Destination PDF. Defaults to ``<input>_REDACTED.pdf``.
        terms: Literal strings to remove as whole words (case-insensitive).
        patterns: Regular expressions to remove, applied as written (use
            ``(?i)`` for case-insensitive matching).
        emails: Also remove email addresses (on by default).
        email_domains: With ``emails``, also remove the organisation name in
            each address's domain as a whole word, everywhere in the document
            (``john@acme.com`` -> "acme"). Mail providers such as gmail.com are
            skipped. See :func:`redact_pdf.matching.email_domain_term`.
        email_names: With ``emails``, also remove person names belonging to
            each address, as whole words everywhere in the document: the
            display name in ``Lukas Körnich <lk@acme.ch>`` and the parts of
            the address itself (``lukas.koernich@`` -> "lukas", "koernich",
            matched accent-insensitively). Best effort; see :mod:`redact_pdf.names`.
        label: Text shown in the boxes of your terms and regexes, or ``None``
            for plain black boxes everywhere.
        kind_labels: Label email addresses, person names and organisation
            names as EMAIL, NAME and ORG (:data:`KIND_LABELS`). If false,
            every box shows ``label``.
        scrub: Also remove links, attachments, scripts and other hidden content.
        keep_annotations: Keep annotations and form fields interactive instead
            of baking them. Their visible text is then not redacted.
        dry_run: Preview matches and image pages without writing or verifying an output.

    Returns:
        A :class:`RedactionReport`.

    Raises:
        ValueError: If there is nothing to match (no terms, no patterns, emails off).
        FileNotFoundError: If the input does not exist.
        RedactionError: If the input is unreadable, encrypted, or equals the output.
    """
    src = Path(input_path)
    dst = Path(output_path) if output_path is not None else default_output_path(src)
    matchers = build_matchers(terms, patterns, emails=emails)
    if not matchers:
        raise ValueError("Nothing to match: provide terms or patterns, or enable emails.")
    if not dry_run:
        check_output_path(src, dst)

    report = RedactionReport(output=dst, dry_run=dry_run)
    report.unmatched_terms = {m.key for m in matchers if m.key is not None}
    with open_pdf(src) as doc:
        report.page_count = doc.page_count
        if not keep_annotations:
            doc.bake(annots=True, widgets=True)

        cached: list[tuple[str, ...]] = []
        if emails and (email_domains or email_names):
            cached = _page_texts(doc)
            inferred, report.name_terms, report.domain_terms = _infer_email_terms(
                doc, cached, email_names=email_names, email_domains=email_domains
            )
            matchers.extend(inferred)

        labels = _labels(label, kind_labels, matchers)
        placeholder = "" if find_in_text(UNLABELLED, matchers) else UNLABELLED
        replacements = {kind: text or placeholder for kind, text in labels.items()}
        for page in doc:
            layouts = cached[page.number] if cached else ()
            counts = _process_page(page, layouts, matchers, labels, report)
            if counts:
                report.hits[page.number + 1] = dict(counts)
            if n_images := len(page.get_images(full=True)):
                report.image_pages[page.number + 1] = n_images

        cached.clear()

        def replace_string(text: str) -> tuple[str, Counter[str]]:
            return redact_text(text, matchers, replacements, unmatched=report.unmatched_terms)

        if dry_run:
            # Inspect the original strings before cleanup. Titles have their own count.
            report.bookmarks = sum(bool(replace_string(entry[1])[1]) for entry in doc.get_toc())
            outlines = set(doc.get_outline_xrefs())
            preview: Counter[str] = Counter()
            for xref, value in iter_object_strings(doc):
                if xref not in outlines:
                    _, matches = replace_string(value)
                    preview.update(matches)
            report.hidden_text = dict(preview)
            return report

        report.bookmarks = _redact_outline(doc, replace_string)
        # After redaction: a box blanks pixels only in that page's copy of an image.
        report.hidden_images = blank_hidden_image_areas(doc)
        # Serialise once to drop objects orphaned by baking and redaction, so the
        # passes below only see (and report) what is really in the file.
        data = doc.tobytes(garbage=4, deflate=True)

    with staged_output(dst) as staged:
        report.metadata, hidden = clean_and_save(data, staged, scrub=scrub, strings=replace_string)
        report.hidden_text = dict(hidden)
        report.leftovers = _verify(staged, matchers)
        if report.is_clean:
            staged.replace(dst)
            logger.info("Wrote %s with %d redaction(s)", dst, report.total)
        else:
            logger.info("Terms still present; output not published: %s", report.leftovers)
    return report


def _process_page(
    page: pymupdf.Page,
    layouts: tuple[str, ...],
    matchers: Sequence[Matcher],
    labels: dict[str, str | None],
    report: RedactionReport,
) -> Counter[str]:
    """Preview with plain text and build glyph boxes only for possible redactions."""
    if report.dry_run:
        variants = variants_from_text(layouts[0]) if layouts else page_text_variants(page)
        hits = find_on_page(variants, matchers, unmatched=report.unmatched_terms)
        return select(hits)[0]

    counts: Counter[str] = Counter()
    # Search both layouts before paying for glyph geometry. The full search
    # still decides which matches count and precisely where to put each box.
    if not layouts or any(m.pattern.search(text) for text in layouts for m in matchers):
        positioned = PageText(page)
        counts, covered = select(positioned.find(matchers, unmatched=report.unmatched_terms))
        for rect, kind in positioned.rects(covered):
            _add_box(page, rect, labels[kind])

    # Existing PDF redaction annotations can also need applying on a page with no hits.
    page.apply_redactions(images=REDACT_IMAGE_PIXELS)
    return counts


def _page_texts(doc: pymupdf.Document) -> list[tuple[str, ...]]:
    """Keep only the strings from discovery, without per-character mappings."""
    return [tuple(v.text for v in page_text_variants(page)) for page in doc.pages()]


def _infer_email_terms(
    doc: pymupdf.Document, pages: list[tuple[str, ...]], *, email_names: bool, email_domains: bool
) -> tuple[list[Matcher], dict[str, list[str]], dict[str, str]]:
    """Discover names document-wide. Keep adjacent pages together for split headers."""
    texts = [page[0] for page in pages]
    texts.extend(joined for page in pages for joined in page[1:])
    # Like page text, each bookmark needs a hard boundary before the next one.
    texts.extend(entry[1] + "\n" for entry in doc.get_toc())
    text = "\n".join(texts)
    names = email_name_terms(text) if email_names else NameTerms()
    domains = _domain_terms(text) if email_domains else {}
    matchers = names.matchers + [term_matcher(term, kind=ORG) for term in domains]
    return matchers, names.by_address, domains


def _domain_terms(text: str) -> dict[str, str]:
    """``{organisation name: first email it came from}``."""
    terms: dict[str, str] = {}
    for m in EMAIL_PATTERN.finditer(text):
        address = email_address(m)
        if (term := email_domain_term(address)) is not None:
            terms.setdefault(term, address)
    return terms


def _labels(
    label: str | None, kind_labels: bool, matchers: Sequence[Matcher]
) -> dict[str, str | None]:
    """Avoid writing a search target back into the document as a label."""
    labels: dict[str, str | None] = dict.fromkeys((TERM, EMAIL, NAME, ORG), label)
    if label is not None and kind_labels:
        labels.update(KIND_LABELS)
    fallback = None if find_in_text(DEFAULT_LABEL, matchers) else DEFAULT_LABEL
    for kind, text in labels.items():
        if text and find_in_text(text, matchers):
            labels[kind] = fallback
    return labels


def _redact_outline(
    doc: pymupdf.Document, replace_string: Callable[[str], tuple[str, Counter[str]]]
) -> int:
    """Replace matches in bookmark titles. Returns the number of changed titles."""
    toc = doc.get_toc(simple=False)
    changed = 0
    for entry in toc:
        title, counts = replace_string(entry[1])
        if counts:
            entry[1] = title
            changed += 1
    if changed:
        doc.set_toc(toc)
    return changed


def _add_box(page: pymupdf.Page, rect: pymupdf.Rect, label: str | None) -> None:
    fontsize = _label_fontsize(rect, label) if label else 0.0
    use_label = label is not None and fontsize >= MIN_LABEL_FONTSIZE
    page.add_redact_annot(
        rect,
        text=label if use_label else None,
        fontname=LABEL_FONT,
        fontsize=max(fontsize, MIN_LABEL_FONTSIZE),
        align=pymupdf.TEXT_ALIGN_CENTER,
        fill=BLACK,
        text_color=WHITE,
        cross_out=False,
    )


def verify_pdf(
    path: str | Path,
    terms: Iterable[str] = (),
    patterns: Iterable[str | re.Pattern[str]] = (),
    *,
    emails: bool = True,
    label: str | None = DEFAULT_LABEL,
    source: str | Path | None = None,
    email_names: bool = True,
    email_domains: bool = True,
    keep_annotations: bool = False,
) -> dict[int, list[str]]:
    """Search a PDF for terms or patterns.

    Checks the text of every page, and every text string and XMP packet
    outside the pages (reported under page :data:`DOCUMENT_LEVEL`, 0).
    Email addresses are checked too unless ``emails=False``. The ``label``
    parameter is accepted for compatibility. Even text identical to a label
    is reported if it matches a search target. Text inside images is
    not checked, but images with content in areas no page shows are reported
    as :data:`HIDDEN_IMAGE` on their pages.

    Supply the original PDF as ``source`` to check names and organisations
    inferred from its emails as well. Use the same ``email_names``,
    ``email_domains`` and ``keep_annotations`` settings as during redaction.
    Source annotation appearances are baked in memory by default.

    Returns:
        ``{page_number: [matched_text, ...]}``; empty if clean.
    """
    matchers = verification_matchers(
        terms,
        patterns,
        source=source,
        emails=emails,
        email_names=email_names,
        email_domains=email_domains,
        keep_annotations=keep_annotations,
    )
    return _verify(Path(path), matchers)


def verification_matchers(
    terms: Iterable[str],
    patterns: Iterable[str | re.Pattern[str]],
    *,
    source: str | Path | None,
    emails: bool,
    email_names: bool,
    email_domains: bool,
    keep_annotations: bool,
) -> list[Matcher]:
    """Build the same checks for standalone verification and manual review."""
    matchers = build_matchers(terms, patterns, emails=emails)
    if source is not None:
        with open_pdf(Path(source)) as doc:
            if emails and (email_names or email_domains):
                if not keep_annotations:
                    doc.bake(annots=True, widgets=True)
                inferred, _, _ = _infer_email_terms(
                    doc, _page_texts(doc), email_names=email_names, email_domains=email_domains
                )
                matchers.extend(inferred)
    return matchers


def _verify(path: Path, matchers: Sequence[Matcher]) -> dict[int, list[str]]:
    """Check the saved PDF without relying on label text as proof of redaction."""
    with open_pdf(path) as doc:
        found = text_leftovers(doc, matchers)
        for page_no in hidden_image_pages(doc):
            found.setdefault(page_no, []).append(HIDDEN_IMAGE)
    return found


def text_leftovers(doc: pymupdf.Document, matchers: Sequence[Matcher]) -> dict[int, list[str]]:
    """Check page text and document strings on an already opened candidate."""
    found: dict[int, list[str]] = {}
    for page in doc.pages():
        hits = find_on_page(page_text_variants(page), matchers)
        if hits:
            found[page.number + 1] = sorted({hit.name for hit in hits})
    outside = {
        name for _, text in _document_level_text(doc) for name, *_ in find_in_text(text, matchers)
    }
    if outside:
        found[DOCUMENT_LEVEL] = sorted(outside)
    return found


def _document_level_text(doc: pymupdf.Document) -> Iterable[tuple[int, str]]:
    """Text strings in all objects, plus XMP metadata packets."""
    yield from iter_object_strings(doc)
    for xref in range(1, doc.xref_length()):
        if doc.xref_get_key(xref, "Type") == ("name", "/Metadata") and doc.xref_is_stream(xref):
            yield xref, (doc.xref_stream(xref) or b"").decode("utf-8", "replace")


def flatten_pdf(
    input_path: str | Path, output_path: str | Path | None = None, *, dpi: int = 200
) -> Path:
    """Render every page, including annotations, into an image-only PDF.

    Use this after a manual sweep with an annotation tool: drawn boxes are
    burned in and no text layer, hidden content or metadata survives. The
    result is not text-searchable and is larger than the input.

    Args:
        input_path: Source PDF. Never modified.
        output_path: Destination PDF. Defaults to ``<input>_FLATTENED.pdf``.
        dpi: Render resolution.

    Returns:
        The path of the written PDF.
    """
    if not 50 <= dpi <= 1200:
        raise ValueError("dpi must be between 50 and 1200.")
    src = Path(input_path)
    dst = (
        Path(output_path) if output_path is not None else default_output_path(src, FLATTENED_SUFFIX)
    )
    check_output_path(src, dst)

    with open_pdf(src) as doc, pymupdf.open() as out:
        for page in doc:
            pix = page.get_pixmap(dpi=dpi, annots=True)
            new_page = out.new_page(width=page.rect.width, height=page.rect.height)
            new_page.insert_image(new_page.rect, pixmap=pix)
        strip_metadata(out)
        out.save(dst, garbage=4, deflate=True)
    logger.info("Flattened %s -> %s at %d dpi", src, dst, dpi)
    return dst
