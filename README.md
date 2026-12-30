# Zählerablesung (Kleingartenverein)

**Version 2026-12-30_1.40 Beta**

Web-App zur Zählerablesung (Wasser- und Stromzähler) pro Garten (ca. 100 Gärten).
Zählernummer und Zählerstand werden lokal per OCR (Tesseract) vorgeschlagen, vom Nutzer bestätigt
und in SQLite gespeichert. Export als CSV. Läuft in Docker, ohne Cloud, ohne Hintergrundjobs.

## Voraussetzungen

- Linux-Rechner im Vereinsnetz (dauerhaft eingeschaltet)
- Docker und Docker Compose v2 (`docker compose version` muss eine Version ausgeben)
  - Installation Debian/Ubuntu: https://docs.docker.com/engine/install/
- Ca. 1 GB freier Speicher für das Image plus Platz für die Fotos (ca. 200-400 KB pro Foto)

## Installation

1. Ordner auf den Rechner kopieren (enthält `app.py`, `Dockerfile`, `docker-compose.yml`, `requirements.txt`, `.env.example`) und hineinwechseln:

   ```bash
   cd Zählerablesung
   cp .env.example .env
   ```

2. Admin-Passwort festlegen. Das Kommando fragt nach dem Passwort und gibt einen Hash aus:

   ```bash
   docker compose run --rm app python app.py hash
   ```

   Hash kopieren und in `.env` hinter `ADMIN_PASSWORD_HASH=` einfügen.
   Der Wert muss in **einfachen Anführungszeichen** stehen (der Hash enthält `$`).

   Hinweis: Der erste Aufruf baut das Image und dauert ein paar Minuten. Falls Compose wegen
   der fehlenden Werte in `.env` meckert, trage vorher irgendeinen Platzhalter ein.

3. Geheimen Schlüssel erzeugen und in `.env` hinter `SECRET_KEY=` eintragen (ebenfalls in einfachen Anführungszeichen):

   ```bash
   python3 -c "import secrets;print(secrets.token_hex(32))"
   ```

4. Starten:

   ```bash
   docker compose up -d --build
   ```

5. Prüfen: Im Browser `http://<IP-des-Rechners>:8010` öffnen (IP z. B. mit `hostname -I`).
   Logs ansehen: `docker compose logs -f`

## Konfiguration (.env)

| Variable | Bedeutung |
|---|---|
| `SECRET_KEY` | Geheimer Schlüssel für die Anmeldung (Pflicht) |
| `ADMIN_PASSWORD_HASH` | Hash des Admin-Passworts (Pflicht) |
| `APP_TITLE` | Text in der Kopfzeile jeder Seite, z. B. `'Karrenweg'`. Ohne Angabe steht dort "Zählerablesung". Maximal 60 Zeichen. |
| `APP_CONTACT` | Kontakttext in der Fußzeile jeder Seite, z. B. `'Tel: 0174 1234567'`. Leer lassen oder weglassen = keine Anzeige. Maximal 200 Zeichen. |
| `STORE_GPS` | `'1'` = GPS-Standort aus den Foto-Metadaten mitspeichern. Standard `'0'` (aus), weil der Standort personenbezogen ist. |
| `READING_DECIMALS` | Nachkommastellen im Ziffernblock des Wasserzählers. `'0'` (Standard): `001234` wird 1234. `'2'`: `001234` wird 12,34. |
| `READING_DIGITS` | Gesamtzahl der Ziffern des Wasserzählwerks (z. B. `'6'`), `'0'` = unbekannt. Hilft der Erkennung, die richtige Ziffernfolge zu wählen. |
| `PLAUSIBLE_MAX_JUMP` | Größter plausibler Wasserverbrauch in m³ zwischen zwei Ablesungen (Standard `'50'`). Mehr wird als Unstimmigkeit gemeldet. |
| `STROM_READING_DECIMALS` | Nachkommastellen im Ziffernblock des Stromzählers. `'0'` (Standard): `001234` wird 1234 kWh. `'2'`: `001234` wird 12,34 kWh. |
| `STROM_READING_DIGITS` | Gesamtzahl der Ziffern des Stromzählwerks (z. B. `'6'`), `'0'` = unbekannt. |
| `STROM_PLAUSIBLE_MAX_JUMP` | Größter plausibler Stromverbrauch in kWh zwischen zwei Ablesungen (Standard `'10000'`). Mehr wird als Hinweis gemeldet. |

Nach einer Änderung an `.env` den Container neu erstellen: `docker compose up -d`
(ein einfaches `restart` liest die Datei nicht neu ein). Werte immer in einfachen Anführungszeichen angeben.

## Erste Einrichtung

Die Pächter-Anmeldung ist vorübergehend deaktiviert. Die Startseite `/` ist deshalb leer (Platzhalter für spätere Infos);
Vorstand, Wasserwarte und Stromwart melden sich weiterhin über das Menü (☰) an.

1. `http://<IP>:8010/admin/login` öffnen, mit dem Admin-Passwort anmelden.
2. Unter **Garten anlegen / ändern** die Gartennummer eingeben (z. B. `12`, `1a` oder `1C`; Buchstaben werden klein gespeichert
   und bei Anzeige und Sortierung berücksichtigt). Vorhandene Zählernummern und der PIN-Status erscheinen automatisch.
3. Für einen neuen Garten **Stromzählernummer** und **Wasserzählernummer** eintragen und speichern. Ist das Feld **Neue PIN**
   leer, wird eine zufällige 6-stellige PIN erzeugt und **einmal** in der Meldung angezeigt (in der Datenbank liegen nur Hashes).
   Bei bestehenden Gärten bedeutet leer = unverändert; gespeichert werden nur tatsächlich geänderte Felder.
   Den früheren Menüpunkt **"Alle Gärten auf einmal"** gibt es nicht mehr.
4. **Wasserwart-PINs** setzen (Bereich "Wasserwarte" auf der Vorstandsseite), mindestens für den Haupt-Wasserwart (1).
5. Optional die **Stromwart-PIN** setzen (Bereich "Stromwart" auf der Vorstandsseite).
6. PINs für Pächter später beim Vorstand setzen lassen (Formular "Garten anlegen / ändern" mit neuer PIN); die Pächter-Anmeldung ist derzeit aus.

