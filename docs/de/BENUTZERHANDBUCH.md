# Benutzerhandbuch: Portal, Digitalisierung & TOC Studio

Über das Portal **AlexandriaSandwich** (`https://alex.birchville.org`) erstellen Sie aus gescannten Büchern und PDFs durchsuchbare Faksimiles, neu gesetzte Vektor-PDFs sowie archivierbare Text- und eBook-Ausgaben.

---

## 1. Was liefert AlexandriaSandwich?

Je nach gewählter Ziel-Edition erzeugt ein Durchlauf bis zu sechs Ausgabeformate:

1. **Durchsuchbares Faksimile (`Sandwich-PDF`)**: Das originale Scan-Bild bleibt sichtbar; dahinter liegt eine unsichtbare, am Zeilenverlauf ausgerichtete Textebene für Volltextsuche und Kopieren.
2. **Digitales Neusatz-PDF (`Typst`)**: Ein neu gesetztes Vektor-PDF, wahlweise mit exakter 1:1-Seitenkonkordanz zur Vorlage oder als fortlaufender Fließsatz. Es stehen die Varianten *Original* (`original`), *Interlinear* (Originalschrift + IAST-Umschrift), *Transliteration* (nur IAST) und *Bilingual* (IAST + zeilenweise Übersetzung) zur Auswahl.
3. **EPUB 3**: Fließtext-eBook mit eingebetteten Schriften für E-Reader und Tablets.
4. **Markdown**: Strukturierter Volltext-Export für die Weiterverarbeitung in Text- und Redaktionswerkzeugen.
5. **TEI-P5 XML**: Strukturierte XML-Ausgabe für geisteswissenschaftliche Langzeitarchive.
6. **Abschlussbericht**: Zusammenfassung der erkannten Seitenzahlen, Konfidenzwerte und erzeugten Dateien.

---

## 2. Zugang & Anmeldung

Das Web-Portal ist durch eine Zwei-Faktor-Authentifizierung (2FA) geschützt:

1. **Zugang beantragen (`https://birchville.org/onboarding`)**: Auf der Onboarding-Seite wählen Sie den gewünschten Dienst (*AlexandriaSandwich* oder *TOC Studio*) und senden die vorbereitete Anfrage an die Administration.
2. **Kennwort & 2FA einrichten (`https://auth.birchville.org`)**: Nach der Freischaltung legen Sie über den Aktivierungslink Ihr Kennwort fest und verknüpfen Ihre Authenticator-App (z. B. Aegis, Bitwarden, Google Authenticator) oder einen FIDO2-Sicherheitsschlüssel (YubiKey).
3. **Anmelden (`https://alex.birchville.org`)**: Nach dem Login steht das Portal entsprechend Ihren freigegebenen Rollen zur Verfügung.

---

## 3. Orientierung im Portal

Die obere Navigationsleiste führt zu allen Arbeitsbereichen:

| Bereich | Aufgabe |
| :--- | :--- |
| **Übersicht** (`/`) | Einstiegsseite mit Kurzüberblick über die verfügbaren Werkzeuge. |
| **Jobs** (`/dashboard`) | Liste aller eigenen und freigegebenen Aufträge mit aktuellem Status und Download-Zugriff. |
| **TOC Studio** (`/toc`) | Eigenständiges Werkzeug zum Hinzufügen oder Korrigieren von PDF-Inhaltsverzeichnissen (Bookmarks) und Seitenzahlen-Labels. |
| **Scan-Upload** (`/upload`) | Formular zum Hochladen neuer Scans (PDF, ZIP oder Bilddateien) und Starten eines Digitalisierungsauftrags. |
| **Status** (`/status`) | Laufende Fortschrittsanzeige, Teilschritte und Systemauslastung. |

Rechts oben finden Sie Ihr **Benutzer-Menü** (mit Abmeldung via `Logout`) sowie den Umschalter für **Helle und Dunkle Ansicht** (`☾` / `☀`). Weiterführende Links zu *Handbuch*, *Editionen* und *GitHub* befinden sich in der Fußzeile der Seite.

