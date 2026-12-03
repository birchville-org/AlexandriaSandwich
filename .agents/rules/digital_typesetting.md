# Digitaler Neusatz: Standard & Quality-Gate (AlexandriaSandwich)

Gilt verbindlich für jeden digitalen Neusatz, Nachsatz oder seitenkonkordanten typografischen Neuaufbau eines gescannten Buches in diesem Projekt.

## 1. Verbindlicher 6-Stufen-Workflow

Sobald ein digitaler Neusatz angefordert wird, MUSS die Umsetzung zwingend in folgenden 6 Phasen erfolgen:

### Phase 1: OCR & Stil-Extraktion (Textgrundlage)
1. Vollständige OCR-Transkription (Mistral OCR `mistral-ocr-latest`).
2. Vision-basierte Extraktion typografischer Auszeichnungen (`scripts/extract_italics_pixtral.py`): Buchtitel, arabische/hebräische Transliterationen, fremdsprachliche Termini und Zitate in Kursivschrift erfassen.
3. Bereinigung von Trennstrichen am Zeilenende: Scan-Trennstriche (z. B. `Contro-\nversy` -> `Controversy`, `masoret-\nskou` -> `masoretskou`) zwingend auflösen, um die digitale Durchsuchbarkeit und nachgelagerte Übersetzung nicht zu beschädigen.
4. Generierung des **Master-Markdown** (`Alexandros_Tschechisch.md`) mit Seitenankern (`<!-- PAGE N -->`), bereinigten Absätzen, Fußnoten und Markdown-Kursive (`*...*`).

### Phase 2: Automatisches Layout-Profiling (`scripts/profile_scan_layout.py`)
Vor dem Schreiben des Typst-Codes MUSS das Originallayout über Stichproben-Seiten vermessen werden:
- Satzspiegel: Margins links, rechts, oben, unten in pt. `margin.top` wird am ersten Fließtextblock (`y >= 52pt`) gemessen, nicht an der Kopfzeile (`y < 52pt`), damit der originale Abstand zwischen Kopfzeile und Textkörper erhalten bleibt.
- Kopfzeile: Grundlinie y, Zentrierung vs. Außenbündigkeit. Im 1:1-Modus (`reconstructed_1to1`) wird pro Seite der tatsächliche laufende Kolumnentitel aus dem Original übernommen (statt pauschal den Buchtitel zu drucken).
- Fußzeile / Seitenzahl: Exakte Grundlinie y, Abstand zur Unterkante (`footer-descent`).
- Fußnoten-Anatomie:
  - Abstand Fließtext -> Haarlinie (14 pt).
  - Haarlinien-Länge (25 %) und Stärke (0.4 pt).
  - Haarlinie -> erste Fußnote (4 pt, Typst-Kompensation `#v(-7pt)`).
  - Ziffernspalte (8.5 pt) und hängender Einzug (8.5 pt).
  - Kein Doppel-Superscript: Unicode-Ziffern vor `#super` normalisieren (`translate`).
- Generiert `layout_profile.json` als Referenz.