## Benutzung

- **Pächter (derzeit deaktiviert):** Die Anmeldung mit Gartennummer und PIN ist vorübergehend abgeschaltet.
  Die Startseite zeigt eine leere Seite, die später mit Infos befüllt werden kann; `/upload` ist nur für Vorstand und Wasserwarte nutzbar.
- **Vorstand:** `/admin`: Ablesungen ansehen und löschen, Fotos öffnen, Wasserablesungen für jeden Garten in drei Arten erfassen
  ("Wasser: Jahresablesung rechnungsrelevant erfassen", "Wasser: Zwischenablesung rechnungsrelevant", "Wasser: Zwischenablesung informativ"; Art `J`, `Z`, `ZI`),
  Stromablesungen ebenso ("Strom: Jahresablesung rechnungsrelevant erfassen", "Strom: Zwischenablesung rechnungsrelevant", "Strom: Zwischenablesung informativ"),
  Wasser- und Stromdaten exportieren ("Wasser-CSV-Export" bzw. "Strom-CSV-Export"), Zählernummern pflegen und die Stromwart-PIN setzen.
  Die Buttons stehen in Reihen: oben alle drei Wasser-Buttons, darunter alle drei Strom-Buttons, darunter die beiden CSV-Exporte (im Vorstandsmenü ebenso).
- **Garten anlegen / ändern (nur Vorstand):** Die vier Beschriftungen **Gartennummer**, **Stromzählernummer**, **Wasserzählernummer**
  und **Neue PIN (leer = unverändert)** stehen jeweils über den Textboxen. Sobald eine Gartennummer eingegeben wird, lädt die Seite
  automatisch die vorhandenen Zählernummern und den PIN-Status (PIN gesetzt / nicht gesetzt). Beim Speichern werden nur geänderte
  Felder geschrieben; bleiben die Felder unverändert, ändert sich nichts.
- Die CSV-Dateien enthalten nur vier Spalten: **Zählernummer**, **Ablesedatum**, **Art** und **Zählerstand** (Semikolon, Dezimalkomma, UTF-8 mit BOM). Spaltennamen: `Wasserzaehlernummer`, `Ablesedatum`, `Art`, `Wasserzaehlerstand_m3` bzw. `Stromzaehlernummer`, `Ablesedatum`, `Art`, `Stromzaehlerstand_kWh`. In der Spalte **Art** stehen `J` = Jahresablesung rechnungsrelevant, `Z` = Zwischenablesung rechnungsrelevant oder `ZI` = Zwischenablesung informativ. Dateinamen: `Wasserablesungen_<Datum>.csv` bzw. `Stromablesungen_<Datum>.csv`. Sie lassen sich direkt in deutschem Excel/LibreOffice öffnen.
- Hinweise des Systems (Zählernummer weicht ab, Zählerstand kleiner als zuvor) erscheinen nach dem Speichern.
- **Garten beim Erfassen:** Auf den drei Wasser-Seiten **Jahresablesung rechnungsrelevant erfassen**, **Zwischenablesung rechnungsrelevant** und **Zwischenablesung informativ** sowie den drei Strom-Seiten **Jahresablesung rechnungsrelevant erfassen**, **Zwischenablesung rechnungsrelevant** und **Zwischenablesung informativ** ist das Gartenfeld ein reines Eingabefeld. Die Gartennummer wird direkt eingetippt (z. B. `12`, `12a`, `1C`).
- **Unbekannte Gartennummer anlegen:** Ist eine Gartennummer beim Erfassen unbekannt, erscheint auf der Erfassungsseite die Meldung mit der Eingabe und ein Bereich **Garten … anlegen**. Wasserwarte können so Gärten bei der Wasserablesung anlegen, der Stromwart bei den Stromablesungen, der Vorstand bei beiden. Die passende Zählernummer kann optional mitgegeben werden. Eine Pächter-PIN wird nicht gesetzt; der Vorstand kann sie später vergeben.
- **Stromzählernummer hinterlegen:** Meldet die App beim Erfassen einer Stromablesung, dass für einen Garten keine Stromzählernummer hinterlegt oder die eingetippte Nummer keinem Garten zugeordnet ist, kann der Stromwart (und der Vorstand) die Nummer direkt mitnehmen: Häkchen **Stromzählernummer im Garten hinterlegen** beim Speichern setzen oder die Nummer auf **Letzte Stromzählerstände** im Bereich **Stromzählernummer im Garten hinterlegen** eintragen. Eine Nummer, die bereits zu einem anderen Garten gehört, wird nicht übernommen.
- **Wasserzählernummer hinterlegen:** Meldet die App beim Erfassen einer Wasserablesung, dass für einen Garten keine Wasserzählernummer hinterlegt oder die eingetippte Nummer keinem Garten zugeordnet ist, kann der Wasserwart (und der Vorstand) die Nummer direkt mitnehmen: Häkchen **Wasserzählernummer im Garten hinterlegen** beim Speichern setzen oder die Nummer auf **Letzte Wasserzählerstände** im Bereich **Wasserzählernummer im Garten hinterlegen** eintragen. Eine Nummer, die bereits zu einem anderen Garten gehört, wird nicht übernommen.
- **Wasserablesung von Hand:** Auf den Wasser-Seiten (**Jahresablesung rechnungsrelevant erfassen**, **Zwischenablesung rechnungsrelevant**, **Zwischenablesung informativ**) gibt es neben dem Foto-Weg den Bereich **Von Hand eingeben** (Garten, Zählernummer optional mit Häkchen **Wasserzählernummer im Garten hinterlegen**, Zählerstand in m³, Datum, Notiz). Eine hinterlegte Wasserzählernummer wird beim Eintippen der Gartennummer automatisch übernommen. Ablesungen ohne Foto werden gespeichert, auf Unstimmigkeiten geprüft und im Vorstand mit Foto `–` angezeigt. Unten auf der Seite steht der Button **Letzte Wasserzählerstände**.
- **Menü:** Oben links (☰) öffnet sich das Menü, auch auf der Startseite. Dort führen die Einträge **Wasserwart**, **Stromwart** und **Vorstand** zu den jeweiligen Anmeldungen. Nach der Anmeldung enthält das Menü die wichtigsten Seiten und den Button **Abmelden**.
- **Zählernummer vor dem Foto:** Auf der Upload-Seite kann die Zählernummer optional von Hand eingetragen werden; eine hinterlegte Zählernummer wird beim Eintippen der Gartennummer automatisch übernommen. Sie hat Vorrang vor der automatischen Erkennung.
- **Kontrolle beim Erfassen (nur Vorstand):** Die Prüfseite zeigt die hinterlegte Zählernummer und die letzte Ablesung des Gartens. Weicht die Zählernummer ab, sucht die App sie in der Datenbank und nennt den passenden Garten (die Prüfung läuft auch live beim Tippen). Pächter sehen nur den Hinweis, dass die Nummer nicht zu ihrem Garten passt, keine Daten anderer Gärten.

