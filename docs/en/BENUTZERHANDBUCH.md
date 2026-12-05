# User Manual: Web Portal, Digitization & TOC Studio

Through the **AlexandriaSandwich** web portal (`https://alex.birchville.org`), you can convert scanned books and PDFs into searchable facsimiles, re-typeset vector PDFs, and archival text or eBook editions.

---

## 1. What Does AlexandriaSandwich Produce?

Depending on your selected target edition, a pipeline run produces up to six output formats:

1. **Searchable Facsimile (`Sandwich PDF`)**: Preserves the original scanned page image while placing an invisible, line-aligned text layer underneath for full-text search and copying.
2. **Digital Typeset PDF (`Typst`)**: Generates a clean vector PDF, either with 1:1 page concordance matching the historical source or as continuous flowing text. Available variants include *Original* (`original`), *Interlinear* (original script + IAST), *Transliteration* (IAST only), and *Bilingual* (IAST + line-by-line translation).
3. **EPUB 3**: Reflowable eBook with embedded fonts for eReaders and tablets.
4. **Markdown**: Structured plain-text export for downstream editing and publishing workflows.
5. **TEI-P5 XML**: Structured XML conforming to Text Encoding Initiative archival standards.
6. **Summary Report**: Overview of processed pages, OCR confidence metrics, and generated files.

---

## 2. Access & Sign-In

The web portal is protected by two-factor authentication (2FA):

1. **Request Access (`https://birchville.org/onboarding`)**: Open the onboarding page, choose the desired service (*AlexandriaSandwich* or *TOC Studio*), and send the generated access request to the administration.
2. **Password & 2FA Setup (`https://auth.birchville.org`)**: Once provisioned, set your password via the activation link and enroll your authenticator app (e.g. Aegis, Bitwarden, Google Authenticator) or a FIDO2 hardware key (YubiKey).
3. **Sign In (`https://alex.birchville.org`)**: After signing in, the portal sections enabled for your account become available.

---

## 3. Portal Navigation

The top navigation bar provides direct access to all workspace views:

| Area | Purpose |
| :--- | :--- |
| **Übersicht** (`/`) | Overview of available digitization tools. |
| **Jobs** (`/dashboard`) | List of your jobs and shared jobs with status tracking and artifact downloads. |
| **TOC Studio** (`/toc`) | Standalone tool to inspect, edit, and inject PDF bookmarks and page labels. |
| **Scan-Upload** (`/upload`) | Form for uploading book scans (PDF, ZIP, or image files) and launching digitization jobs. |
| **Status** (`/status`) | Live progress indicator, stage logs, and system capacity status. |

In the top-right corner, you will find your **User Menu** (including `Logout`) and the **Light/Dark Theme Toggle** (`☾` / `☀`). External links to the manual, editions, and GitHub live in the page footer.

---

## 4. Digitizing a Book (`Scan-Upload`)

Open **`Scan-Upload`** (`/upload`) and follow four steps:

### Step 1: Upload Source Files & Metadata
- **Files**: Drag and drop a PDF, a ZIP archive, or individual page images (`.png`, `.jpg`, `.jpeg`, `.tif`, `.tiff`) into the upload zone.
- **Job Identifier (`Job-Kennung (Ordnername)`)**: Short identifier without spaces (e.g. `boethlingk-1887`).
- **Work Title & Author/Editor (`Titel / Werkbezeichnung`, Optional)**: Embedded on the title page and inside PDF, TEI-P5, and EPUB 3 metadata.
- **User Assignment (`Benutzer-Zuordnung`)**: Assigns the job to a specific username or email address (pre-filled for standard accounts; administrators can assign jobs to users or leave it blank for public visibility).
- **OCR Language (`lang`)**: Controls script segmentation for the facsimile search layer:
  - *Western editions*: `deu+eng`, `eng`, `deu`, `fra`, `lat`
  - *Mixed editions with Devanāgarī / Sanskrit*: `eng+san`, `deu+san`, or `deu+eng+san`
  - *Pure Devanāgarī*: `san`
- **PDF Resolution**: Default `300 DPI` (archival standard); `400 DPI` for fine diacritics; `150 DPI` for quick test runs.
- **Page Limit**: `0` processes all pages; any number above `0` limits the run to a test excerpt.

### Step 2: Select an OCR Strategy
Three presets balance local Tesseract OCR against multimodal Vision-Language recognition (Mistral OCR):

| Preset | Behavior | Best For |
| :--- | :--- | :--- |
| **100 % Maximum Quality** | Processes all pages via Mistral AI OCR (confidence threshold `100 %`). | Historical prints, Fraktur, Sanskrit/Devanāgarī, dense ligatures (~0.004 USD / page). |
| **85 % Hybrid & Budget** | Runs local Tesseract first and routes only pages below `85 %` confidence to Mistral. | Clean modern prints (c. 1950 onward). |
| **100 % Lokal & Air-Gap** | Disables Mistral completely; local Tesseract OCR only. | Sensitive holdings without external cloud calls. |

Below the cards, you can adjust the exact **Confidence Threshold (%)** or manually disable the Mistral fallback.

### Step 3: Advanced Typesetting & Restoration Options (Optional)
Expand **Erweiterte Optionen** to tailor image cleaning and typography:

