from __future__ import annotations

from pathlib import Path

import pymupdf
import pytest

from redact_pdf.cli import EXIT_ERROR, EXIT_LEFTOVERS, EXIT_OK, main
from tests.conftest import page_text


def test_redact_and_verify(sample_pdf: Path, tmp_path: Path) -> None:
    out = tmp_path / "out.pdf"
    assert main(["redact", str(sample_pdf), str(out), "-t", "John Smith"]) == EXIT_OK
    assert "John Smith" not in page_text(out)
    assert main(["verify", str(out), "-t", "John Smith"]) == EXIT_OK
    assert main(["verify", str(sample_pdf), "-t", "John Smith"]) == EXIT_LEFTOVERS


def test_emails_and_their_names_by_default(sample_pdf: Path, tmp_path: Path) -> None:
    out = tmp_path / "out.pdf"
    assert main(["redact", str(sample_pdf), str(out)]) == EXIT_OK
    assert "@" not in page_text(out)
    assert "Smith" not in page_text(out)  # from john.smith@acme.de
    assert main(["redact", str(sample_pdf), str(out), "--no-email-names"]) == EXIT_OK
    assert "John Smith" in page_text(out)


def test_no_email_flag(sample_pdf: Path, tmp_path: Path) -> None:
    out = tmp_path / "out.pdf"
    assert main(["redact", str(sample_pdf), str(out), "-t", "Contract", "--no-email"]) == EXIT_OK
    assert "john.smith@acme.de" in page_text(out)
    assert main(["redact", str(sample_pdf), str(out), "--no-email"]) == EXIT_ERROR


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig"])
def test_terms_file(sample_pdf: Path, tmp_path: Path, encoding: str) -> None:
    terms = tmp_path / "terms.txt"
    terms.write_text("ACME GmbH\n", encoding=encoding)
    out = tmp_path / "out.pdf"
    args = ["-f", str(terms), "--no-email"]
    assert main(["verify", str(sample_pdf), *args]) == EXIT_LEFTOVERS
    assert main(["redact", str(sample_pdf), str(out), *args]) == EXIT_OK
    assert "ACME" not in page_text(out)
    assert "john.smith@acme.de" in page_text(out)
    assert main(["verify", str(out), *args]) == EXIT_OK


@pytest.mark.parametrize("contents", ["", "\ufeff  # comment\n \t\n"])
@pytest.mark.parametrize("command", ["redact", "verify", "apply-boxes"])
def test_empty_terms_file_is_an_error(
    sample_pdf: Path,
    tmp_path: Path,
    contents: str,
    command: str,
    capsys: pytest.CaptureFixture[str],
) -> None:
    terms = tmp_path / "terms.txt"
    terms.write_text(contents, encoding="utf-8")
    args = [command, str(sample_pdf), "-f", str(terms)]
    if command == "apply-boxes":
        args.extend(["--source", str(sample_pdf)])
    assert main(args) == EXIT_ERROR
    error = capsys.readouterr().err
    assert "No terms" in error and str(terms) in error
    assert list(tmp_path.glob("*.pdf")) == [sample_pdf]


@pytest.mark.parametrize("from_file", [False, True], ids=["term-option", "terms-file"])
def test_literal_terms_match_whole_words(tmp_path: Path, from_file: bool) -> None:
    src = tmp_path / "in.pdf"
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((72, 72), "ETH methodology Whether")
        doc.save(src)
    args = ["-t", "ETH"]
    if from_file:
        terms = tmp_path / "terms.txt"
        terms.write_text("ETH\n", encoding="utf-8")
        args = ["-f", str(terms)]
    out = tmp_path / "out.pdf"
    assert main(["verify", str(src), *args, "--no-email"]) == EXIT_LEFTOVERS
    assert main(["redact", str(src), str(out), *args, "--no-email"]) == EXIT_OK
    assert "methodology Whether" in page_text(out)
    assert "ETH" not in page_text(out)
    assert main(["verify", str(out), *args, "--no-email"]) == EXIT_OK