## Wasserwarte

Es gibt bis zu **4 Wasserwarte** mit je eigener PIN. Sie melden sich über das Menü (☰ → **Wasserwart**) nur mit ihrer PIN an;
die App erkennt an der PIN, wer sich anmeldet. Die PINs legt der Vorstand auf der Vorstandsseite fest (Bereich "Wasserwarte").
Zwei Wasserwarte können nicht dieselbe PIN haben. Wird eine PIN geändert oder der Zugang gesperrt, ist dieser Wasserwart sofort abgemeldet.

Jeder Wasserwart kann:

- für **alle Gärten** Wasserablesungen in drei Arten erfassen: **Jahresablesung rechnungsrelevant erfassen** (Art `J`), **Zwischenablesung rechnungsrelevant** (Art `Z`) und
  **Zwischenablesung informativ** (Art `ZI`), jeweils mit Foto (OCR, mit Bestätigungsseite) oder von Hand
  (inklusive Kontrollbox und Prüfung der Zählernummer wie beim Vorstand),
- die Seite **Letzte Wasserzählerstände** öffnen: pro Garten Zählernummer, letzter Stand, Datum, Art (`J`, `Z` oder `ZI`) und Foto, mit Suchfeld,
- die **Wasserzählernummer** eines Gartens hinterlegen oder korrigieren: direkt beim Erfassen mit dem Häkchen **Wasserzählernummer im Garten hinterlegen**
  (Foto oder von Hand) oder auf **Letzte Wasserzählerstände** im Bereich **Wasserzählernummer im Garten hinterlegen**. Eine Nummer, die bereits zu einem anderen Garten gehört, wird nicht übernommen,
- unbekannte Gartennummern beim Erfassen direkt anlegen (Garten mit optionaler Wasserzählernummer; Pächter-PIN setzt der Vorstand).

Wasserablesungen werden wie Stromablesungen in der gemeinsamen Tabelle `readings` mit `metertype='Wasser'` und Art gespeichert
(`readings.art`: `J` = Jahresablesung rechnungsrelevant, `Z` = Zwischenablesung rechnungsrelevant, `ZI` = Zwischenablesung informativ;
bei Einträgen aus älteren Versionen leer). Die Art bleibt beim Foto-Weg, bei der Handeingabe, bei Fehlermeldungen und beim Anlegen
unbekannter Gärten erhalten und erscheint in **Letzte Wasserzählerstände** sowie in der Vorstandstabelle **Letzte Ablesungen**.

Wasserwarte können **nichts löschen**, Gartennummern oder Pächter-PINs nicht ändern, nicht exportieren und keine Backups laden.

### Haupt-Wasserwart (Wasserwart 1)

Der Haupt-Wasserwart hat zusätzlich die Seite **Verwaltung** (☰ → Verwaltung, nach der Anmeldung die Startseite):

- **Ablesestand:** welche Gärten seit dem **Stichtag** abgelesen sind und welche noch offen sind (Filter "Nur offene"),
  mit Datum, Stand und wer erfasst hat. Den Stichtag legt der Haupt-Wasserwart fest (ohne Stichtag: 1. Januar des laufenden Jahres).
- **Unstimmigkeiten** ansehen und als erledigt markieren.
- **PINs der Wasserwarte 2-4** setzen oder deren Zugang sperren. Die eigene PIN setzt der Vorstand.

Der Vorstand sieht den Ablesestand ebenfalls (☰ → Ablesestand).

Beim Update von älteren Versionen wird die bisherige einzige Wasserwart-PIN zu **Wasserwart 2** (ohne Verwaltungsrechte).
Die PIN für den Haupt-Wasserwart muss der Vorstand neu setzen.

## Stromwart und Stromzähler

Für die Stromzähler gibt es genau **einen Stromwart** (keine Slots 1–4). Er meldet sich über das Menü (☰ → **Stromwart**) nur mit seiner PIN an;
die PIN legt der Vorstand auf der Vorstandsseite im Bereich "Stromwart" fest (mindestens 4 Zeichen) und kann den Zugang dort sperren.
Wird die PIN geändert oder gesperrt, ist der Stromwart sofort abgemeldet.

Der Stromwart kann:

- die Seite **Letzte Stromzählerstände** (`/stromwart`) öffnen: pro Garten Stromzählernummer, letzter Stand (kWh), Datum, Art (`J`, `Z` oder `ZI`) und Foto, mit Suchfeld,
- für **alle Gärten** Stromablesungen in drei Arten erfassen: **Jahresablesung rechnungsrelevant erfassen** (Art `J`), **Zwischenablesung rechnungsrelevant** (Art `Z`) und
  **Zwischenablesung informativ** (Art `ZI`), jeweils mit Foto (OCR wie beim Wasserzähler, mit Bestätigungsseite) oder von Hand
  (Garten, Stromzählernummer optional, Stand in kWh, Datum, Notiz). Die Gartennummer wird ins Gartenfeld eingetippt
  (z. B. `1a`, `1C`; Groß-/Kleinschreibung egal); eine bekannte Stromzählernummer wird automatisch ins Formular übernommen. Gartennummern mit Buchstaben wie
  `1a`, `1b` oder `1C` werden unterstützt (Groß-/Kleinschreibung egal, gespeichert wird klein, sortiert wird `1, 1a, 1b, 1c, 2, ...`),
