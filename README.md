# redact-pdf

![Animated courtroom scene with a pointing attorney](assets/redaction-courtroom.gif)

![Python](https://img.shields.io/badge/python-3.11%2B-blue)
![License](https://img.shields.io/badge/license-AGPL--3.0-green)

**Permanent PDF redaction, with a practical workflow for manual review.**

Remove names, email addresses and other sensitive text while keeping the rest of your PDF readable and searchable. Processing stays on your computer.

```bash
redact-pdf redact contract.pdf -t "John Smith" -t "ACME"
# Writes contract_REDACTED.pdf
```

Matched text is deleted from the file and replaced with labelled black boxes. The tool also cleans metadata and hidden content, then checks the saved output for remaining matches. Text inside images needs a manual review.

## What it does, and why it matters

| It does | Why it matters |
| --- | --- |
| **Deletes matched text** from the file and puts a labelled box in its place | A black rectangle drawn in a PDF editor only covers the text. Select, copy and paste still reveal it. |
| **Matches whole words** across line breaks, end-of-line hyphens and accented spellings | A name split over two lines is otherwise missed, and a short term like "ETH" would otherwise damage "methodology". |
| **Removes email addresses by default**, with the person and organisation names found in them | `lukas.koenig@acme.ch` gives away a name and an employer that also appear elsewhere, without the address. |
| **Labels each box** `EMAIL`, `NAME`, `ORG` or `REDACTED` | Readers can still follow the document and see what kind of information was removed. |
| **Strips metadata everywhere**: document info, XMP, EXIF in photos, application data, the document ID | Author, company, edit history and photo locations are stored outside the page text, mostly where common metadata tools don't look. |
| **Redacts text outside the pages**: bookmarks, layer names, alternate text | These repeat what the pages say and survive a redaction that only looks at pages. |
| **Removes text nobody sees**: invisible OCR layers and text outside the visible page | Cropping a page hides content without deleting it, and any text extraction tool prints it. |
| **Blanks hidden image areas**: cropped images and screenshots split across pages | The whole picture stays in the file, including the part under a box drawn on the other page. |
| **Removes links, attachments and scripts**, and rewrites the whole file | Link targets expose internal addresses, and earlier versions of a page can otherwise be recovered. |
| **Turns Firefox highlights and pen blots into real redactions** | Text inside images needs a human eye. Pages stay text instead of becoming pictures, so the file stays small and searchable. |
| **Removes whole pages** with everything only they use | A page taken out of the page list can stay in the file through a bookmark or jump target. |
| **Checks its own output** and exits non-zero if anything remains | You learn about a leftover before the recipient does, and scripts can rely on the exit code. |
| **Runs locally**, with one dependency, and never overwrites the input | Sensitive documents don't leave your computer, and the original is always still there. |

## Install

Install [uv](https://docs.astral.sh/uv/getting-started/installation/), then:

```bash
uv tool install git+https://github.com/marcobertenghi/redact-pdf
redact-pdf --help
```

Requires Python 3.11+. uv can download a suitable Python automatically. The sole runtime dependency is [PyMuPDF Lite](https://pypi.org/project/pymupdf-lite/); no separate PDF tools are needed.

Update with `uv tool upgrade redact-pdf`. Uninstall with `uv tool uninstall redact-pdf`.

## Recommended workflow

### 1. Preview and redact known text

```bash
# Optional preview
redact-pdf redact in.pdf -f terms.txt --dry-run

# Write in_REDACTED.pdf
redact-pdf redact in.pdf -f terms.txt
```

Use a UTF-8 `terms.txt` with one term per line, or pass terms directly with `-t "John Smith" -t "ACME"`. Empty and comment-only files stop the command. The preview lists match counts, names inferred from emails and pages with images. Both commands warn about literal terms they couldn’t find. Check the spelling and review those terms visually.

**Keep terminal output private.** Reports and warnings can include names, email addresses and search terms, even during a dry run. Check logs and screenshots before sharing them. Use `-f` to keep terms out of your shell’s command history.

### 2. Review and mark what remains

Open `in_REDACTED.pdf` in Firefox and review the document, paying particular attention to images, signatures, logos and spelling variants.

- **Highlight** text you want removed.
- **Draw** a short blot over an image or other content. Set the pen thickness to the maximum and use one blot per item. Each stroke removes its bounding rectangle, including the pen width; separate blots leave the content between them intact.

Save as `reviewed.pdf` using **Save** (Ctrl+S), not **Print → Save to PDF**. The marks are still overlays at this point; the next step makes them permanent.

### 3. Apply marks and verify the result

```bash
redact-pdf apply-boxes reviewed.pdf --annotations-only --source in.pdf -f terms.txt
# Writes reviewed_FINAL.pdf once all checks pass
```

Repeat the terms, regexes and email options from step 1. The tool checks the final PDF for leftover matches before publishing it. `--source` recovers the names and organisations inferred from the original emails.

Use `--annotations-only` for Firefox highlights and pen strokes. Omit it for [boxes drawn into page content](docs/reference.md#apply-boxes-make-manual-boxes-real), including Xournal++ exports. If you made no manual marks, you can [verify the redacted PDF directly](docs/reference.md#verify-check-for-leftovers).

Open the final PDF and review it visually, especially words inside images.

## More ways to use it

```bash
# Write to a specific file
redact-pdf redact in.pdf shared/contract.pdf -f terms.txt

# Process a folder into another folder
redact-pdf redact ./documents ./redacted -f terms.txt

# Add a case-insensitive regex
redact-pdf redact in.pdf -r "(?i)project[- ]alpha"

# Use one label in every box instead of EMAIL, NAME and ORG
redact-pdf redact in.pdf -f terms.txt --single-label

# Remove pages (1-based numbers, lists and ranges)
redact-pdf remove-pages report.pdf 1,3,92-100
# Writes report_TRIMMED.pdf

# Render every page to an image when an image-only PDF is needed
redact-pdf flatten reviewed.pdf --dpi 300
# Writes reviewed_FLATTENED.pdf; text is no longer searchable
```

The input is never overwritten. For `redact`, `apply-boxes`, and `remove-pages`, an output is published only after its checks pass. A failed run leaves any existing destination unchanged; do not mistake it for a new result. Batch redaction skips files ending in `_REDACTED`.

## Matching and defaults

- **Terms match whole words, ignoring case.** `-t "ETH"` matches "ETH", "eth" and the "ETH" in "ETH-Zurich", while preserving "methodology", "Whether" and "ethz". Accented Unicode text, line breaks and end-of-line hyphenation are supported.
- **Regexes follow the pattern you provide.** Add `(?i)` for case-insensitive matching. Use a regex for intentional substring matching, such as `-r "(?i)Smith"` to match within "Smithson".
- **Email detection handles common line wraps** around `@` and dots. Check the report for inferred names that are also ordinary words. Disable inference with `--no-email-names` or `--no-email-domains`. Use `--no-email` to keep email addresses too.
- **Comments and forms are merged into the page** before automatic redaction, so they are no longer editable. The [`--keep-annotations` option](docs/reference.md#comments-and-form-fields) has different redaction coverage.

If a label matches a search rule, the tool uses a safe fallback. Verification flags matching text even when it looks like a label.

For all options, label customization, exit codes and cleanup details, see the [command reference](docs/reference.md) or run `redact-pdf COMMAND --help`.

## Limits

Text inside images and text converted to vector outlines need manual review. Letter-spaced text, unlisted spelling variants and obfuscated emails may also be missed. Encrypted PDFs must be decrypted first.

`redact`, `apply-boxes` and `remove-pages` also clean hidden parts of cropped images and scans shared across pages. This excludes inline images and stencil masks. Embedded image metadata is cleaned only for JPEGs. See [limitations](docs/reference.md#limitations) for details.

**Always review the final document before sharing.** Automated redaction removes known matches; surrounding context can still identify a person or organisation.

## Development

```bash
git clone https://github.com/marcobertenghi/redact-pdf
cd redact-pdf
uv sync
uv run pytest
```

See the [development guide](docs/development.md) for linting, type checks, project structure and contribution notes.

## License

[GNU AGPL-3.0-or-later](LICENSE). PyMuPDF is available under the AGPL or a separate commercial license from Artifex.