def test_batch_directory(sample_pdf: Path, tmp_path: Path) -> None:
    out_dir = tmp_path / "redacted"
    code = main(["redact", str(sample_pdf.parent), str(out_dir), "-t", "John Smith"])
    assert code == EXIT_OK
    assert (out_dir / "sample_REDACTED.pdf").is_file()


def test_flatten(sample_pdf: Path, tmp_path: Path) -> None:
    out = tmp_path / "flat.pdf"
    assert main(["flatten", str(sample_pdf), str(out), "--dpi", "72"]) == EXIT_OK
    assert out.is_file()


def test_errors_return_exit_code(sample_pdf: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["redact", str(sample_pdf), str(sample_pdf), "-t", "x"]) == EXIT_ERROR
    assert "error:" in capsys.readouterr().err


@pytest.mark.parametrize("command", ["redact", "apply-boxes", "remove-pages", "flatten"])
@pytest.mark.parametrize("problem", ["missing", "invalid", "encrypted", "same-path"])
def test_document_errors_preserve_input_and_return_error(
    sample_pdf: Path,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
    command: str,
    problem: str,
) -> None:
    """All writing commands share input protection and document error handling."""
    src = tmp_path / "input.pdf"
    dst = tmp_path / "output.pdf"
    if problem == "invalid":
        src.write_bytes(b"Not a PDF")
    elif problem == "encrypted":
        with pymupdf.open(sample_pdf) as doc:
            doc.save(src, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="pw", owner_pw="pw")
    elif problem == "same-path":
        src = sample_pdf
        dst = src
    before = src.read_bytes() if src.exists() else None
    args = [command, str(src)]
    if command == "remove-pages":
        args.append("1")
    args.append(str(dst))

    assert main(args) == EXIT_ERROR
    error = capsys.readouterr().err
    assert "error:" in error
    if problem == "invalid":
        assert "Could not open" in error
    elif problem == "encrypted":
        assert "password protected" in error
    elif problem == "same-path":
        assert "Output must differ from input" in error
    else:
        assert str(src) in error
    if before is not None:
        assert src.read_bytes() == before
    if dst != src:
        assert not dst.exists()


def test_invalid_regex_is_rejected(sample_pdf: Path, tmp_path: Path) -> None:
    with pytest.raises(SystemExit):
        main(["redact", str(sample_pdf), str(tmp_path / "o.pdf"), "-r", "("])


def test_output_is_optional(sample_pdf: Path) -> None:
    assert main(["redact", str(sample_pdf)]) == EXIT_OK
    assert sample_pdf.with_name("sample_REDACTED.pdf").is_file()


def test_batch_in_place_skips_previous_outputs(sample_pdf: Path) -> None:
    folder = str(sample_pdf.parent)
    assert main(["redact", folder]) == EXIT_OK
    assert main(["redact", folder]) == EXIT_OK  # second run must not create *_REDACTED_REDACTED
    names = sorted(p.name for p in sample_pdf.parent.glob("*.pdf"))
    assert names == ["sample.pdf", "sample_REDACTED.pdf"]


def test_output_directory_for_single_file(sample_pdf: Path, tmp_path: Path) -> None:
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    assert main(["redact", str(sample_pdf), str(out_dir)]) == EXIT_OK
    assert (out_dir / "sample_REDACTED.pdf").is_file()


def test_flatten_output_is_optional(sample_pdf: Path) -> None:
    assert main(["flatten", str(sample_pdf), "--dpi", "72"]) == EXIT_OK
    assert sample_pdf.with_name("sample_FLATTENED.pdf").is_file()