| Portal Control | Purpose & Default |
| :--- | :--- |
| **Typst-Neusatzmodus** | `reconstructed_1to1` (default: 1:1 page concordance), `scholarly_reflow`, `dictionary_grid`, or `paginated`. |
| **Papierformat (Digitaler Neusatz)** | `Automatisch` (matches scan geometry), `ISO B5`, `DIN A4`, or `DIN A5`. |
| **Ziel-Edition / Ausgabemodus** | `all` (Sandwich + 4 editions), `bilingual`, `interlinear`, `transliteration`, `original`, or `sandwich` (facsimile only). |
| **Scan-Restaurierung & Despeckling** | `safe_philological` (default: preserves diacritics near baselines), `aggressive` (heavy scan noise), or `off`. |
| **Doppelseiten-Splitting** | `auto` (default: splits landscape spreads at the gutter), `split_spreads`, or `single_page`. |
| **Typografischer Font-Stack** | `STIX Two Text` (default, full IAST support), `Linux Libertine O`, or `Devanagari MT / Kohinoor`. |
| **Buchkörper Startseite (PDF Labels)** | Starting Arabic page number for excerpt volumes (e.g. `10`, default: `1`). |
| **Titelblatt & Titelei** | `birchville` (standard coat-of-arms title page), `minimal`, or `none`. |
| **Unpaper-Beschnitt deaktivieren** | Keeps margins and marginalia intact without automatic cropping. |
| **Vorverarbeitung überspringen** | Skips deskewing/restoration for already cleaned scans or fast re-runs. |
| **Kolophon-Restfläche säubern** | Blanks unprinted whitespace below the final chapter colophon. |

### Step 4: Launch or Stage
- **Pipeline nach Upload sofort ausführen**: Starts processing immediately after upload and opens the live status view.
- **Als vorformulierten Auftrag hinterlegen**: Saves files and parameters without starting computation yet. The staged job can be triggered later from **`Jobs`**.

---

## 5. Tracking Jobs & Downloading Results (`Jobs`)

Under **`Jobs`** (`/dashboard`), the dashboard displays **Vorformulierte Aufträge** (Staged Jobs) at the top followed by the **Alle Buch-Projekte** table:

1. **Start Staged Jobs**: Launch a staged job directly from its row in **Vorformulierte Aufträge**, or open its detail page and click **Auftrag jetzt auslösen** in the top banner.
2. **Monitor Progress**: Follow stage execution and logs under **`Live-Status & Teilschritte`** (`/status?job=<name>`).
3. **Download Outputs**: The job detail page provides direct downloads for the Facsimile Sandwich PDF, Digital Typeset PDF editions, `EPUB 3`, `TEI-P5 XML`, `Markdown`, and the completion report.
4. **Re-Run with Adjusted Parameters**: Use **Pipeline mit angepassten Parametern neu starten** to change threshold, language, Mistral fallback, typesetting mode, paper size, or preprocessing without re-uploading files. Use **`PDF-Textlayer-Editor`** to inspect or edit text layers directly.

---

## 6. Editing Bookmarks & Page Labels (`TOC Studio`)

**`TOC Studio`** (`/toc`) adds hierarchical bookmarks and native page labels to any existing PDF, even if it was not generated by AlexandriaSandwich:

1. **Step 1 — Load PDF & Metadata**:
   - Drop or select a `.pdf` file in the left pane.
   - The portal extracts page count and document metadata (*Title*, *Author*, *Subject*, *Keywords*).
   - Under **Römische & Arabische Paginierung**, optionally specify where front-matter Roman numerals (`i..xvi`) end and where Arabic main-text numbering (`1..N`) starts so PDF viewers display printed page numbers accurately.
2. **Step 2 — Review & Edit Outline**:
   - Loading a PDF automatically proposes a structured outline (from existing PDF bookmarks, a printed Table of Contents page, or typographic heading sizes).
   - Use **Struktur erkennen** to re-run detection or edit lines directly in the outline box:
     - Each line holds a heading title followed by dots/spaces and the target page number (e.g. `1. Introduction .......... 1`).
     - Leading indentation (two spaces per level) defines hierarchy depth (Part/Chapter -> Section -> Subsection).
     - Toolbar buttons (**+ Teil (L1)**, **+ Kapitel (L1)**, **+ Abschnitt (L2)**, **+ Unterabschnitt (L3)**) insert ready-to-edit entries; **Auto-Repair** normalizes formatting and hierarchy jumps.
   - If the PDF contains only scanned images without a text layer, either enter the outline manually or run the file through **`Scan-Upload`** first.
3. **Step 3 — Export**:
   - Click **Lesezeichen einbetten & herunterladen** to download the updated PDF with embedded bookmarks and page labels.

---

## 7. Quick Glossary

*[OCR]: Optical Character Recognition — Automated extraction of text from scanned book pages.
*[VLM]: Vision-Language Model — Multimodal AI model for reading complex scripts, tables, and diacritics directly from page images.
*[Sandwich PDF]: PDF showing the original scanned image with an invisible, searchable text layer aligned behind it.
*[Typeset PDF]: Newly typeset vector PDF generated via Typst instead of rasterized scan images.
*[IAST]: International Alphabet of Sanskrit Transliteration — Scholarly romanization standard for Indic scripts using Latin characters with diacritics.
*[Devanāgarī]: Traditional Indic syllabic script used for Sanskrit, Hindi, and Marathi.
*[TEI-P5]: International XML encoding standard maintained by the Text Encoding Initiative for digital humanities archives.
*[EPUB 3]: Standard reflowable eBook format for tablets and eReaders.
*[2FA]: Two-Factor Authentication — Sign-in using a password plus a second verification factor (authenticator app or hardware key).

---

*Note for administrators and developers: Server deployment, user provisioning (`scripts/birchville_onboard.py`), and command-line utilities are documented in [Deployment](DEPLOY.md), [Installation](INSTALLATION.md), and [Pipeline Architecture](WIKI_VERFAHREN.md).*