- wie die Wasserwarte unbekannte Gartennummern beim Erfassen direkt anlegen (Garten mit optionaler Stromzählernummer; Pächter-PIN setzt der Vorstand),
- die **Stromzählernummer** eines Gartens hinterlegen oder korrigieren: direkt beim Erfassen mit dem Häkchen **Stromzählernummer im Garten hinterlegen**
  oder auf **Letzte Stromzählerstände** im Bereich **Stromzählernummer im Garten hinterlegen**. Eine Nummer, die bereits zu einem anderen Garten gehört, wird nicht übernommen,
- **nichts löschen**, Gartennummern, Wasserzählernummern oder Pächter-PINs nicht ändern, nicht exportieren und keine Backups laden.

Die Stromzähler gehören zu denselben Gärten wie die Wasserzähler. Jeder Garten kann eine eigene **Stromzählernummer** haben
(Feld "Stromzählernummer" im Vorstandsbereich). Wasser- und Stromablesungen stehen gemeinsam in der Tabelle `readings`:
`metertype` enthält `Wasser` oder `Strom`, `art` enthält `J` (Jahresablesung rechnungsrelevant), `Z` (Zwischenablesung rechnungsrelevant)
oder `ZI` (Zwischenablesung informativ). Bei Einträgen aus älteren Versionen ist `art` leer. Die Datenbank wird beim Start automatisch
erweitert: Spalten `readings.metertype` und `readings.art`, Spalte `gardens.strom_meter_no` für die Stromzählernummer und Spalte
`photo_meta.kind` (`wasser`/`strom`) zur Trennung der Fotos. Gab es in einer älteren Version die separate Tabelle `strom_readings`,
werden deren Zeilen beim Start automatisch mit `metertype='Strom'` nach `readings` übernommen; `strom_readings` entfällt danach. Bestehende Gartennummern werden beim Start einheitlich normalisiert (klein, ohne Leerzeichen und führende Nullen;
aus `1C` wird `1c`, aus ` 037 a ` wird `37a`), damit sie überall gefunden werden. Gesucht wird zusätzlich über `find_garden()`
anhand der normalisierten Nummer. Wird eine Gartennummer nicht gefunden, zeigt die Meldung zur Kontrolle die empfangene Eingabe an. Pächter und Wasserwarte sehen keine Stromfotos und keine Stromdaten.
Der Vorstand sieht die letzten Stromzählerstände unter `/stromwart` und exportiert die Stromdaten über **Strom-CSV-Export**
(`Stromablesungen_<Datum>.csv` mit den Spalten `Stromzaehlernummer`, `Ablesedatum`, `Art`, `Stromzaehlerstand_kWh`); die drei Ablesearten sind auch im Vorstandsmenü und auf der Vorstandsseite verfügbar.
Die OCR-Einstellungen für Strom stehen getrennt in der `.env` (`STROM_READING_DECIMALS`,
`STROM_READING_DIGITS`, `STROM_PLAUSIBLE_MAX_JUMP`).

## Foto-Metadaten

Beim Hochladen liest die App die Metadaten des **Originalfotos** und speichert sie in der Datenbank (Tabelle `photo_meta`):
Aufnahmezeitpunkt (EXIF), Kamera (Hersteller und Modell), Auflösung und Dateigröße des Originals, Originaldateiname,
Zeitpunkt des Hochladens und die Rolle (Pächter, Wasserwart, Stromwart, Vorstand). Das gespeicherte Foto selbst ist verkleinert und enthält keine EXIF-Daten mehr.

- Der Vorstand sieht Aufnahmezeit und Kamera in der Ablesungs-Tabelle. Die Metadaten stehen in der Datenbank und in den Backups; der CSV-Export enthält nur Zählernummer, Ablesedatum, Art und Zählerstand.
- Der **GPS-Standort** wird nur gespeichert, wenn in der `.env` `STORE_GPS='1'` steht (Standard: aus). Er ist personenbezogen;
  bitte nur aktivieren, wenn der Verein die Pächter darüber informiert hat.
- Nicht jedes Foto enthält Metadaten (z. B. wenn die Kamera-App sie entfernt). Dann bleiben die Felder leer.
- Die Metadaten sind in den Backups enthalten (sie liegen in der Datenbank).

## Zählerstand-Erkennung (OpenCV + Tesseract)

```
Foto → OpenCV (Bildoptimierung) → Bereich mit Zählerstand → Graustufen / Kontrast / Schwellwert
     → Tesseract (nur Ziffern) → "001234" → Plausibilitätsprüfung → Zählerstand (z. B. 12,34 m³)
```

1. **Bereich finden:** OpenCV sucht breite, dichte Ziffernzeilen im Foto (bis zu drei Kandidaten).
2. **Aufbereiten:** Ausschnitt auf einheitliche Höhe skalieren, Schiefstand bis 10 Grad korrigieren, Kontrast (CLAHE), Rauschen mindern,
   dann drei Varianten (Otsu-Schwellwert, adaptiver Schwellwert, invertiert).
3. **Lesen:** Tesseract liest jede Variante nur mit Ziffern; die Konfidenz wird mitgespeichert.
4. **Plausibilität:** Die Kandidaten werden bewertet. Passt die Stellenanzahl (`READING_DIGITS`) und liegt der Wert zwischen dem letzten
   Stand und dem letzten Stand plus `PLAUSIBLE_MAX_JUMP`, gewinnt er. Die Zählernummer wird getrennt über das ganze Foto gesucht.
5. **Bestätigen:** Der Vorschlag steht auf der Prüfseite; der Nutzer bestätigt oder korrigiert. Dort erscheint auch ein Live-Hinweis,
   ob der Stand plausibel ist (Pächter sehen dabei keine Werte, nur "wirkt zu niedrig/hoch/plausibel").

Ohne OpenCV (z. B. wenn die Installation fehlschlägt) fällt die App automatisch auf die einfache Tesseract-Erkennung zurück.
Auf 32-Bit-Raspberry-Pi-Systemen kann der Docker-Build von OpenCV scheitern; dann die Zeile `opencv-python-headless` aus
`requirements.txt` entfernen. Der erste Docker-Build dauert wegen OpenCV länger, das Image wird etwa 100 MB größer.