---

## 4. Buch digitalisieren (`Scan-Upload`)

Öffnen Sie **`Scan-Upload`** (`/upload`) und gehen Sie in vier Schritten vor:

### Schritt 1: Quelldateien und Grunddaten festlegen
- **Dateien**: Ziehen Sie ein PDF, ein ZIP-Archiv oder einzelne Bilddateien (`.png`, `.jpg`, `.jpeg`, `.tif`, `.tiff`) in das Upload-Feld.
- **Job-Kennung (Ordnername)**: Kurzer Bezeichner ohne Leerzeichen (z. B. `boethlingk-1887`).
- **Titel / Werkbezeichnung & Autor / Herausgeber (Optional)**: Werden für Deckblatt, PDF-Metadaten, TEI-P5 und EPUB 3 übernommen.
- **Benutzer-Zuordnung**: Ordnet den Auftrag per Benutzername oder E-Mail-Adresse einem Konto zu (bei Standardkonten automatisch vorbelegt; Administratorinnen und Administratoren können Aufträge gezielt zuweisen oder leer lassen).
- **OCR-Sprache**: Legt fest, welche Schriften und Sprachen im Faksimile-Textlayer verankert werden:
  - *Westliche Drucke*: `deu+eng`, `eng`, `deu`, `fra`, `lat`
  - *Gemischt mit Devanāgarī / Sanskrit*: `eng+san` (Englisch + Sanskrit), `deu+san` (Deutsch + Sanskrit) oder `deu+eng+san`
  - *Reines Devanāgarī*: `san`
- **PDF-Auflösung**: Standard `300 DPI` (Archiv-Standard); `400 DPI` für feine Diakritika, `150 DPI` für schnelle Probedurchläufe.
- **Seiten-Limit**: `0` verarbeitet alle Seiten; eine Zahl größer `0` begrenzt den Lauf auf einen Test-Ausschnitt.

### Schritt 2: OCR-Qualitätsprofil wählen
Drei Profile steuern das Verhältnis zwischen lokalem Tesseract-OCR und multimodaler Texterkennung (Mistral OCR):

| Profil | Verhalten | Einsatzbereich |
| :--- | :--- | :--- |
| **100 % Maximum Quality** | Verarbeitet alle Seiten über Mistral AI OCR (Konfidenz-Schwelle `100 %`). | Historische Drucke, Fraktur, Sanskrit/Devanāgarī, komplexe Ligaturen (~0,004 USD / Seite). |
| **85 % Hybrid & Budget** | Prüft Seiten zunächst lokal mit Tesseract und leitet nur Seiten unter `85 %` Konfidenz an Mistral weiter. | Moderne Drucke ab ca. 1950 mit gleichmäßigem Schriftbild. |
| **100 % Lokal & Air-Gap** | Deaktiviert Mistral vollständig; ausschließlich lokale Tesseract-Erkennung. | Sensible Akten oder Bestände ohne externe Cloud-Verbindung. |

Unter dem Profilblock lassen sich bei Bedarf die **Confidence-Schwelle (%)** feinjustieren oder der **Mistral-Fallback** manuell deaktivieren.

### Schritt 3: Erweiterte Satz- & Restaurierungsoptionen (optional)
Im ausklappbaren Bereich **Erweiterte Optionen** passen Sie Bildbereinigung und Buchsatz an Ihre Vorlage an:

