"""Position-based matching, Unicode case, word boundaries and email domains."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import patch

import pymupdf
import pytest

from redact_pdf import redact_pdf, verify_pdf
from redact_pdf.matching import TERM, PageText, email_domain_term, redact_text, term_matcher
from tests.conftest import page_text


def make_pdf(path: Path, *pages: list[str], spacing: int = 15, unicode: bool = False) -> Path:
    """One page per argument, one text line per string.

    ``unicode=True`` uses a font that can write combining accents (U+0308);
    the default Helvetica replaces them with another character.
    """
    with pymupdf.open() as doc:
        for lines in pages:
            page = doc.new_page()
            font = "helv"
            if unicode:
                font = "uni"
                page.insert_font(fontname=font, fontbuffer=pymupdf.Font("cjk").buffer)
            for n, line in enumerate(lines):
                page.insert_text((72, 100 + spacing * n), line, fontsize=12, fontname=font)
        doc.save(path)
    return path


def test_case_insensitive_beyond_ascii(tmp_path: Path) -> None:
    src = make_pdf(tmp_path / "in.pdf", ["Signed: MÜLLER, müller and Müller."])
    out = tmp_path / "out.pdf"
    report = redact_pdf(src, out, ["Müller"], emails=False, label=None)
    assert report.hits[1] == {"Müller": 3}
    assert "ller" not in page_text(out).lower()
    assert report.is_clean
    assert verify_pdf(src, ["müller"], emails=False) == {1: ["müller"]}


def test_regex_word_boundaries_are_kept(tmp_path: Path) -> None:
    src = make_pdf(tmp_path / "in.pdf", ["Ann wrote the Annual report for Ann."])
    out = tmp_path / "out.pdf"
    report = redact_pdf(src, out, patterns=[r"\bAnn\b"], emails=False, label=None)
    assert report.hits[1] == {"Ann": 2}
    assert "wrote the Annual report for" in page_text(out)


def test_regex_is_case_sensitive_as_written(tmp_path: Path) -> None:
    src = make_pdf(tmp_path / "in.pdf", ["ABC-123 and abc-456"])
    out = tmp_path / "out.pdf"
    report = redact_pdf(src, out, patterns=[r"ABC-\d+"], emails=False, label=None)
    assert report.hits[1] == {"ABC-123": 1}
    assert "abc-456" in page_text(out)


def test_term_across_line_break(tmp_path: Path) -> None:
    src = make_pdf(tmp_path / "in.pdf", ["Letter from John", "Smith, Berlin"])
    out = tmp_path / "out.pdf"
    report = redact_pdf(src, out, ["John Smith"], emails=False, label=None)
    assert report.hits[1] == {"John Smith": 1}
    text = page_text(out)
    assert "John" not in text and "Smith" not in text
    assert "Letter from" in text and "Berlin" in text


@pytest.mark.parametrize("spacing", [15, 24])  # 24: MuPDF splits the lines into two blocks
def test_hyphenated_term_across_lines(tmp_path: Path, spacing: int) -> None:
    src = make_pdf(tmp_path / "in.pdf", ["Contract with Mül-", "ler GmbH"], spacing=spacing)
    out = tmp_path / "out.pdf"
    report = redact_pdf(src, out, ["Müller"], emails=False, label=None)
    assert report.hits[1] == {"Müller": 1}
    text = page_text(out)
    assert "Mül" not in text and "ler" not in text
    assert "GmbH" in text


def test_neighbouring_text_survives(tmp_path: Path) -> None:
    src = make_pdf(tmp_path / "in.pdf", ["xJohn Smithx and John Smith, more"])
    out = tmp_path / "out.pdf"
    report = redact_pdf(src, out, ["John Smith"], emails=False, label=None)
    assert report.hits[1] == {"John Smith": 1}
    assert "xJohn Smithx and" in page_text(out)
    assert "more" in page_text(out)


def test_literal_terms_leave_longer_words_intact(tmp_path: Path) -> None:
    src = make_pdf(
        tmp_path / "in.pdf",
        ["ETH eth Eth ETH-Zurich (ETH), _ETH_", "methodology Whether ethz ETH2 2ETH"],
    )
    out = tmp_path / "out.pdf"
    report = redact_pdf(src, out, ["ETH"], emails=False, label=None)
    assert report.hits[1] == {"ETH": 6}
    assert "methodology Whether ethz ETH2 2ETH" in page_text(out)
    assert "Zurich" in page_text(out)
    assert report.is_clean
    assert verify_pdf(out, ["ETH"], emails=False) == {}


def test_whole_word_matching_outside_pages(tmp_path: Path) -> None:
    src = make_pdf(tmp_path / "in.pdf", ["methodology Whether"])
    with pymupdf.open(src) as doc:
        doc.set_toc([[1, "ETH: methodology Whether", 1]])
        doc.add_ocg("ETH methodology Whether")
        doc.saveIncr()
    out = tmp_path / "out.pdf"
    assert verify_pdf(src, ["ETH"], emails=False) == {0: ["ETH"]}
    report = redact_pdf(src, out, ["ETH"], emails=False)
    assert report.hits == {}
    assert report.bookmarks == 1
    with pymupdf.open(out) as doc:
        assert doc.get_toc()[0][1] == "REDACTED: methodology Whether"
        assert next(iter(doc.get_ocgs().values()))["name"] == "REDACTED methodology Whether"
    assert report.is_clean


def test_regex_can_still_match_inside_words(tmp_path: Path) -> None:
    src = make_pdf(tmp_path / "in.pdf", ["methodology Whether ETH"])
    out = tmp_path / "out.pdf"
    report = redact_pdf(src, out, patterns=[r"(?i)eth"], emails=False, label=None)
    assert sum(report.hits[1].values()) == 3
    assert "methodology" not in page_text(out)
    assert "Whether" not in page_text(out)
    assert report.is_clean


def test_overlapping_matches_are_counted_once(tmp_path: Path) -> None:
    src = make_pdf(tmp_path / "in.pdf", ["Mail john.smith@acme.de now"])
    out = tmp_path / "out.pdf"
    report = redact_pdf(src, out, ["Smith"], email_domains=False)
    # "smith" lies inside the email; one box, one count
    assert report.hits[1] == {"john.smith@acme.de": 1}
    assert "Mail" in page_text(out) and "now" in page_text(out)


def test_redact_text_does_not_nest_labels() -> None:
    matchers = [term_matcher("act"), term_matcher("Smith")]
    text, counts = redact_text("Smith: REDACTED act", matchers, {TERM: "REDACTED"})
    assert text == "REDACTED: REDACTED REDACTED"
    assert counts == {"Smith": 1, "act": 1}


def test_whole_word_term() -> None:
    m = term_matcher("acme")
    found = [x.group(0) for x in m.pattern.finditer("www.acme.com ACME-Group acmeplex _acme_")]
    assert found == ["acme", "ACME", "acme"]


@pytest.mark.parametrize("text", ["éETH", "ETHé", "e\u0308ETH", "ETH\u0308"])
def test_term_boundaries_include_unicode_letters_and_accents(text: str) -> None:
    assert term_matcher("ETH").pattern.search(text) is None


@pytest.mark.parametrize(
    ("address", "term"),
    [
        ("john@apple.com", "apple"),
        ("John@Apple.COM", "apple"),
        ("a@mail.acme.co.uk", "acme"),
        ("a@acme.com.au", "acme"),
        ("a@uni-zuerich.ch", "uni-zuerich"),
        ("a@sub.dept.example-corp.de", "example-corp"),
        ("a@co.uk", "co"),
        ("a@gmail.com", None),
        ("a@web.de", None),
        ("a@me.com", None),
        ("a@bluewin.ch", None),
        ("a@example.org", None),
        ("a@x.com", None),
    ],
)
def test_email_domain_term(address: str, term: str | None) -> None:
    assert email_domain_term(address) == term


@pytest.mark.parametrize(
    "lines",
    [
        ["jane.parker@", "acme.ch"],
        ["jane.parker", "@acme.ch"],
        ["jane.", "parker@acme.ch"],
        ["jane", ".parker@acme.ch"],
        ["jane.parker@acme.", "ch"],
        ["jane.parker@acme", ".ch"],
        ["jane.", "parker@", "acme.", "ch"],
    ],
)
def test_wrapped_email_matches_and_infers_across_pages(tmp_path: Path, lines: list[str]) -> None:
    address = "jane.parker@acme.ch"
    src = make_pdf(tmp_path / "mail.pdf", ["Parker at ACME"], ["Before", *lines, "After"])
    assert verify_pdf(src) == {2: [address]}
    preview = redact_pdf(src, dry_run=True)
    report = redact_pdf(src, label=None)
    assert preview.hits == report.hits == {1: {"parker": 1, "acme": 1}, 2: {address: 1}}
    assert preview.domain_terms == report.domain_terms == {"acme": address}
    assert preview.name_terms == report.name_terms == {address: ["jane parker", "jane", "parker"]}
    assert page_text(report.output).split() == ["at", "Before", "After"]
    reviewed = make_pdf(tmp_path / "reviewed.pdf", ["Parker at ACME"])
    assert verify_pdf(reviewed, source=src) == {1: ["acme", "parker"]}


def test_wrapped_email_respects_neighbouring_sentences_and_opt_out(tmp_path: Path) -> None:
    src = make_pdf(
        tmp_path / "mail.pdf",
        ["Thanks.", "jane.parker@acme.ch.", "Next paragraph.", "jo@", "sample.ch"],
    )
    report = redact_pdf(src, label=None)
    assert report.hits == {1: {"jane.parker@acme.ch": 1, "jo@sample.ch": 1}}
    text = page_text(report.output)
    assert "Thanks." in text and "Next paragraph." in text
    disabled = redact_pdf(src, terms=["Thanks"], emails=False)
    assert "jo@\nsample.ch" in page_text(disabled.output)
    assert verify_pdf(src, patterns=[r"jo@sample\.ch"], emails=False) == {}


def test_wrapped_email_display_name_and_page_boundary(tmp_path: Path) -> None:
    src = make_pdf(
        tmp_path / "mail.pdf", ["From: Ada Fraser <af@", "acme.ch>", "other@"], ["abc.ch"]
    )
    report = redact_pdf(src)
    assert report.name_terms == {"af@acme.ch": ["Ada Fraser", "Ada", "Fraser"]}
    assert report.domain_terms == {"acme": "af@acme.ch"}
    assert "Fraser" not in page_text(report.output)


def test_domain_from_later_page_redacts_earlier_page(tmp_path: Path) -> None:
    src = make_pdf(
        tmp_path / "in.pdf",
        ["ACME-Group, see www.acme.com", "Acmeplex is unrelated"],
        ["Contact: jane@acme.com", "Private: joe@gmail.com about Gmail"],
    )
    out = tmp_path / "out.pdf"
    report = redact_pdf(src, out, label=None)
    assert report.domain_terms == {"acme": "jane@acme.com"}
    assert report.hits[1] == {"acme": 2}
    assert report.hits[2] == {"jane@acme.com": 1, "joe@gmail.com": 1}
    text = page_text(out)
    assert "acme" not in text.replace("Acmeplex", "").lower()
    assert "Acmeplex is unrelated" in text
    assert "about Gmail" in text  # mail providers are not redacted
    assert report.is_clean


def test_email_domains_can_be_disabled(tmp_path: Path) -> None:
    src = make_pdf(tmp_path / "in.pdf", ["ACME AG, jane@acme.com"])
    out = tmp_path / "out.pdf"
    report = redact_pdf(src, out, email_domains=False)
    assert report.domain_terms == {}
    assert "ACME AG" in page_text(out)


def test_domain_from_bookmark(tmp_path: Path) -> None:
    src = tmp_path / "in.pdf"
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), "Initech quarterly report")
        doc.set_toc([[1, "Questions: bill@initech.com", 1]])
        doc.save(src)
    report = redact_pdf(src, tmp_path / "out.pdf")
    assert report.domain_terms == {"initech": "bill@initech.com"}
    assert report.hits[1] == {"initech": 1}


DECOMPOSED = "Körnich"  # "o" + combining diaeresis, looks like "Körnich"


@pytest.mark.parametrize(
    ("in_pdf", "term"),
    [("Körnich", "Körnich"), (DECOMPOSED, "Körnich"), ("Körnich", DECOMPOSED)],
    ids=["both-composed", "pdf-decomposed", "term-decomposed"],
)
def test_umlaut_in_either_unicode_form(tmp_path: Path, in_pdf: str, term: str) -> None:
    src = make_pdf(tmp_path / "in.pdf", [f"An: Lukas {in_pdf}, Bern"], unicode=True)
    assert DECOMPOSED not in in_pdf or DECOMPOSED in page_text(src)  # fixture check
    out = tmp_path / "out.pdf"
    report = redact_pdf(src, out, [f"Lukas {term}"], emails=False, label=None)
    assert sum(report.hits[1].values()) == 1
    assert "rnich" not in page_text(out)
    assert "An:" in page_text(out) and "Bern" in page_text(out)
    assert report.is_clean


def test_verify_uses_source_annotation_appearances(tmp_path: Path) -> None:
    src = make_pdf(tmp_path / "source.pdf", ["Contact details"])
    with pymupdf.open(src) as doc:
        page = doc[0]
        page.add_freetext_annot(pymupdf.Rect(72, 140, 400, 190), "jo@acmecorp.ch")
        doc.saveIncr()
    reviewed = make_pdf(tmp_path / "reviewed.pdf", ["AcmeCorp"])
    assert verify_pdf(reviewed, source=src) == {1: ["acmecorp"]}
    # MuPDF can extract a FreeText appearance even while the annotation is interactive.
    kept = redact_pdf(src, tmp_path / "kept.pdf", keep_annotations=True)
    assert verify_pdf(reviewed, source=src, keep_annotations=True) == {1: sorted(kept.domain_terms)}


def test_verify_hyphenated_text_preserves_match_priority(tmp_path: Path) -> None:
    src = make_pdf(tmp_path / "hyphen.pdf", ["Ask Mül-", "ler today."], spacing=24)
    # Both variants cover the same source characters. The original spelling wins.
    assert verify_pdf(src, ["Müller"], [r"Mül-\s+ler"], emails=False) == {1: ["Mül- ler"]}
    assert verify_pdf(src, ["Müller"], emails=False) == {1: ["Müller"]}


def test_sparse_redaction_builds_geometry_only_for_candidate_pages(tmp_path: Path) -> None:
    src = make_pdf(
        tmp_path / "sparse.pdf",
        ["Mül-", "ler"],
        ["No matches here"],
        ["ACME"],
        ["Contact: jj@acme.ch"],
    )
    with patch("redact_pdf.core.PageText", wraps=PageText) as geometry:
        report = redact_pdf(src, terms=["Müller"])
    assert geometry.call_count == 3
    assert report.hits == {1: {"Müller": 1}, 3: {"acme": 1}, 4: {"jj@acme.ch": 1}}
    assert report.is_clean
    assert "No matches here" in page_text(report.output)


def test_preview_counts_terms_in_bookmarks_layers_and_hyphenated_text(tmp_path: Path) -> None:
    src = make_pdf(tmp_path / "original.pdf", ["Mül-", "ler"], ["Acme"])
    with pymupdf.open(src) as doc:
        doc.set_toc([[1, "Reference to jj@acme.ch", 1]])
        doc.add_ocg("Falcon")
        doc.saveIncr()
    terms = ["Müller", "Reference", "Falcon", "Missing"]
    preview = redact_pdf(src, terms=terms, dry_run=True)
    assert preview.dry_run and not preview.is_clean
    assert not preview.output.exists()
    report = redact_pdf(src, terms=terms)
    assert preview.hits == report.hits == {1: {"Müller": 1}, 2: {"acme": 1}}
    assert preview.bookmarks == report.bookmarks == 1
    assert preview.hidden_text == report.hidden_text == {"Falcon": 1}
    assert preview.unmatched_terms == report.unmatched_terms == {"Missing"}