**Wichtig:** Die Erkennung wurde mit künstlichen Testbildern geprüft, nicht mit echten Zählerfotos. Wie gut sie bei euren Zählern
funktioniert, zeigen die OCR-Ergebnisse in der Datenbank und die Spalte **OCR-Stand** in der Vorstandstabelle nach einigen Wochen.
Die Zahl `001234` entspricht je nach Zähler 1234 oder 12,34 m³; stellt die Nachkommastellen mit `READING_DECIMALS` passend zu eurem Zählwerk ein.
Beim Stromzähler läuft dieselbe Erkennung; dafür gelten `STROM_READING_DECIMALS`, `STROM_READING_DIGITS` und `STROM_PLAUSIBLE_MAX_JUMP`.

## Unstimmigkeiten (Vorstand)

Beim Speichern einer Ablesung (Wasser und Strom) prüft die App automatisch und vermerkt Auffälligkeiten in der Tabelle `issues`
mit der Spalte `metertype` (`Wasser` oder `Strom`). Der Vorstand sieht sie auf der
Vorstandsseite im Bereich **Unstimmigkeiten** (mit Zähler der offenen Fälle, auch im Menü und Spalte **Metertype**) und markiert sie mit **Erledigt**.
Der CSV-Export enthält die Unstimmigkeiten nicht. Wasserwarte (außer dem Haupt-Wasserwart) und Pächter sehen diese Liste nicht.
Der Haupt-Wasserwart sieht nur Wasser-Unstimmigkeiten; Strom-Unstimmigkeiten sieht nur der Vorstand.

| Art | Auslöser |
|---|---|
| Zählernummer | weicht von der hinterlegten ab (mit Hinweis, zu welchem Garten die Nummer gehört) |
| Zählernummer fehlt (Info) | bei der Ablesung wurde keine Zählernummer angegeben |
| Zählerstand zu niedrig | kleiner als die letzte Ablesung des Gartens (je Zählerart) |
| Hoher Verbrauch | mehr als `PLAUSIBLE_MAX_JUMP` m³ (Wasser) bzw. `STROM_PLAUSIBLE_MAX_JUMP` kWh (Strom) seit der letzten Ablesung |
| Doppelte Ablesung | für den Garten gibt es schon eine Ablesung am selben Tag (je Zählerart) |
| Foto-Datum | Aufnahmedatum des Fotos weicht mehr als 3 Tage vom Ablesedatum ab |
| OCR korrigiert (Info) | der gespeicherte Stand weicht vom OCR-Vorschlag ab |

Löscht der Vorstand eine Ablesung, werden ihre Unstimmigkeiten mit gelöscht. Die Tabelle ist in den Backups enthalten.

## OCR-Ergebnisse (getrennt gespeichert)

Der automatisch erkannte Wert wird **unverändert** in einer eigenen Tabelle (`ocr_results`) abgelegt, getrennt vom bestätigten Wert
in `readings` (Wasser und Strom über `metertype` unterschieden): erkannte Zählernummer, erkannte Ziffernfolge des Zählerstands (z. B. `001234`), Rohtext, Methode (z. B. `opencv-otsu`), Konfidenz, OCR-Version und Zeitpunkt.
So lässt sich später messen, wie oft die Erkennung stimmt und wo sie korrigiert werden musste.

- Vorstandstabelle: Spalte **OCR-Stand**. Sie zeigt den erkannten Wert, mit dem Zusatz "(korrigiert)", wenn der gespeicherte Stand abweicht,
  oder "nicht erkannt", wenn die OCR nichts gefunden hat. Bei Ablesungen aus älteren Versionen steht dort "–".
- Die OCR-Ergebnisse stehen in der Datenbank und in den Backups; der CSV-Export enthält nur Zählernummer, Ablesedatum, Art und Zählerstand.
  In der Datenbank werden Vorschlag und bestätigter Wert verglichen (`nein` = Vorschlag unverändert übernommen, `ja` = vom Nutzer korrigiert,
  `nicht erkannt` = OCR fand nichts; leer = kein OCR-Ergebnis, ältere Version).
- Eine von Hand auf der Upload-Seite eingetippte Zählernummer überschreibt nur den Vorschlag auf der Prüfseite, das reine OCR-Ergebnis bleibt erhalten.
- Die Tabelle ist in den Backups enthalten.

## Foto mit dem Smartphone aufnehmen

Auf der Upload-Seite gibt es zwei Buttons:

- **Wasserzähler fotografieren**: öffnet direkt die Kamera des Handys. Nach der Aufnahme erscheint eine Vorschau. Ist das Zahlenfeld gut lesbar, auf **Hochladen** tippen, sonst **Anderes Foto aufnehmen**.
- **Foto aus Galerie wählen**: für bereits aufgenommene Bilder.

Das funktioniert im Vereins-WLAN auch ohne HTTPS, weil die Kamera-App des Handys verwendet wird.
Je nach Handy und Browser fragt das Gerät ggf. einmal, ob die Kamera oder die Galerie genutzt werden soll.
Tipp für gute OCR-Ergebnisse: Zähler von vorn und gerade fotografieren, Zahlenfeld scharf, keine Spiegelung (ggf. Blitz aus).
Ohne Foto geht es auf derselben Seite im Bereich **Von Hand eingeben**.

## Daten und Backup

**Backup im Vorstandsbereich** (☰ → Backup oder Seite "Vorstand", Bereich "Backup"):

- **Datenbank (.db):** konsistente Kopie von `daten.db` mit allen Wasser- und Stromablesungen, Gärten und Einstellungen (Download `zaehlerablesung_backup_<Datum>.db`).
- **Komplett mit Fotos (ZIP):** Datenbank plus alle Wasser- und Stromzähler-Fotos (Download `zaehlerablesung_backup_komplett_<Datum>.zip`).

Die Datei enthält auch die gehashten PINs, bitte sicher aufbewahren. Wiederherstellen einer `.db`-Datei (App vorher stoppen):

```bash
docker compose down
docker run --rm -v zaehlerablesung_zaehler_data:/d -v "$PWD":/b alpine sh -c "cp /b/zaehlerablesung_backup_DATUM.db /d/daten.db && chown 1000 /d/daten.db"
docker compose up -d
```