| Feld im Portal | Bedeutung & Standardwert |
| :--- | :--- |
| **Typst-Neusatzmodus** | `reconstructed_1to1` (Standard: 1:1 Seitenkonkordanz zur Vorlage), `scholarly_reflow` (fortlaufender Fließsatz), `dictionary_grid` (Wörterbuch-/Tabellenraster) oder `paginated`. |
| **Papierformat (Digitaler Neusatz)** | `Automatisch` (übernimmt Scan-Maße), `ISO B5`, `DIN A4` oder `DIN A5`. |
| **Ziel-Edition / Ausgabemodus** | `Vollständige Matrix` (Sandwich + 4 Editionen), `bilingual`, `interlinear`, `transliteration`, `original` oder `Nur 1:1 Faksimile (Sandwich-PDF)`. |
| **Scan-Restaurierung & Despeckling** | `Philologisch schonend` (Standard: entfernt Staubflecken unter Schutz von Diakritika), `Aggressiv` (stark verschmutzte Kopien) oder `Kein Despeckling`. |
| **Doppelseiten-Splitting** | `Automatisch erkennen` (Standard: trennt Querformat-Doppelseiten am Falz), `Immer trennen` oder `Bereits Einzelseiten`. |
| **Typografischer Font-Stack** | `STIX Two Text` (Standard, vollständige IAST-Diakritika), `Linux Libertine O` oder `Devanagari MT / Kohinoor`. |
| **Buchkörper Startseite (PDF Labels)** | Startnummer für arabische Seitenzahlen bei Kapitelauszügen (z. B. `10`, Standard: `1`). |
| **Titelblatt & Titelei** | `Birchville Scholarly Synthesis` (Reihen-Deckblatt mit Wappen), `Minimalistisch` oder `Kein Titelblatt`. |
| **Unpaper-Beschnitt deaktivieren** | Schützt Ränder und Marginalien bei empfindlichen Scans vor automatischem Beschnitt. |
| **Vorverarbeitung überspringen** | Überspringt die Bildbereinigung bei bereits entzerrten Scans oder schnellen Wiederholungsläufen. |
| **Kolophon-Restfläche säubern** | Blendet die unbedruckte Fläche nach dem abschließenden Kapitel-Kolophon weiß aus. |

### Schritt 4: Ausführen oder Vorformulieren
- **Pipeline nach Upload sofort ausführen**: Startet die Verarbeitung direkt nach dem Hochladen und wechselt in die Status-Ansicht.
- **Als vorformulierten Auftrag hinterlegen**: Speichert Dateien und Parameter ohne sofortigen Rechenlauf. Der Auftrag erscheint in **`Jobs`** und kann später per Klick gestartet werden.

---

## 5. Aufträge verfolgen & Ergebnisse herunterladen (`Jobs`)

Unter **`Jobs`** (`/dashboard`) zeigt das Dashboard zuerst offene **Vorformulierte Aufträge** und darunter die Tabelle **Alle Buch-Projekte**:

1. **Vorformulierte Aufträge starten**: Starten Sie einen Eintrag direkt aus der Zeile unter **Vorformulierte Aufträge** oder öffnen Sie die Detailseite und klicken dort im Banner auf **Auftrag jetzt auslösen**.
2. **Fortschritt prüfen**: Über **`Live-Status & Teilschritte`** (`/status?job=<name>`) verfolgen Sie jede Verarbeitungsstufe in Echtzeit.
3. **Ergebnisse herunterladen**: Auf der Job-Detailseite stehen die fertiggestellten PDFs (Faksimile-Sandwich und digitale Neusatz-Varianten), `EPUB 3`, `TEI-P5 XML`, `Markdown` sowie der Abschlussbericht direkt zum Download bereit.
4. **Mit geänderten Parametern wiederholen (Re-Run)**: Im Bereich **Pipeline mit angepassten Parametern neu starten** können Sie Schwellenwert, OCR-Sprache, Mistral-Fallback, Neusatzmodus, Papierformat oder Vorverarbeitung ohne erneuten Datei-Upload anpassen und neu anstoßen. Über **`PDF-Textlayer-Editor`** lässt sich bei Bedarf die Textebene direkt korrigieren.

---

## 6. Inhaltsverzeichnis & Seitenzahlen bearbeiten (`TOC Studio`)

Das **`TOC Studio`** (`/toc`) ergänzt beliebige bestehende PDF-Dateien um hierarchische Lesezeichen (Bookmarks) und konsistente Seitenzahlen — unabhängig davon, ob das PDF zuvor über AlexandriaSandwich erzeugt wurde:

