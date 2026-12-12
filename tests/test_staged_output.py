"""Check that commands never publish an unverified candidate."""

from pathlib import Path
from unittest.mock import patch

import pytest

from redact_pdf.cli import EXIT_ERROR, EXIT_LEFTOVERS, EXIT_OK, main
from redact_pdf.document import RedactionError
from tests.conftest import page_text
from tests.test_matching import make_pdf


@pytest.mark.parametrize("existing", [False, True])
def test_redact_holds_candidate_until_verified(tmp_path: Path, existing: bool) -> None:
    src = make_pdf(tmp_path / "source.pdf", ["NEEDLE and safe text"])
    dst = tmp_path / "shared.pdf"
    before = b"prior export" if existing else None
    if before is not None:
        dst.write_bytes(before)

    def reject(candidate: Path, *_: object) -> dict[int, list[str]]:
        assert candidate != dst
        assert "safe text" in page_text(candidate)
        assert (dst.read_bytes() if dst.exists() else None) == before
        return {1: ["unresolved"]}

    with patch("redact_pdf.core._verify", side_effect=reject):
        assert main(["redact", str(src), str(dst), "-t", "NEEDLE"]) == EXIT_LEFTOVERS
    assert (dst.read_bytes() if dst.exists() else None) == before
    assert not list(tmp_path.glob(".redact-pdf-*"))

    assert main(["redact", str(src), str(dst), "-t", "NEEDLE"]) == EXIT_OK
    assert "safe text" in page_text(dst)
    assert "NEEDLE" not in page_text(dst)
    assert not list(tmp_path.glob(".redact-pdf-*"))


def test_incomplete_image_check_cannot_publish(tmp_path: Path) -> None:
    src = make_pdf(tmp_path / "source.pdf", ["NEEDLE and safe text"])
    dst = tmp_path / "shared.pdf"
    with patch(
        "redact_pdf.core.hidden_image_pages",
        side_effect=RedactionError("Could not verify an image"),
    ):
        assert main(["redact", str(src), str(dst), "-t", "NEEDLE"]) == EXIT_ERROR
        assert main(["verify", str(src), "-t", "NEEDLE"]) == EXIT_ERROR
    assert not dst.exists()
    assert not list(tmp_path.glob(".redact-pdf-*"))


def test_remove_pages_with_failed_check_preserves_destination(tmp_path: Path) -> None:
    src = make_pdf(tmp_path / "source.pdf", ["First"], ["Second"])
    dst = tmp_path / "shared.pdf"
    dst.write_bytes(b"prior export")
    with patch("redact_pdf.pages._orphaned_pages", return_value=1):
        assert main(["remove-pages", str(src), "1", str(dst)]) == EXIT_LEFTOVERS
    assert dst.read_bytes() == b"prior export"
    assert not list(tmp_path.glob(".redact-pdf-*"))


def test_remove_pages_rejects_remaining_image_data(split_scan: Path, tmp_path: Path) -> None:
    dst = tmp_path / "shared.pdf"
    dst.write_bytes(b"prior export")
    with patch("redact_pdf.pages.blank_hidden_image_areas", return_value=0):
        assert main(["remove-pages", str(split_scan), "1", str(dst)]) == EXIT_LEFTOVERS
    assert dst.read_bytes() == b"prior export"
    assert not list(tmp_path.glob(".redact-pdf-*"))


def test_hidden_image_decode_error_is_not_treated_as_clean(
    sample_pdf: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    import pymupdf

    visible = pymupdf.Rect(0, 0, 0.5, 1)
    with (
        patch("redact_pdf.images._placements", return_value={42: [(1, visible)]}),
        patch("redact_pdf.images._smask", return_value=None),
        patch("redact_pdf.images._load", side_effect=RuntimeError("could not decode")),
    ):
        assert main(["verify", str(sample_pdf)]) == EXIT_ERROR
    assert "Could not verify hidden areas" in capsys.readouterr().err


def test_unmarked_review_skips_cleanup(sample_pdf: Path, tmp_path: Path) -> None:
    dst = tmp_path / "shared.pdf"
    dst.write_bytes(b"previous")
    with patch("redact_pdf.boxes.clean_and_save") as cleanup:
        assert (
            main(["apply-boxes", str(sample_pdf), str(dst), "--annotations-only"]) == EXIT_LEFTOVERS
        )
        cleanup.assert_not_called()
    assert dst.read_bytes() == b"previous"