Alternativ das ganze Docker-Volume sichern (siehe unten):

Datenbank (`daten.db`) und Fotos liegen im Docker-Volume `zaehler_data` (bleibt bei Updates erhalten).

**Datenbankdatei umbenannt (ab 1.40):** Die bisherige Datei `zaehlerablesung.db` (bzw. bei ganz alten Ständen `wasser.db`) im Volume wird beim ersten Start automatisch in `daten.db` umbenannt; die vorhandenen Daten bleiben erhalten. Beim Wiederherstellen eines älteren Backups die Datei deshalb als `daten.db` ins Volume legen (alte Dateien werden nur übernommen, solange `daten.db` noch nicht existiert).

**Volume nach Update von 1.20 oder älter:** Das Volume heißt jetzt `zaehler_data` statt `wasser_data`. Ohne Übernahme startet die App mit leerer Datenbank. Vor dem ersten Start mit der neuen Version die Daten einmalig kopieren (App vorher stoppen):

```bash
docker compose down
docker compose up --no-start          # legt das neue Volume an
docker volume ls                      # alten Namen (…_wasser_data) und neuen Namen (…_zaehler_data) ablesen
docker run --rm -v <alter_name>:/alt:ro -v <neuer_name>:/neu alpine sh -c "cp -a /alt/. /neu/ && chown -R 1000 /neu"
docker compose up -d
```

Backup (Archiv im aktuellen Ordner):

```bash
docker run --rm -v zaehlerablesung_zaehler_data:/d -v "$PWD":/b alpine tar czf /b/backup-$(date +%F).tgz -C /d .
```

Der Volume-Name hängt vom Ordnernamen ab; `docker volume ls` zeigt den richtigen Namen.

Wiederherstellen (App vorher stoppen: `docker compose down`):

```bash
docker run --rm -v zaehlerablesung_zaehler_data:/d -v "$PWD":/b alpine sh -c "cd /d && tar xzf /b/backup-DATUM.tgz && chown -R 1000 /d"
docker compose up -d
```

Empfehlung: Backup nach jeder Ablesungsrunde von Hand machen und zusätzlich die CSV aufbewahren.

## Update, Stoppen, Neustart

```bash
docker compose up -d --build   # Update nach Änderung an app.py
docker compose down            # Stoppen (Daten bleiben erhalten)
docker compose restart         # Neustart
```

Nach einem Rechner-Neustart startet der Container automatisch (`restart: unless-stopped`),
sofern der Docker-Dienst beim Booten aktiv ist (`sudo systemctl enable docker`).

## Fehlerbehebung

| Problem | Lösung |
|---|---|
| Seite nicht erreichbar | `docker compose ps` und `docker compose logs`; Firewall: Port 8010 im LAN freigeben (z. B. `sudo ufw allow from 192.168.0.0/16 to any port 8010`, Netz anpassen) |
| `KeyError: 'SECRET_KEY'` | `.env` fehlt oder `SECRET_KEY` nicht gesetzt |
| Admin-Login klappt nicht | Hash neu erzeugen; Wert in `.env` in einfachen Anführungszeichen; danach `docker compose up -d` |
| "Zu viele Versuche" | 10 Minuten warten oder `docker compose restart` |
| OCR liest falsche Zahlen | Foto näher, gerade und ohne Spiegelung aufnehmen; Werte im Bestätigungsschritt korrigieren |
| Foto-Upload bricht ab | Maximale Dateigröße ist 25 MB (Handy-Fotos sind meist 3-10 MB) |

## Sicherheit und späterer Internetzugang

