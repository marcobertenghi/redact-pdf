# Command reference

Detailed options, matching rules and cleanup behavior. For installation and the recommended workflow, see the [README](../README.md). Run `redact-pdf COMMAND --help` for help in your terminal.

## `redact`: remove matches and metadata

```bash
# Email addresses and metadata only -> in_REDACTED.pdf
redact-pdf redact in.pdf

# Plus literal terms
redact-pdf redact in.pdf -t "John Smith" -t "ACME GmbH"

# Preview matches without writing a PDF
redact-pdf redact in.pdf -f terms.txt --dry-run

# Terms from a file (see examples/terms.example.txt)
redact-pdf redact in.pdf -f terms.txt

# Extra regular expressions, e.g. German IBANs
redact-pdf redact in.pdf -r "DE\d{2}(?: ?\d{4}){4} ?\d{2}"

# Choose the output name yourself
redact-pdf redact in.pdf shared/contract.pdf -f terms.txt

# Every PDF in a folder -> *_REDACTED.pdf next to each file
redact-pdf redact ./documents -f terms.txt

# ...or into another folder
redact-pdf redact ./documents ./redacted -f terms.txt
```

| Option | Description |
| --- | --- |
| `OUTPUT` | Optional. File or directory. Default: `<input>_REDACTED.pdf` next to the input. |
| `--dry-run` | Preview matches for a file or folder. Existing outputs are left untouched. |
| `-t, --term TEXT` | Literal text to match as whole words, case-insensitive. Repeatable. |
| `-f, --terms-file FILE` | UTF-8 with or without a byte order mark (BOM). Use one term per line. Blank lines and lines starting with `#` are ignored. |
| `-r, --regex PATTERN` | Regular expression to match. Repeatable. |
| `--no-email` | Don't redact email addresses (they are redacted by default). |
| `--no-email-domains` | Don't redact organisation names taken from email domains (see below). |
| `--no-email-names` | Don't redact person names taken from email addresses (see below). |
| `--label TEXT` | Text inside the boxes of your terms and regexes. Default: `REDACTED`. See [labels](#labels). |
| `--single-label` | Use the `--label` text in every box instead of `EMAIL`, `NAME` and `ORG`. |
| `--no-label` | Plain black boxes. |
| `--keep-annotations` | Keep comments and form fields interactive (see below). |
| `--no-scrub` | Keep links, attachments, scripts and [hidden text](#hidden-text). Matches in hidden text are still redacted. |

Terms are matched case-insensitively, for accented letters too (`Müller` also finds `MÜLLER`). Accented letters match however the PDF stores them: `ö` as one character or as `o` plus a combining accent, which looks identical but is different text. A space in a term matches any whitespace, including a line break, and words hyphenated at the end of a line are found (`Mül-` / `ler`). Terms match as **whole words**: `-t "ETH"` removes "ETH", "eth" and "ETH-Zurich", but leaves "methodology", "Whether" and "ethz" intact. Letters, digits and combining accents prevent a word boundary; punctuation and underscores separate words. This applies to `-t`, term files and `verify`, including text outside the pages. Listing both `John Smith` and `Smith` works as expected.

Regular expressions are applied as written: they are case-sensitive unless you add `(?i)`, and `\b` word boundaries are respected (`-r "\bAnn\b"` leaves "Annual" alone).

For intentional matching inside longer words, use a regular expression: `-r "(?i)Smith"` also removes the "Smith" in "Smithson".

The command replaces an existing output only after verification succeeds. Batch mode skips files ending in `_REDACTED`.

### Preview and unmatched terms

Use `--dry-run` to review page matches, inferred names and organisations, bookmarks, other PDF strings and pages with images. The preview examines strings before cleanup, so it can include metadata or links that cleanup later removes. It skips writing and final verification.

Both preview and redaction warn if a literal from `-t` or `-f` has no match. A shorter term inside a longer match still counts as found. Warnings are advisory and leave the exit code alone. Check for typos, alternate spellings and text stored in images.

If you supply `-f`, the file must contain at least one term. An empty or comment-only file stops `redact`, `verify` and `apply-boxes` with exit code 2, even when other rules are enabled. Omit `-f` to use the other rules alone.

Treat terminal output and captured logs as sensitive. Reports, warnings and verification results can contain the original text you’re removing.

### Labels

Each box says what kind of text it replaced:

| What was matched | Label |
| --- | --- |
| Your terms (`-t`, `-f`) and regexes (`-r`) | `REDACTED`, or the `--label` text |
| Email addresses | `EMAIL` |
| Person names taken from email addresses | `NAME` |
| Organisation names taken from email domains | `ORG` |

The same labels replace matches in bookmarks and other text outside the pages. Where several kinds match the same text, the longest match decides, and among equal ones your own term: listing `Acme` yourself labels it `REDACTED` even if it is also found from an email domain.

A label is drawn only if it fits its box at a readable size; otherwise the box stays plain black. `--single-label` puts the `--label` text in every box, and `--no-label` leaves all boxes plain. If a search rule matches a label, the tool substitutes `REDACTED` when safe. Otherwise it uses a plain box and replaces matches outside the pages with `***` or an empty string. Verification reports matching text even when it looks like a label. This can flag labels in older files.

### Built-in email detection

Email addresses are matched with a pragmatic pattern (`redact_pdf.EMAIL_PATTERN`) that handles what appears in real documents: dots, `+tags`, hyphens and underscores, subdomains (`mail.example.co.uk`), uppercase, and non-ASCII letters (`jürgen.müller@beispiel.de`). Surrounding punctuation such as `<...>`, `(...)`, a trailing full stop or a `mailto:` prefix is not included in the match. It deliberately does not match `user@localhost` or addresses with numeric "TLDs", which are rarely real email addresses in documents and mostly cause false positives. Repetitions are length-bounded, so matching stays fast even on unusual text.

The built-in matcher recognises common same-page line breaks next to `@` and dots. For example, `jane.` on one line and `parker@acme.ch` on the next count as one address. It removes both fragments and uses the joined address for name and organisation inference. A dot at the end of a sentence can be ambiguous. Check addresses embedded in prose and multi-part domains manually, especially if the report lists only part of an address. Splits within a word or across pages can also be missed. Custom regexes still see the original line breaks.

### Organisation names from email domains

When emails are redacted, the organisation name in each address's domain is redacted too, everywhere in the same document: `jane@acme.com` adds `acme`, and `a@mail.acme.co.uk` also adds `acme`. These names are matched as **whole words**, so "ACME", "ACME-Group" and "www.acme.com" are redacted, but "Acmeplex" is not. A domain found on the last page is redacted on the first page too. In batch mode, each file only uses the domains found in that file.

Mail providers are skipped, so `joe@gmail.com` does not add "gmail" (and `web.de` doesn't remove every "web"). The list is `redact_pdf.FREEMAIL_DOMAINS`; it also covers `example.com` and the other reserved documentation domains. The report shows which names were added and where they came from. Use `--no-email-domains` to turn this off.

### Person names from email addresses

Also when emails are redacted, the names belonging to each address are redacted everywhere in the same document, as whole words. Names come from two places:

| Source | Example | Redacted |
| --- | --- | --- |
| Display name next to the address | `Lukas König <lk@acme.ch>`, `"König, Lukas" <…>`, `Alberto Ornaghi (ALoR) <…>` | "Lukas König", "Lukas", "König", exactly as written |
| Parts of the address | `lukas.koenig@acme.ch` | "lukas koenig", "lukas", "koenig", accent-insensitive: "koenig" also finds "König" and "Konig" |

A display name on the line before its address is found too, even across a page break. This is a heuristic, so check the `names from` lines in the report:

- A single name word must start with a capital letter (`format_c@` does not remove "format" in running text, but does remove "Format" or "FORMAT"). Full names such as "john smith" match in any case.
- Role accounts (`info@`, `support@`, `buchhaltung@` …), mailing lists (`project-users@`, `@lists.…`), titles (Dr., Herr) and email header words are skipped. Parts shorter than 3 letters, usually initials, are ignored.
- Names that are also common capitalised words (Will, Mark, German nouns) are redacted wherever they appear capitalised. Nicknames and names that never appear next to an address are not found; add them as terms.

Use `--no-email-names` to turn this off.

### Comments and form fields

By default, annotations (comments, sticky notes, highlights, stamps) and form fields are merged into the page before searching. Their visible text then gets redacted like any other text, and their hidden data, such as comment text in pop-ups, author names and timestamps, disappears. The downside is that comments can no longer be edited and forms are no longer fillable.

With `--keep-annotations` they stay interactive, and their authors and timestamps are removed. Matches in their hidden text (pop-up comments, form values) are replaced, but the text they **draw on the page is not** redacted in that case.

## `verify`: check for leftovers

```bash
redact-pdf verify in_REDACTED.pdf -f terms.txt
redact-pdf verify reviewed_FINAL.pdf --source in.pdf -f terms.txt
```

Supply the original PDF with `--source` to check names and organisations inferred from emails in its pages and bookmark titles. For example, if an original address was `jane.parker@acme.ch`, this can flag “Parker” in the reviewed file even after the address has been removed. The source is read locally and stays unchanged.

Repeat the original `-t`, `-f` and `-r` options. Older commands with `verify --label` still work, and the label receives the same checks as other text. If you disabled inference with `--no-email-names`, `--no-email-domains` or `--no-email`, use the same flags here. If you used `redact --keep-annotations`, pass `--keep-annotations` to `verify` so inference treats source comments and form fields the same way.

Searches the text of every page, including [text outside the visible page](#hidden-text), and lists any remaining matches, including email addresses unless `--no-email` is given. Text strings outside the pages (metadata, bookmarks, layer names, link targets and so on) are checked too and listed as `outside page text`. Images that still hold content in areas no page shows are listed as `image content outside the visible page` ([details](#hidden-image-areas)). Useful after manual edits or on files redacted with other tools.

## `apply-boxes`: make manual boxes real

```bash
redact-pdf apply-boxes reviewed.pdf          # -> reviewed_FINAL.pdf
redact-pdf apply-boxes reviewed.pdf final.pdf

# Faster after marking blots or highlights in Firefox and saving normally
redact-pdf apply-boxes reviewed.pdf --annotations-only

# Check the final candidate against the original search rules as well
redact-pdf apply-boxes reviewed.pdf --annotations-only --source in.pdf -f terms.txt
```

Adding `--source`, `-t`, `-f` or `-r` enables the same text checks as [verify](#verify-check-for-leftovers), including emails by default. These options check for remaining matches throughout the file. Only the marked areas are redacted. If a match remains, the command reports it and leaves any existing destination untouched. Correct the reviewed file and run the command again.

Use the same email options as in the original redaction. Here `--keep-annotations` controls how the source is read for name inference. Marks in the reviewed PDF are always applied. With no text options, the command checks the marked areas and hidden image content as usual.

Marks drawn in a PDF viewer such as Firefox only *cover* content; the text, image pixels and drawings underneath stay in the file. `apply-boxes` deletes what is under each box, like `redact` does for matched text. Pages are not turned into images, so the rest of the text stays searchable and the file stays small: a 23-page document with 9 boxes went from 387 KB to 392 KB, where `flatten` produced 7.1 MB.

```console
$ redact-pdf apply-boxes reviewed.pdf
reviewed_FINAL.pdf: 3 box(es) applied
  annotation boxes, pages: 1 (2), 2 (1)
  metadata removed: document info x1
```

What counts as a box:

| Annotations (Firefox, Okular, Acrobat) | Drawn into the page (e.g. Xournal++ exports) |
| --- | --- |
| Highlights, freehand drawing, rectangles, circles, polygons, strike-outs and redaction marks, in any colour and opacity. Highlights remove exactly the highlighted text; freehand drawing removes a rectangle around each stroke, as wide as the pen. | Opaque, filled shapes of any colour, including white "whiteout" boxes, that lie over text, images or drawings. A shape that is not a rectangle is applied as its bounding rectangle. |

Filled design elements are left alone: a black header bar with white text on it covers nothing, so it is not a box. Comments and form fields are merged into the page, and metadata is removed as in `redact`.

Use `--annotations-only` when your manual marks are annotations, as with Firefox's **Draw** and **Highlight** tools saved with **Save**. Each pen stroke becomes the same box as in the default mode, including its pen width; separate blots stay separate. This mode skips searching existing page drawings for boxes, so earlier automatic redactions are not detected and applied again. It still removes content under the manual marks, cleans metadata and hidden image areas, and verifies the result.

Boxes already drawn into page content, such as Xournal++ exports, are not applied or checked in this mode. Use the default mode for those files, including mixed files where some manual marks are annotations and others are page drawings. Text boxes and comments are merged into the page but are not treated as redaction marks in `--annotations-only` mode. If no annotation marks are found, the command skips cleanup and writing, warns and exits with code 1.

`apply-boxes` exits with code 1 and a warning when it finds no boxes, or when something lies over text without hiding it: a see-through fill, the highlighter or a pen scribble. Such marks look like redactions on screen but leave the text readable and copyable; redraw them as filled boxes.

A drawing such as a signature is deleted when it lies mostly under a box. A longer drawing that only passes through a box, such as a table border, is kept so the page doesn't lose its lines; the part under the box stays in the file.

## `remove-pages`: drop pages completely

```bash
redact-pdf remove-pages report.pdf 92-100              # -> report_TRIMMED.pdf
redact-pdf remove-pages report.pdf 1,3,92-100 out.pdf  # lists and ranges
redact-pdf remove-pages report.pdf 92-                 # page 92 to the end
```

Removes the pages and everything only they use: text, images, fonts, comments and form fields. Bookmarks to removed pages are dropped (their titles would otherwise stay in the file), as are links and named jump targets that led there. The remaining pages follow on directly: old page 101 becomes page 92. Page numbers are given as in the input file.

Deleting a page from the page list alone is not enough, because a jump target, the "open at" action or a form field can still point to it and keep it, with all its content, in the file. `remove-pages` clears those references and cleans [hidden image areas](#hidden-image-areas) after removing the pages. It checks the saved file for both leftover page objects and hidden image content before publishing. `--no-scrub` keeps links, attachments and scripts but still cleans shared scans.

Numbers printed on the pages themselves (a footer reading "Page 101") are not changed. Custom page labels (viewer numbering such as i, ii, 1, 2) are kept as defined.

## `flatten`: burn in manual edits

```bash
redact-pdf flatten reviewed.pdf          # -> reviewed_FLATTENED.pdf
redact-pdf flatten reviewed.pdf final.pdf --dpi 300
```

Renders every page, including annotations, to an image. Nothing hidden survives, but the result is no longer text-searchable and much larger. Prefer `apply-boxes`; use `flatten` if you need every page as a plain image, for example for scans.

## Exit codes

| Code | Meaning |
| --- | --- |
| `0` | Command succeeded. For `--dry-run`, the preview completed without writing a PDF. |
| `1` | Matches or hidden image content remain in the candidate output (not published) or the file passed to `verify`. Also covers missing boxes, text left under a box or a mark that does not hide text in `apply-boxes`, and leftover page objects in `remove-pages`. |
| `2` | Error, e.g. missing file, encrypted PDF, invalid arguments |

This makes the tool easy to use in scripts and CI pipelines.

## Metadata removal

Metadata is stripped on every `redact` run, directly in Python; no external tool is needed. This covers:

| Where | What it can reveal |
| --- | --- |
| Document info dictionary | Author, title, company, creating application, dates |
| XMP packets on the document, pages, images and fonts | Same as above, plus edit history and document IDs |
| EXIF, XMP, IPTC and comments inside embedded JPEGs | Camera model, GPS location, photographer, original timestamps |
| JPEG thumbnails and data appended to images | A preview of the uncropped photo, secondary phone-camera images |
| Application private data (`/PieceInfo`) | Leftover data from Illustrator, Word and others, sometimes whole drafts |
| Modification dates on pages | When parts of the document were last edited |
| Annotation authors and timestamps | Names of reviewers and when they commented |
| Trailer document ID | Links the output to the original file |
| Page thumbnails | A preview of each page *before* redaction (removed even with `--no-scrub`) |
| Accessibility tags and marked content (`/Alt`, `/ActualText`) | Alternate text for screen readers, which repeats the page text and shows up when text is copied |
| Earlier revisions | Content from before previous edits (the file is fully rewritten) |

JPEG images are cleaned losslessly: the compressed image data is copied byte for byte, and only metadata segments are dropped. Colour profiles needed for correct rendering are kept.

### Hidden text

Two kinds of text are in the file without showing on any page, and a text extraction tool prints both:

- **Invisible text**, drawn without ink or fully transparent. The usual case is the text layer that OCR puts over a scan.
- **Text outside the visible page.** Cropping a page in a PDF editor only narrows the visible area and leaves the content where it was. Presentation and layout programs also export what was parked next to the page, and a line can run past the page edge.

Such text is searched like any other, so matches in it are redacted and `verify` reports them. Because nobody can review the rest, `redact`, `apply-boxes` and `remove-pages` then delete all of it, unless `--no-scrub` is given. The report lists the number of affected pages. What the pages show does not change: a line running off the page keeps every character that is at least partly visible.

All links are removed as well, whatever they do: web links, jumps within the document, and actions such as opening a file.

### Hidden image areas

A page often shows only part of a stored image. Word, browsers and Confluence crop images by hiding part of them, and a long screenshot split across two pages is usually stored *whole* with each page, each showing its half. The hidden part is still in the file, and any PDF tool can extract it (`pdfimages -all file.pdf`).

This also undermines redaction: a box blanks the pixels under it only in the copy on its own page. A logo blacked out on page 4 stays intact in the copy stored with page 5.

`redact`, `apply-boxes` and `remove-pages` blank hidden areas of supported images and their transparency masks. A hidden region must be a single colour to count as blank, so even a small name on an otherwise white scan triggers cleanup. Visible pixels are preserved in lossless images. JPEGs are re-compressed at high quality.

Cleanup keeps a two-pixel margin around visible content for rendering. Verification checks beyond that margin and allows an extra 16 pixels for JPEG compression artefacts. `verify` reports images that still contain hidden detail beyond those margins.

**Why not exiftool?** For PDFs, exiftool only knows the document info dictionary and document-level XMP; the other places in the table are invisible to it. Its PDF edits are also incremental: `exiftool -all= file.pdf` appends an update that hides the old values, but leaves them in the file, and exiftool itself warns that deleted tags can be recovered. exiftool is still a handy way to *check* the result:

```bash
exiftool -a -G1 in_REDACTED.pdf
```

## Limitations

- **Text in images is not detected.** There is no OCR by design; use the [manual review workflow](../README.md#recommended-workflow).
- **Inline images and stencil masks** (rare; mostly small icons and 1-bit scans) are not checked for hidden areas, nor is an image that a page uses only as a fill pattern. `flatten` re-renders everything if you need certainty.
- **Vector text** (text converted to outlines, common in logos) is not text and is not found.
- **Text can shift after a redaction.** The PDF engine closes part of the gap that removed text leaves, so the rest of that line moves left by about one letter per redaction. With several redactions on one line, a neighbouring word can end up under a box. Nothing is revealed by this; check such lines when you review the output.
- **Drawings outside the visible page** (lines and shapes, not text or images) are left in the file.
- **Exact matches only.** Line breaks, hyphenation and ligatures are handled, but letter-spaced text (`J o h n`) or a name split across table cells can prevent a match. Add fragments (e.g. the surname alone) as extra terms.
- **Obfuscated emails** such as `name [at] example [dot] com` are not detected; add them as terms or a custom regex.
- **Spelling variants are not matched.** `Müller` does not find `Mueller`, and `Straße` does not find `STRASSE`; list the variants you expect.
- **Image metadata is only stripped from JPEGs**, by far the most common case. Rarer formats such as JPEG 2000 are left unchanged; `flatten` re-renders everything if you need certainty.
- **Encrypted PDFs** must be decrypted first, e.g. `qpdf --decrypt --password=... in.pdf out.pdf`.

Always review the output before sharing. This tool reduces effort; it does not replace a human check.