1. **Schritt 1 — PDF laden & Metadaten prüfen**:
   - Ziehen Sie ein PDF in das Feld links (**PDF hier ablegen oder durchsuchen**).
   - Das Portal liest Dateigröße, Seitenzahl und vorhandene Metadaten ein und füllt bei Bedarf Felder wie *Dokumenttitel*, *Autor*, *Thema* und *Schlagwörter*.
   - Optional unter **Römische & Arabische Paginierung**: Geben Sie an, bis zu welcher physischen PDF-Seite das Vorwort römisch (`i..xvi`) zählt und ab welcher PDF-Seite der Haupttext arabisch (`1..N`) beginnt. Dadurch stimmt die angezeigte Seitenzahl im PDF-Viewer mit der gedruckten Buchseite überein.
2. **Schritt 2 — Gliederung prüfen und anpassen**:
   - Beim Öffnen eines PDFs ermittelt das Portal automatisch einen Gliederungsvorschlag (zunächst aus vorhandenen PDF-Lesezeichen, sonst aus einem gedruckten Inhaltsverzeichnis oder anhand der Überschriften-Schriftgrößen).
   - Über das Banner oder die Schaltfläche **Struktur erkennen** lässt sich der Vorschlag jederzeit neu laden oder manuell im Textfeld bearbeiten:
     - Jeder Eintrag steht in einer eigenen Zeile (`Titel` gefolgt von Punkten oder Leerzeichen und der Ziel-Seitenzahl, z. B. `1. Einleitung .......... 1`).
     - Die Einrückung am Zeilenanfang (zwei Leerzeichen pro Stufe) bestimmt die Hierarchie-Ebene (`Teil`/`Kapitel`, `Abschnitt`, `Unterabschnitt`).
     - Die Schaltflächen **+ Teil (L1)**, **+ Kapitel (L1)**, **+ Abschnitt (L2)**, **+ Unterabschnitt (L3)** fügen passende Vorlagen ein; **Auto-Repair** bereinigt Formatierungs- und Einrückungsfehler.
   - Falls das PDF eine reine Bilddatei ohne Textebene ist, weist ein Hinweis darauf hin: Die Gliederung kann dann manuell eingetragen oder das PDF zuvor im **`Scan-Upload`** durchsuchbar gemacht werden.
3. **Schritt 3 — Exportieren**:
   - Nach Klick auf **Lesezeichen einbetten & herunterladen** erhalten Sie das aktualisierte PDF mit Lesezeichenbaum und Seiten-Labels direkt als Download.

---

## 7. Kurz-Glossar

*[OCR]: Optical Character Recognition — Automatische Erkennung von Text in gescannten Buchseiten.
*[VLM]: Vision-Language Model — Multimodales KI-Modell zur Erkennung komplexer Druckschriften, Tabellen und Diakritika aus Seitenbildern.
*[Sandwich-PDF]: PDF-Datei mit dem sichtbaren Scan als Bild und einer unsichtbaren, durchsuchbaren Textebene dahinter.
*[Neusatz-PDF]: Digital neu gesetztes Vektor-PDF (erstellt mit Typst) mit sauberem Schriftbild statt gescannter Pixelgrafik.
*[IAST]: International Alphabet of Sanskrit Transliteration — Akademischer Standard zur Umschrift indischer Schriften in lateinische Buchstaben mit Diakritika.
*[Devanāgarī]: Indische Silbenschrift für Sanskrit, Hindi und Marathi.
*[TEI-P5]: Internationales XML-Format der Text Encoding Initiative zur Langzeitarchivierung wissenschaftlicher Texte.
*[EPUB 3]: Standardformat für fließenden Text auf E-Readern und Tablets.
*[2FA]: Zwei-Faktor-Authentifizierung — Anmeldung mit Kennwort plus zweitem Faktor (Authenticator-App oder Hardware-Schlüssel).

---

*Hinweis für Administratorinnen, Administratoren und Entwickler: Server-Betrieb, Nutzer-Provisionierung (`scripts/birchville_onboard.py`) und lokale Kommandozeilen-Werkzeuge sind in [Deployment](DEPLOY.md), [Installation](INSTALLATION.md) und [Verfahren](WIKI_VERFAHREN.md) dokumentiert.*