- Im lokalen Netz reicht der aktuelle Stand. Passwörter/Schlüssel stehen nur in `.env` (nicht ins Repository, nicht ins Image).
- **Vor einer Freigabe ins Internet** einen Reverse-Proxy mit HTTPS (z. B. Caddy oder nginx mit Let's Encrypt)
  davorsetzen und in `docker-compose.yml` den Port nur an localhost binden: `"127.0.0.1:8010:8010"`.
- Kosten: Der Betrieb verursacht keine laufenden Kosten außer Strom. Nutzt du später einen Cloud-Dienst
  (z. B. VPS, Tunnel, Domain), dort sofort ein Budget mit E-Mail-Alarm einrichten (z. B. bei 5 €, 80 % und 100 %).

## Versionierung und Änderungsprotokoll

Die Version hat das Format `JJJJ-MM-TT_#.##`: Datum der Änderung, Unterstrich, laufende Nummer
(bei jeder Änderung um eins erhöht). Sie steht in `app.py` (Konstante `VERSION`), unten auf jeder Seite der App
und im Namen der ZIP-Datei (`Zaehlerablesung_<Version>_Beta.zip`). Die App befindet sich in der Beta-Phase, das steht als "Beta" hinter der Version. Welche Version läuft, siehst du also direkt im Browser.

| Version | Änderung |
|---|---|
| 2026-12-30_1.40 Beta | Datenbankdatei heißt `daten.db` statt `zaehlerablesung.db` (ganz alte `wasser.db`); bestehende Dateien werden beim ersten Start automatisch umbenannt. Komplett-Backup enthält `daten.db` |
| 2026-12-30_1.39 Beta | Unstimmigkeiten (Tabelle `issues`): Spalte `metertype` (`Wasser`/`Strom`), auch Stromablesungen werden auf Unstimmigkeiten geprüft und mit `Wasser`/`Strom` gespeichert; Anzeige mit Spalte `Metertype` |
| 2026-12-30_1.38 Beta | Vorstandsseite und Vorstandsmenü: alle Wasser-Buttons in einer Reihe, darunter alle Strom-Buttons, darunter die beiden CSV-Exporte (Wasser und Strom) |
| 2026-12-30_1.37 Beta | Einheitliche Tabelle `readings` für Wasser- und Stromablesungen mit neuen Spalten `metertype` (`Wasser` oder `Strom`) und `art` (`J`, `Z` oder `ZI`); bestehende Tabelle `strom_readings` wird beim Start automatisch nach `readings` übernommen (`metertype='Strom'`) und entfernt. Bezeichnungen der Arten: `J` = Jahresablesung rechnungsrelevant, `Z` = Zwischenablesung rechnungsrelevant, `ZI` = Zwischenablesung informativ (auch in Buttons und Meldungen); Vorstandstabelle **Letzte Ablesungen** zeigt beide Zählertypen mit Spalte **Metertype** |
| 2026-12-30_1.36 Beta | Eigenes App-Icon (`icon.png`) in Grün `#1f5130` wie Kopfzeile/Buttons: erscheint im Browser-Tab (Favicon), auf dem Homescreen (Apple-Touch-Icon) und als Icon der Web-App; `Dockerfile` kopiert `icon.png` mit ins Image |
| 2026-12-30_1.35 Beta | Strom-CSV-Export heißt jetzt `Stromablesungen_<Datum>.csv` (vorher `stromablesungen_<Datum>.csv`) |
| 2026-12-30_1.34 Beta | Wasser-CSV-Export heißt jetzt `Wasserablesungen_<Datum>.csv` (vorher `ablesungen_<Datum>.csv`) |
| 2026-12-30_1.33 Beta | Wasserablesungen ebenfalls nach Art getrennt: Buttons **Jahresablesung erfassen** (Art `J`), **Zwischenablesung** (Art `Z`) und **Zwischenablesung informativ** (Art `ZI`) für Wasserwarte und Vorstand; neue Spalte `readings.art` (bei alten Einträgen leer); Spalte **Art** in **Letzte Wasserzählerstände** und **Letzte Ablesungen**; CSV-Exporte (Wasser und Strom) enthalten nur noch vier Spalten: Zählernummer, Ablesedatum, Art, Zählerstand |
| 2026-12-30_1.32 Beta | Stromablesungen nach Art getrennt: Buttons **Jahresablesung erfassen** (Art `J`), **Zwischenablesung** (Art `Z`) und **Zwischenablesung informativ** (Art `ZI`) im Stromwart- und Vorstandsmenü sowie auf den Seiten; neue Spalte `strom_readings.art` (bei alten Einträgen leer); Spalte **Art** in **Letzte Stromzählerstände** und im Strom-CSV-Export |
| 2026-12-23_1.31 Beta | Wasserwart (und Vorstand) kann die Wasserzählernummer eines Gartens hinterlegen oder korrigieren: Häkchen „Wasserzählernummer im Garten hinterlegen“ beim Speichern einer Wasserablesung (Foto oder von Hand) sowie Bereich „Wasserzählernummer im Garten hinterlegen“ auf **Letzte Wasserzählerstände**; Button **Letzte Wasserzählerstände** unten auf **Wasserablesung erfassen**; Nummern, die bereits zu einem anderen Garten gehören, werden abgelehnt |
| 2026-12-23_1.30 Beta | Stromwart (und Vorstand) kann die Stromzählernummer eines Gartens hinterlegen oder korrigieren: Häkchen „Stromzählernummer im Garten hinterlegen“ beim Speichern einer Stromablesung (Foto oder von Hand) sowie Bereich „Stromzählernummer im Garten hinterlegen“ auf **Letzte Stromzählerstände**; Nummern, die bereits zu einem anderen Garten gehören, werden abgelehnt |
| 2026-12-23_1.29 Beta | Unbekannte Gartennummer beim Erfassen: Wasserwart (Wasserablesung) und Stromwart (Stromablesung) können den Garten direkt auf der Erfassungsseite anlegen, optional mit passender Zählernummer; Pächter-PIN setzt der Vorstand. Bestehende Gärten werden nicht überschrieben |
| 2026-12-23_1.28 Beta | Wasserablesung: Bereich „Von Hand eingeben“ ergänzt (wie bei der Stromablesung): Garten, Zählernummer (optional), Zählerstand (m³), Datum und Notiz; hinterlegte Wasserzählernummer wird automatisch übernommen. Ablesungen ohne Foto werden gespeichert, auf Unstimmigkeiten geprüft und im Vorstandsbereich mit „–“ statt totem Foto-Link angezeigt |
| 2026-12-23_1.27 Beta | Gartennummern werden beim Start vollständig normalisiert (auch Leerzeichen und führende Nullen entfernt) und Verweise in allen Tabellen angepasst; Garten-Suche über `find_garden()` vergleicht normalisiert; Fehlermeldung „Gartennummer unbekannt“ zeigt die empfangene Eingabe. Behebt unbekannte Gartennummern durch alte Schreibweisen in der Datenbank |
| 2026-12-23_1.26 Beta | Gartenfeld bei Wasser- und Stromablesung ist jetzt ein reines Eingabefeld ohne Datalist/Drop-down; die Gartennummer wird per Hand eingetippt. Behebt „Gartennummer unbekannt“ beim Speichern von Stromablesungen von Hand, wenn die Vorschlagsliste die Gartennummer verfälscht hat |
| 2026-12-23_1.25 Beta | Gartenfeld bei Wasser- und Stromablesung von Drop-down auf Eingabefeld mit Vorschlagsliste umgestellt: Gartennummer kann per Hand eingetippt oder aus der Liste gewählt werden; automatische Übernahme der Stromzählernummer bleibt erhalten |
| 2026-12-23_1.24 Beta | Wasser-CSV: Spalten `Zaehlernummer`/`Zaehlerstand_m3` in `Wasserzaehlernummer`/`Wasserzaehlerstand_m3` umbenannt, OCR-Spalten entsprechend in `OCR_Wasserzaehlernummer`/`OCR_Wasserzaehlerstand` |
| 2026-12-23_1.23 Beta | Schaltflächen und Menüeinträge klarer beschriftet: "Wasserablesung erfassen" (vorher "Ablesung erfassen"), "Wasser-CSV-Export" (vorher "CSV exportieren") und "Strom-CSV-Export" (vorher "Strom-CSV exportieren") |
| 2026-12-23_1.22 Beta | Datenbankdatei von `wasser.db` in `zaehlerablesung.db` umbenannt; bestehende `wasser.db` wird beim ersten Start automatisch umbenannt. Backup-Downloads heißen `zaehlerablesung_backup_...`, das Komplett-Backup enthält `zaehlerablesung.db` |
| 2026-12-23_1.21 Beta | Docker-Volume von `wasser_data` in `zaehler_data` umbenannt (Hinweis zum Übernehmen vorhandener Daten siehe Abschnitt "Daten und Backup") |
| 2026-12-23_1.20 Beta | Projektname **Zählerablesung** (Titel, Standard-Kopfzeile, ZIP-Name `Zaehlerablesung_...`); Pächter-Anmeldung vorübergehend deaktiviert (Startseite leer, `/upload` nur für Vorstand/Wasserwarte); "Alle Gärten auf einmal" entfernt; Vorstandsformular "Garten anlegen / ändern" mit Beschriftungen über den Feldern, automatischer Anzeige vorhandener Zählernummern und PIN-Status sowie Speichern nur geänderter Felder; Stromwart-Gartenauswahl zeigt `Gartennummer – Stromzähler <Nr>` (ohne "kein Stromzähler") und unterstützt Gartennummern mit Buchstaben wie `1a`, `1b`, `1C` inklusive Sortierung; Gartennummern werden einheitlich klein gespeichert/verglichen; neue Gärten mit leerer PIN zeigen die erzeugte PIN einmal an |
| 2026-12-23_1.19 Beta | Stromzähler: eigener Zugang Stromwart (eine PIN, vom Vorstand setzbar), Seite `/stromwart` mit letzten Stromzählerständen aller Gärten, Stromablesung mit Foto-OCR oder von Hand, Strom-Zählernummer je Garten, Strom-CSV-Export im Vorstandsbereich; Datenbank um Tabelle `strom_readings` sowie `gardens.strom_meter_no` und `photo_meta.kind` erweitert |
| 2026-10-12_1.18 Beta | Bis zu 4 Wasserwarte mit eigener PIN; Haupt-Wasserwart (1) mit Seite "Verwaltung": Ablesestand seit Stichtag, Unstimmigkeiten bearbeiten, PINs der Wasserwarte 2-4 setzen/sperren; bisherige Wasserwart-PIN wird Wasserwart 2; "Hochgeladen von" nennt die Nummer des Wasserwarts |
| 2026-10-12_1.17 Beta | Alte Fotos (Zufallsnamen) werden beim Start einmalig in `Jahr_Monat_Tag-Gartennr.jpg` umbenannt (Datum = Tag des Hochladens), die Verweise in der Datenbank werden angepasst; Fotos ohne Gartenzuordnung bleiben unverändert |
| 2026-10-12_1.16 Beta | Gartennummern mit Buchstaben (z. B. 12a); Fotos heißen jetzt `Jahr_Monat_Tag-Gartennr.jpg` (z. B. `2026_10_12-12a.jpg`, weitere am selben Tag `_2`, `_3`); Pächter sehen nur Fotos des eigenen Gartens; bestehende Datenbanken werden beim Start automatisch umgestellt |
| 2026-10-08_1.15 Beta | Erkennung mit OpenCV (Zahlenfeld finden, Kontrast/Schwellwert, Schiefstand) plus Plausibilitätsprüfung; Unstimmigkeiten werden in der Datenbank vermerkt und dem Vorstand angezeigt (Tabelle `issues`) |
| 2026-10-08_1.14 Beta | Korrektur: Spalte OCR-Stand zeigte "– (korrigiert)", wenn die OCR nichts erkannt hatte. Jetzt "nicht erkannt"; CSV mit getrennten Spalten für Stand und Nummer |
| 2026-10-08_1.13 Beta | Automatisch erkannte Werte (OCR) werden getrennt in der Datenbank gespeichert (Tabelle `ocr_results`), mit Spalten im CSV-Export und Anzeige in der Vorstandstabelle |
| 2026-10-08_1.12 Beta | Foto-Metadaten (Aufnahmezeit, Kamera, Auflösung, Größe, Originalname, Hochlade-Zeit und -Rolle) in der Datenbank und im CSV-Export; Fußzeile "Entwicklung: Eddie Euwen"; Korrektur: leere Notizen erschienen im CSV-Export als `'` |
| 2026-10-08_1.11 Beta | Startseite "Wasserzähler erfassen"; Beta-Kennzeichnung; Rolle Wasserwart (eigene PIN, erfasst alle Gärten, sieht die letzten Zählerstände); Backup der Datenbank im Vorstandsbereich |
| 2026-10-07_1.10 | Hamburger-Menü auch auf der Startseite (Eintrag "Vorstand"); Abmelden als Button |
| 2026-10-07_1.09 | Port 8010; Hamburger-Menü; Zählernummer beim Upload eintippbar; Kontrollbox für den Vorstand (hinterlegte Zählernummer, letzte Ablesung) und Suche des Gartens bei abweichender Zählernummer |
| 2026-10-07_1.08 | Smartphone: nach dem Fotografieren erscheint eine Vorschau, erst der Button "Hochladen" sendet das Foto (oder "Anderes Foto aufnehmen") |
| 2026-10-07_1.07 | Smartphone: großer Button "Wasserzähler fotografieren" öffnet direkt die Kamera, zweiter Button für die Galerie, Foto wird automatisch gesendet; Upload-Limit 25 MB |
| 2026-10-07_1.06 | Kontakttext in der Fußzeile (`APP_CONTACT` in `.env`, z. B. Telefonnummer) |
| 2026-10-07_1.05 | Kopfzeile mit frei wählbarem Text (`APP_TITLE` in `.env`, z. B. Karrenweg) |
| 2026-10-07_1.04 | Versionsnummer in App und ZIP-Name, README mit Änderungsprotokoll |
| 2026-10-07_1.03 | Responsive Oberfläche: große Bedienelemente am Handy, mehrspaltiges Layout am Desktop |
| 2026-10-07_1.02 | Installationsbeschreibung (README) |
| 2026-10-07_1.01 | Docker: Dockerfile, docker-compose.yml, .env.example |
| 2026-10-07_1.00 | Erste Version: Upload mit OCR, SQLite, PIN pro Garten, Admin-Bereich, CSV-Export |

### Update einspielen

1. Neue ZIP entpacken und die Dateien über den alten Ordner kopieren. **Die Datei `.env` bleibt unverändert.**
2. `docker compose up -d --build`
3. Version unten auf der Seite prüfen. Daten und Fotos bleiben im Docker-Volume erhalten.