def test_email_domains_flag(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    src = tmp_path / "in.pdf"
    with pymupdf.open() as doc:
        doc.new_page().insert_text((72, 72), "ACME AG, jane@acme.com")
        doc.save(src)
    out = tmp_path / "out.pdf"
    assert main(["redact", str(src), str(out)]) == EXIT_OK
    assert "email domains: 'acme' (from jane@acme.com)" in capsys.readouterr().out
    assert "ACME" not in page_text(out)
    assert main(["redact", str(src), str(out), "--no-email-domains"]) == EXIT_OK
    assert "ACME AG" in page_text(out)


def test_verify_reports_text_outside_pages(
    sample_pdf: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert main(["verify", str(sample_pdf), "-t", "John Smith"]) == 1
    assert "outside page text: John Smith" in capsys.readouterr().out


def test_verify_uses_source_after_manual_edits(sample_pdf: Path, tmp_path: Path) -> None:
    before = sample_pdf.read_bytes()
    reviewed = tmp_path / "reviewed.pdf"
    assert main(["redact", str(sample_pdf), str(reviewed)]) == EXIT_OK
    check = ["verify", str(reviewed), "--source", str(sample_pdf)]
    assert main(check) == EXIT_OK
    with pymupdf.open(reviewed) as doc:
        doc[0].insert_text((72, 400), "Ask Smith.")
        doc.add_ocg("Acme")
        doc.saveIncr()
    assert main(["verify", str(reviewed)]) == EXIT_OK
    assert main(check) == EXIT_LEFTOVERS
    assert main([*check, "--no-email-names"]) == EXIT_LEFTOVERS  # layer name
    assert main([*check, "--no-email-domains"]) == EXIT_LEFTOVERS  # page text
    assert main([*check, "--no-email-domains", "--no-email-names"]) == EXIT_OK
    assert main([*check, "--no-email", "-t", "Missing"]) == EXIT_OK
    assert main([*check, "--no-email", "-t", "Smith"]) == EXIT_LEFTOVERS
    assert main(["verify", str(reviewed), "--source", str(tmp_path / "missing.pdf")]) == EXIT_ERROR
    assert sample_pdf.read_bytes() == before


def test_missing_terms_warn_without_failing(
    sample_pdf: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    with pymupdf.open(sample_pdf) as doc:
        doc.set_toc([[1, "BookmarkOnly", 1]])
        doc.add_ocg("LayerOnly")
        doc.saveIncr()
    terms = tmp_path / "terms.txt"
    terms.write_text("John Smith\nJohn\nBookmarkOnly\nLayerOnly\nACMEE\n", encoding="utf-8")
    assert main(["redact", str(sample_pdf), "-f", str(terms), "-t", "Missing"]) == EXIT_OK
    error = capsys.readouterr().err
    assert "no matches for these terms: 'ACMEE', 'Missing'" in error
    assert "John" not in error and "Only" not in error
    assert main(["verify", str(sample_pdf), "-t", "  ", "--no-email"]) == EXIT_ERROR


def test_dry_run_previews_without_writing(
    sample_pdf: Path, tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    dst = tmp_path / "prior.pdf"
    dst.write_bytes(b"prior export")
    before = sample_pdf.read_bytes()
    args = ["--dry-run", "-t", "Contract", "-t", "Absent"]
    assert main(["redact", str(sample_pdf), str(dst), *args]) == EXIT_OK
    output = capsys.readouterr()
    assert "Dry run" in output.out and "2 pages" in output.out
    assert "names from john.smith@acme.de" in output.out
    assert "pages with images: 1" in output.out
    assert "'Contract' x1" in output.out
    assert "Absent" in output.err
    assert dst.read_bytes() == b"prior export"
    assert sample_pdf.read_bytes() == before
    assert not list(tmp_path.glob(".redact-pdf-*"))


def test_batch_dry_run_does_not_create_output_directory(sample_pdf: Path, tmp_path: Path) -> None:
    dst = tmp_path / "absent"
    assert main(["redact", str(sample_pdf.parent), str(dst), "--dry-run"]) == EXIT_OK
    assert not dst.exists()