### Phase 3: Typst-Satz (Seitentreue 1:1)
- Engine: Typst mit Schriftart `STIX Two Text` (vollständige Unterstützung für Tschechisch, IAST, Devanāgarī, Arabisch, Hebräisch).
- Fließtext: Blocksatz (`justify: true`), 12pt Absatzeinzug (unterdrückt bei Folgeabschnitten nach Titeln und Seitenfortsetzungen).
- **Zeilenabstand & Schriftstärke aus dem Original vermessen**: Der Zeilenabstand (`leading`) wird direkt aus dem Median der gemessenen Zeilen-zu-Zeilen-Schritte (`y0[i+1] - y0[i]`) zwischen benachbarten Fließtextzeilen bestimmt (`med_step - 0.72 * font_size`), nicht über seitenweite Durchschnittswerte. Zudem wird per Stichproben-Tintendichte (`ink_density_deva / ink_density_latin >= 1.25`) geprüft, ob Devanāgarī im Original fett geschnitten ist (`bold_deva`).
- **Referenz-Geometrie bei fehlenden OCR-Bboxes (`ref_page`)**: Wenn `book.json` keine Block-Koordinaten (`bbox = [0,0,0,0]`) enthält, müssen vertikaler Seiten-Startabstand (`get_ref_page_top_offset`, einschließlich Kapitel- und Anfangsseiten `is_chapter_page`), linker Einzug (`get_ref_block_left_indent_pt`), Zentrierung (`get_ref_block_alignment == "center"`), bündige Fortsetzungsabsätze (`"flush"`), Zeilenabstand (`leading` aus dem gemessenen visuellen Zeilenabstand), bündige Anmerkungs-Grids (`Anm.`) sowie mehrspaltige Tabellen direkt aus `ref_page` ermittelt werden — `ref_page`-Geometrie hat stets Vorrang vor syntaktischen Heuristiken.
- **Seitenhöhen-Ausnutzung & proportionale Typografie**: Innerhalb der Möglichkeiten des Fonts und der Layout-Randbedingungen (`0 overscaled`, keine Seitenüberläufe) muss die verfügbare Satzspiegel-Höhe bestmöglich ausgenutzt werden. Großdruck-Vorlagen behalten ihre kalibrierte Grundschriftgröße; Zeilenabstand (`leading`, typisch `0.50em–0.64em` bzw. proportional zur Grundschrift) und Fußnotengröße (`max(7.9pt, 0.77 * Grundschrift)`) müssen proportional zur Fontgröße bleiben — kein im Vergleich zur Fontgröße überproportionaler Zeilenabstand.
- Fußnoten: Bündig untereinander (`hanging-indent: 8.5pt`, `box(width: 8.5pt)`), kompakter Abstand (`spacing: 4.5pt`, `leading: 0.46em`).
- Strikte 1:1-Seitenparität: Jede Buchseite entspricht exakt einer PDF-Seite.

### Phase 4: Automatisierter Pre-Flight-Check & Vollständige Seitenprüfung (`scripts/verify_typographic_diff.py`)
Vor der Übergabe an den Benutzer MUSS der Verifier zwingend auf **ALLEN Seiten** (`1..N`, lückenlos ohne Stichproben-Auslassung) ausgeführt werden:
1. **Toleranzen**:
   - Grundlinie der Seitenzahl: |Δy| <= 1.5 pt.
   - Grundlinie der Haarlinie: |Δy| <= 3.0 pt.
   - Fußnotenziffer-Skalierung: >= 60 % der Versalhöhe (kein Doppel-Superscript).
   - Spalten- & Zeilenparität (L/R): Keine leere oder stark abgeschnittene Spalte (`ink_ratio >= 0.20` -> sonst `FAIL`; `ink_ratio >= 0.35` -> sonst `WARN`; Ausgabe von `Lines(L:neu/orig R:neu/orig)` pro Seite).
2. **Rot/Cyan-Diff-Overlay**: Generierung von Anaglyphen-Bildern (`diff_overlay_page_*.png`) für jede Seite zur Prüfung auf Farbränder.
3. **Side-by-Side-Sichtprüfung (Alle Seiten)**: Generierung von Side-by-Side-Vergleichsbildern (`sbs_page_*.png`, Original links vs. Neusatz rechts) und lückenlose visuelle Inspektion aller Seiten auf Layout-, Ausrichtungs-, Zentrierungs-, Fett-/Kursivdruck- und Spaltenfehler.

### Phase 5: PDF-Metadaten & Synchronisation
1. Native PDF-Seitenzahlen über PyMuPDF (`set_page_labels`) auf die Buchseitennummern (z. B. 11..64) setzen.
2. Vollständiges Inhaltsverzeichnis (TOC / Bookmarks) im PDF hinterlegen.
3. Bereitstellung sowohl lokal (`data/output/...`) als auch im konfigurierten Cloud-Exportverzeichnis (`~/pCloud Drive/...` bzw. `$ALEXANDRIA_PCLOUD_DIR`).

### Phase 6: Multi-Format Artefakt-Export (Canonical AST & TEI-P5 XML)
1. **Canonical Book AST (`book.json`)**: Konsolidierung via `scripts/consolidate_book.py` mit de-hyphenated Fließtextblöcken, Bounding-Boxes und Metadaten.
2. **Standardisiertes TEI-P5 XML (`<job>.tei.xml`)**: Export via `scripts/export_tei.py` mit vollständigem `<teiHeader>`, seitengetreuen `<pb facs="..." n="..."/>` Break-Tags, semantischen Absätzen und Fußnoten (`<note place="bottom">`).
3. **EPUB 3 (`<job>.epub`)**: Generierung des barrierefreien E-Books via `scripts/export_epub.py`.
