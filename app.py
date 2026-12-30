"""Zählerablesung für Kleingärten (Wasser- und Stromzähler). Start: python app.py  (Hash erzeugen: python app.py hash)"""
import os, sys, re, csv, io, time, secrets, sqlite3, getpass, tempfile, zipfile, hashlib
from datetime import date, datetime
from urllib.parse import urlencode
from flask import (send_file, jsonify, Flask, request, session, redirect, render_template_string, send_from_directory,
                   Response, flash, g, abort)
from werkzeug.security import generate_password_hash, check_password_hash
from PIL import Image, ImageOps
import pytesseract

try:
    import cv2
    import numpy as np
except ImportError:  # OpenCV ist optional: ohne OpenCV läuft die einfache Erkennung wie bisher
    cv2 = None

if len(sys.argv) > 1 and sys.argv[1] == "hash":
    print(generate_password_hash(getpass.getpass("Admin-Passwort: ")))
    sys.exit()

VERSION = "2026-12-30_1.40"  # Format: Datum der Änderung _ laufende Nummer
STAGE = "Beta"
LESE_ART = {"J": "Jahresablesung rechnungsrelevant", "Z": "Zwischenablesung rechnungsrelevant", "ZI": "Zwischenablesung informativ"}  # Art der Ablesung (Wasser und Strom)
DATA = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
DB_PATH = os.path.join(DATA, "daten.db")  # Datenbankdatei (bis 1.39: zaehlerablesung.db, bis 1.21: wasser.db)
OLD_DB_PATHS = [os.path.join(DATA, "zaehlerablesung.db"), os.path.join(DATA, "wasser.db")]  # alte Namen, werden beim Start umbenannt
PHOTOS = os.path.join(DATA, "photos")
os.makedirs(PHOTOS, exist_ok=True)
app = Flask(__name__)
@app.context_processor
def inject_version():
    return {"version": VERSION, "stage": STAGE, "app_title": APP_TITLE, "contact": APP_CONTACT,
            "art_name": lambda code: LESE_ART.get(code, code or "–")}


app.secret_key = os.environ["SECRET_KEY"]  # nie im Code speichern
app.config.update(MAX_CONTENT_LENGTH=25 * 1024 * 1024, SESSION_COOKIE_SAMESITE="Lax", SESSION_COOKIE_HTTPONLY=True)
ADMIN_HASH = os.environ.get("ADMIN_PASSWORD_HASH", "")
APP_TITLE = os.environ.get("APP_TITLE", "Zählerablesung").strip()[:60] or "Zählerablesung"  # Kopfzeile, per .env änderbar
def _env_num(name, default, cast=float):
    try:
        return cast(os.environ.get(name, "") or default)
    except ValueError:
        return cast(default)


READING_DECIMALS = _env_num("READING_DECIMALS", 0, int)  # Nachkommastellen im Ziffernblock (z. B. 2: 001234 = 12,34)
READING_DIGITS = _env_num("READING_DIGITS", 0, int)      # Gesamtzahl der Ziffern des Zählwerks (0 = unbekannt)
MAX_JUMP = _env_num("PLAUSIBLE_MAX_JUMP", 50)             # größter plausibler Verbrauch (m³) zwischen zwei Ablesungen
STROM_READING_DECIMALS = _env_num("STROM_READING_DECIMALS", 0, int)  # Nachkommastellen im Strom-Ziffernblock
STROM_READING_DIGITS = _env_num("STROM_READING_DIGITS", 0, int)      # Gesamtzahl der Ziffern des Stromzählers (0 = unbekannt)
STROM_MAX_JUMP = _env_num("STROM_PLAUSIBLE_MAX_JUMP", 10000)         # größter plausibler Verbrauch (kWh) zwischen zwei Ablesungen
STORE_GPS = os.environ.get("STORE_GPS", "0") == "1"  # GPS-Standort aus dem Foto speichern (personenbezogen, Standard: aus)
APP_CONTACT = os.environ.get("APP_CONTACT", "").strip()[:200]  # Kontakttext in der Fußzeile, per .env änderbar
FAILS = {}

SCHEMA = """CREATE TABLE IF NOT EXISTS gardens(nr TEXT PRIMARY KEY, meter_no TEXT DEFAULT '', strom_meter_no TEXT DEFAULT '', pin_hash TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS photo_meta(photo TEXT PRIMARY KEY, garden_nr INTEGER, orig_name TEXT, mime TEXT, orig_bytes INTEGER,
 width INTEGER, height INTEGER, taken_at TEXT, make TEXT, model TEXT, gps_lat REAL, gps_lon REAL, uploaded_at TEXT, uploaded_by TEXT, kind TEXT DEFAULT 'wasser');
CREATE TABLE IF NOT EXISTS ocr_results(photo TEXT PRIMARY KEY, ocr_meter_no TEXT, ocr_reading TEXT, ocr_text TEXT, engine TEXT, created_at TEXT, method TEXT, confidence REAL);
CREATE TABLE IF NOT EXISTS issues(id INTEGER PRIMARY KEY, reading_id INTEGER, garden_nr INTEGER, metertype TEXT DEFAULT 'Wasser', kind TEXT, severity TEXT, message TEXT, created_at TEXT, resolved INTEGER DEFAULT 0, resolved_at TEXT);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS readings(id INTEGER PRIMARY KEY, garden_nr INTEGER NOT NULL, metertype TEXT DEFAULT 'Wasser', meter_no TEXT, reading REAL,
 read_date TEXT NOT NULL, note TEXT DEFAULT '', photo TEXT, created_at TEXT, art TEXT DEFAULT '', FOREIGN KEY(garden_nr) REFERENCES gardens(nr));"""


def db():
    if "db" not in g:
        if not os.path.exists(DB_PATH):  # bisherige Datei beim ersten Start übernehmen (zaehlerablesung.db vor wasser.db)
            for old in OLD_DB_PATHS:
                if not os.path.exists(old):
                    continue
                try:
                    os.replace(old, DB_PATH)
                except FileNotFoundError:
                    pass
                break
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
        g.db.executescript(SCHEMA)
        cols = {r[1] for r in g.db.execute("PRAGMA table_info(ocr_results)")}  # Update älterer Datenbanken
        for name, typ in (("method", "TEXT"), ("confidence", "REAL")):
            if name not in cols:
                g.db.execute(f"ALTER TABLE ocr_results ADD COLUMN {name} {typ}")
        if any(r[1] == "nr" and r[2].upper() == "INTEGER" for r in g.db.execute("PRAGMA table_info(gardens)")):
            # Gartennummer war eine reine Zahl; jetzt Text, damit auch "12a" möglich ist
            g.db.executescript("""BEGIN;
CREATE TABLE gardens_new(nr TEXT PRIMARY KEY, meter_no TEXT DEFAULT '', pin_hash TEXT NOT NULL);
INSERT INTO gardens_new SELECT CAST(nr AS TEXT), meter_no, pin_hash FROM gardens;
DROP TABLE gardens; ALTER TABLE gardens_new RENAME TO gardens; COMMIT;""")
        if "strom_meter_no" not in {r[1] for r in g.db.execute("PRAGMA table_info(gardens)")}:
            g.db.execute("ALTER TABLE gardens ADD COLUMN strom_meter_no TEXT DEFAULT ''")
        if "kind" not in {r[1] for r in g.db.execute("PRAGMA table_info(photo_meta)")}:
            g.db.execute("ALTER TABLE photo_meta ADD COLUMN kind TEXT DEFAULT 'wasser'")
        rcols = {r[1] for r in g.db.execute("PRAGMA table_info(readings)")}
        if "art" not in rcols:
            g.db.execute("ALTER TABLE readings ADD COLUMN art TEXT DEFAULT ''")
        if "metertype" not in rcols:
            g.db.execute("ALTER TABLE readings ADD COLUMN metertype TEXT DEFAULT 'Wasser'")
        g.db.execute("UPDATE readings SET metertype='Wasser' WHERE metertype IS NULL OR metertype=''")
        icols = {r[1] for r in g.db.execute("PRAGMA table_info(issues)")}
        if "metertype" not in icols:
            g.db.execute("ALTER TABLE issues ADD COLUMN metertype TEXT DEFAULT 'Wasser'")
        g.db.execute("UPDATE issues SET metertype='Wasser' WHERE metertype IS NULL OR metertype NOT IN ('Wasser','Strom')")
        # Bei alten Unstimmigkeiten die Zählerart der verknüpften Ablesung übernehmen (Wasser oder Strom)
        g.db.execute("""UPDATE issues SET metertype=(SELECT CASE WHEN r.metertype='Strom' THEN 'Strom' ELSE 'Wasser' END FROM readings r WHERE r.id=issues.reading_id)
                        WHERE reading_id IS NOT NULL AND EXISTS(SELECT 1 FROM readings r WHERE r.id=issues.reading_id)""")
        if g.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='strom_readings'").fetchone():
            # Alte separate Stromtabelle in die gemeinsame Tabelle readings übernehmen (metertype='Strom')
            scols = {r[1] for r in g.db.execute("PRAGMA table_info(strom_readings)")}
            for name, typ in (("art", "TEXT DEFAULT ''"), ("note", "TEXT DEFAULT ''"), ("photo", "TEXT"),
                              ("created_at", "TEXT"), ("meter_no", "TEXT"), ("reading", "REAL")):
                if name not in scols:
                    g.db.execute(f"ALTER TABLE strom_readings ADD COLUMN {name} {typ}")
            g.db.execute("""INSERT INTO readings(garden_nr, metertype, meter_no, reading, read_date, note, photo, created_at, art)
                            SELECT garden_nr, 'Strom', meter_no, reading, read_date, COALESCE(note, ''), photo, created_at, COALESCE(art, '')
                            FROM strom_readings""")
            g.db.execute("DROP TABLE strom_readings")
        # Gartennummern auf einheitliche Form bringen (klein, ohne Leerzeichen und führende Nullen),
        # damit Groß-/Kleinschreibung und alte Schreibweisen überall zusammenpassen
        for old in [r[0] for r in g.db.execute("SELECT nr FROM gardens")]:
            new = garden_nr(old)
            if not new or new == old:
                continue
            if g.db.execute("SELECT 1 FROM gardens WHERE nr=?", (new,)).fetchone():
                g.db.execute("DELETE FROM gardens WHERE nr=?", (old,))
            else:
                g.db.execute("UPDATE gardens SET nr=? WHERE nr=?", (new, old))
            for table in ("readings", "photo_meta", "issues"):
                g.db.execute(f"UPDATE {table} SET garden_nr=? WHERE garden_nr=?", (new, old))
        # bisher gab es nur eine Wasserwart-PIN: sie wird Wasserwart 2 (ohne Verwaltungsrechte)
        g.db.execute("UPDATE OR IGNORE settings SET key='wart_pin_hash_2' WHERE key='wart_pin_hash'")
        g.db.execute("DELETE FROM settings WHERE key='wart_pin_hash'")
        g.db.commit()
    return g.db


def garden_nr(v):
    """Gartennummer normalisieren: Zahl mit optionalem Buchstaben ('12', '12a', '12 A' -> '12a'). Ungültig -> None."""
    m = re.fullmatch(r"0*([1-9]\d{0,3})\s*([a-zA-Z]?)", str(v or "").strip())
    return m.group(1) + m.group(2).lower() if m else None


def find_garden(d, value):
    """Garten zu einer Gartennummer suchen; liefert die Zeile aus gardens oder None."""
    nr = garden_nr(value)
    if not nr:
        return None
    row = d.execute("SELECT * FROM gardens WHERE nr=?", (nr,)).fetchone()
    if row:
        return row
    row = d.execute("SELECT * FROM gardens WHERE nr=? COLLATE NOCASE", (nr,)).fetchone()
    if row:
        return row
    for row in d.execute("SELECT * FROM gardens"):
        if garden_nr(row["nr"]) == nr:
            return row
    return None


def garden_unknown(raw=""):
    """Meldung bei unbekannter Gartennummer; zeigt die empfangene Eingabe zur Kontrolle an."""
    raw = str(raw or "").strip()[:40]
    return f"Gartennummer unbekannt (Eingabe: {raw!r})." if raw else "Gartennummer unbekannt."


def garden_unknown_redirect(path):
    """Nach unbekannter Gartennummer zur Erfassungsseite zurück; dort kann der Garten angelegt werden."""
    raw = request.form.get("garden", "")
    meter = request.form.get("meter_no", "").strip()[:30]
    flash(garden_unknown(raw))
    q = {"neu": raw or ""}
    if meter:
        q["meter"] = meter
    art = request.form.get("art", "").strip().upper()
    if art in LESE_ART:
        q["art"] = art
    return redirect(path + "?" + urlencode(q))


def ableseart(value):
    """Art der Ablesung normalisieren: J, Z oder ZI (Standard: J)."""
    art = str(value or "").strip().upper()
    return art if art in LESE_ART else "J"


GARDEN_ORDER = "CAST(nr AS INTEGER), lower(nr), nr"  # 1, 2, 2a, 2b, 3, ... 10; Buchstaben unabhängig von Groß/Klein
PHOTO_RE = r"(?:[0-9a-f]{32}|\d{4}_\d{2}_\d{2}-[1-9]\d{0,3}[a-zA-Z]?(?:_\d+)?)\.jpg"  # alt: zufällig, neu: Jahr_Monat_Tag-Garten


def _photo_name(day, nr, create):
    """Erster freier Name Jahr_Monat_Tag-Gartennr.jpg (weitere am selben Tag mit _2, _3, ...); create(pfad) legt die Datei an
    und wirft FileExistsError, wenn der Name schon vergeben ist. So wird nie ein vorhandenes Foto überschrieben."""
    base = f"{day:%Y_%m_%d}-{nr}"
    for i in range(1, 1000):
        name = base + (f"_{i}" if i > 1 else "") + ".jpg"
        try:
            create(os.path.join(PHOTOS, name))
            return name
        except FileExistsError:
            continue
    raise RuntimeError("zu viele Fotos an einem Tag")


def save_photo(img, nr):
    def create(path):
        with open(path, "xb") as f:
            img.save(f, "JPEG", quality=80)
    return _photo_name(date.today(), nr, create)


def rename_old_photos():
    """Alte Fotos mit Zufallsnamen in Jahr_Monat_Tag-Gartennr.jpg umbenennen (Datum = Tag des Hochladens) und die
    Verweise in der Datenbank anpassen. Läuft beim Start; Fotos ohne Gartenzuordnung bleiben unverändert."""
    with app.app_context():
        d, todo = db(), []
        for n in os.listdir(PHOTOS):
            if not re.fullmatch(r"[0-9a-f]{32}\.jpg", n):
                continue
            m = d.execute("SELECT garden_nr, uploaded_at FROM photo_meta WHERE photo=?", (n,)).fetchone()
            r = d.execute("SELECT garden_nr, created_at FROM readings WHERE photo=? ORDER BY id LIMIT 1", (n,)).fetchone()
            nr = garden_nr((m and m["garden_nr"]) or (r and r["garden_nr"]))
            if nr:
                when = ((m and m["uploaded_at"]) or (r and r["created_at"])
                        or datetime.fromtimestamp(os.path.getmtime(os.path.join(PHOTOS, n))).isoformat())
                todo.append((when, n, nr))
        for when, n, nr in sorted(todo):  # nach Hochladezeit, damit _2, _3 der Reihenfolge entsprechen
            src = os.path.join(PHOTOS, n)
            new = _photo_name(date.fromisoformat(when[:10]), nr, lambda path: os.link(src, path))
            for t in ("readings", "photo_meta", "ocr_results"):
                d.execute(f"UPDATE {t} SET photo=? WHERE photo=?", (new, n))
            d.commit()
            os.remove(src)  # erst nach dem Speichern der neuen Verweise
        if todo:
            print(f"{len(todo)} alte Fotos umbenannt.")


def photo_allowed(d, name, nr=None, kind=None):
    """Foto gehört zu Garten nr und zur Zählerart (wasser/strom). Vorstand alle Fotos,
    Wasserwarte nur Wasserfotos, der Stromwart nur Stromfotos. Pächter-Anmeldung ist derzeit deaktiviert."""
    row = d.execute("SELECT garden_nr, kind FROM photo_meta WHERE photo=?", (name,)).fetchone()
    if not row:  # alte Wasserfotos ohne Metadatensatz (vor Version 1.12)
        return nr is None and (not kind or kind == "wasser") and (is_admin() or is_staff())
    if kind and row["kind"] != kind:
        return False
    if nr is not None and garden_nr(row["garden_nr"]) != garden_nr(nr):
        return False
    if is_admin():
        return True
    if row["kind"] == "strom":
        return is_stromwart()
    if is_staff():
        return True
    return False


@app.teardown_appcontext
def close(_):
    d = g.pop("db", None)
    if d:
        d.close()


def throttled():
    ip, now = request.remote_addr, time.time()
    FAILS[ip] = [t for t in FAILS.get(ip, []) if now - t < 600]
    return len(FAILS[ip]) >= 5


def fail():
    FAILS.setdefault(request.remote_addr, []).append(time.time())


def reading_value(raw, decimals=READING_DECIMALS):
    """Ziffernfolge der OCR (z. B. '001234') -> Zahl mit den eingestellten Nachkommastellen (z. B. 12.34)."""
    try:
        return int(raw) / 10 ** decimals
    except (TypeError, ValueError):
        return None


def format_reading(raw, decimals=READING_DECIMALS):
    v = reading_value(raw, decimals)
    return "" if v is None else f"{v:.{decimals}f}".replace(".", ",")


def parse_reading(s):
    try:
        return float(str(s).strip().replace(",", "."))
    except ValueError:
        return None


def _variants(g):
    """Bildvarianten für die Texterkennung: Kontrast (CLAHE), Rauschen mindern, Schwellwert, invertiert."""
    cl = cv2.bilateralFilter(cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8, 8)).apply(g), 5, 40, 40)
    otsu = cv2.threshold(cl, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)[1]
    ada = cv2.adaptiveThreshold(cl, 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY, 31, 10)
    return {"otsu": otsu, "adaptiv": ada, "invers": 255 - otsu}


def _deskew(g):
    """Schiefstand (bis +-10 Grad) korrigieren: die Zeilenprojektion ist bei geraden Ziffern am schärfsten."""
    h, w = g.shape
    bw = cv2.threshold(g, 0, 255, cv2.THRESH_BINARY_INV + cv2.THRESH_OTSU)[1]
    best, ang = -1.0, 0
    for a in range(-10, 11, 2):
        r = cv2.warpAffine(bw, cv2.getRotationMatrix2D((w / 2, h / 2), a, 1.0), (w, h))
        v = float(r.sum(axis=1, dtype=np.float64).var())
        if v > best:
            best, ang = v, a
    return g if ang == 0 else cv2.warpAffine(g, cv2.getRotationMatrix2D((w / 2, h / 2), ang, 1.0), (w, h), borderMode=cv2.BORDER_REPLICATE)


def _read_digits(img):
    """Liest eine Ziffernzeile mit Tesseract. Liefert (Ziffern, mittlere Konfidenz 0-100)."""
    img = cv2.copyMakeBorder(img, 10, 10, 10, 10, cv2.BORDER_CONSTANT, value=int(np.median(img)))
    d = pytesseract.image_to_data(img, config="--psm 7 -c tessedit_char_whitelist=0123456789", output_type=pytesseract.Output.DICT)
    digits, confs = "", []
    for t, c in zip(d["text"], d["conf"]):
        if t.strip().isdigit() and float(c) >= 0:
            digits += t.strip(); confs.append(float(c))
    return digits, (sum(confs) / len(confs) if confs else 0.0)


def _candidates(g, max_n=3):
    """Sucht zahlenfeldähnliche Bereiche: breite, dichte Zeilen aus zusammengewachsenen Ziffern."""
    h, w = g.shape
    bw = cv2.adaptiveThreshold(cv2.GaussianBlur(g, (5, 5), 0), 255, cv2.ADAPTIVE_THRESH_GAUSSIAN_C, cv2.THRESH_BINARY_INV, 31, 12)
    k = cv2.getStructuringElement(cv2.MORPH_RECT, (max(15, w // 40), max(3, h // 150)))
    cnts, _ = cv2.findContours(cv2.morphologyEx(bw, cv2.MORPH_CLOSE, k), cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)  # auch Konturen innerhalb von Rändern/Gehäuse
    out = []
    for c in cnts:
        x, y, cw, ch = cv2.boundingRect(c)
        if not (0.02 * h <= ch <= 0.35 * h and 0.08 * w <= cw <= 0.9 * w and 2.0 <= cw / ch <= 12):
            continue
        fill = cv2.countNonZero(bw[y:y + ch, x:x + cw]) / (cw * ch)
        if not 0.12 <= fill <= 0.75:
            continue
        dist = abs(x + cw / 2 - w / 2) / w + abs(y + ch / 2 - h / 2) / h
        out.append((fill * 2 - abs(cw / ch - 5) * 0.2 - dist, (x, y, cw, ch)))
    return [r for _, r in sorted(out, key=lambda t: t[0], reverse=True)[:max_n]]


def _opencv_reading(g, meter, last, reading_digits=READING_DIGITS, decimals=READING_DECIMALS, max_jump=MAX_JUMP):
    """Foto -> Bereich mit Zählerstand -> Graustufen/Kontrast/Schwellwert -> Tesseract -> Plausibilität.
    Gelesen werden mehrere Kandidaten-Bereiche und Bildvarianten; die plausibelste Ziffernfolge gewinnt."""
    best = None
    for x, y, cw, ch in _candidates(g):
        pad = int(ch * 0.25)
        crop = g[max(0, y - pad):y + ch + pad, max(0, x - pad):x + cw + pad]
        f = 100 / crop.shape[0]
        crop = _deskew(cv2.resize(crop, None, fx=f, fy=f, interpolation=cv2.INTER_CUBIC))
        for name, var in _variants(crop).items():
            digits, conf = _read_digits(var)
            if len(digits) < 3 or digits == meter:
                continue
            score = conf
            if reading_digits:
                score += 25 if len(digits) == reading_digits else -20
            v = reading_value(digits, decimals)
            if last is not None and v is not None:
                score += 20 if 0 <= v - last <= max_jump else -30  # Plausibilität gegenüber der letzten Ablesung
            if best is None or score > best[0]:
                best = (score, digits, conf, "opencv-" + name)
    return best[1:] if best else None


def ocr(path, meter_no, last=None, decimals=READING_DECIMALS, reading_digits=READING_DIGITS, max_jump=MAX_JUMP):
    """Liefert (Zählernummer, Ziffern des Zählerstands, Rohtext, Methode, Konfidenz) als Vorschlag; der Nutzer bestätigt."""
    try:
        img = ImageOps.exif_transpose(Image.open(path)).convert("L")
        txt = pytesseract.image_to_string(img, config="--psm 11 -c tessedit_char_whitelist=0123456789")
    except Exception:
        return "", "", "", "", 0.0
    toks = re.findall(r"\d+", txt)
    meter = meter_no if meter_no and meter_no in "".join(toks) else next((t for t in sorted(toks, key=len, reverse=True) if len(t) >= 6), "")
    rest = [t for t in toks if len(t) >= 4 and t != meter]
    reading, method, conf = (rest[0] if rest else ""), "tesseract", 0.0
    if cv2 is not None:
        try:
            found = _opencv_reading(np.array(img), meter, last, reading_digits, decimals, max_jump)
            if found:
                reading, conf, method = found
        except Exception:
            pass  # bei Fehlern gilt die einfache Erkennung
    return meter, reading, txt, method, conf


def meter_check(d, nr, meter, detail, col="meter_no"):
    """Vergleicht die Zählernummer mit der hinterlegten (Spalte meter_no = Wasser, strom_meter_no = Strom).
    Vorstand (detail=True) erfährt bei Abweichung, zu welchem Garten die Nummer gehört. Pächter sehen nie Daten anderer Gärten."""
    meter = (meter or "").strip()
    if not meter:
        return {"level": "", "msg": ""}
    row = d.execute(f"SELECT {col} AS m FROM gardens WHERE nr=?", (nr,)).fetchone()
    reg = row["m"] if row else ""
    if reg and meter == reg:
        return {"level": "ok", "msg": f"Zählernummer stimmt mit Garten {nr} überein."}
    if not detail:
        return {"level": "warn", "msg": "Zählernummer weicht von Ihrem Garten ab. Bitte Foto und Nummer prüfen."} if reg else {"level": "", "msg": ""}
    others = [r["nr"] for r in d.execute(f"SELECT nr FROM gardens WHERE {col}=? AND nr<>? ORDER BY nr", (meter, nr))]
    where = f"Diese Zählernummer gehört zu Garten {', '.join(map(str, others))}." if others else "Diese Zählernummer ist keinem Garten zugeordnet."
    head = f"Abweichung: für Garten {nr} ist {reg} hinterlegt." if reg else f"Für Garten {nr} ist keine Zählernummer hinterlegt."
    return {"level": "warn", "msg": f"{head} {where}"}


def strom_meter_check(d, nr, meter, detail=True):
    return meter_check(d, nr, meter, detail, "strom_meter_no")


def set_meter(d, nr, meter, col, word):
    """Zählernummer (Wasser oder Strom) eines Gartens eintragen oder ersetzen; liefert (ok, Meldung).
    Eine Nummer, die bereits zu einem anderen Garten gehört, wird nicht übernommen."""
    meter = (meter or "").strip()[:30]
    if not meter:
        return False, f"Keine {word} angegeben; nichts gespeichert."
    row = d.execute(f"SELECT {col} FROM gardens WHERE nr=?", (nr,)).fetchone()
    if not row:
        return False, f"Garten {nr} ist nicht vorhanden."
    other = d.execute(f"SELECT nr FROM gardens WHERE {col}=? AND nr<>? ORDER BY {GARDEN_ORDER} LIMIT 1", (meter, nr)).fetchone()
    if other:
        return False, f"Diese {word} gehört bereits zu Garten {other['nr']}; nicht gespeichert."
    old = row[col] or ""
    if old == meter:
        return True, f"{word} {meter} ist für Garten {nr} bereits hinterlegt."
    d.execute(f"UPDATE gardens SET {col}=? WHERE nr=?", (meter, nr)); d.commit()
    return True, (f"{word} für Garten {nr} geändert: {old} → {meter}." if old else f"{word} {meter} für Garten {nr} gespeichert.")


def set_strom_meter(d, nr, meter):
    return set_meter(d, nr, meter, "strom_meter_no", "Stromzählernummer")


def set_water_meter(d, nr, meter):
    return set_meter(d, nr, meter, "meter_no", "Wasserzählernummer")


def _clean(v, n=60):
    return re.sub(r"[\x00-\x1f\x7f]", "", str(v or "")).strip()[:n]


def _deg(v, ref):
    try:
        d, m, s = (float(x) for x in v)
        r = d + m / 60 + s / 3600
        return round(-r if ref in ("S", "W") else r, 6)
    except Exception:
        return None


def extract_meta(img, size, name, mime):
    """Liest Metadaten des Originalfotos (EXIF, Größe, Dateiname). Das gespeicherte Foto wird verkleinert und hat keine EXIF-Daten mehr."""
    m = {"orig_name": re.sub(r"[^\w .\-()]", "_", os.path.basename(name or ""))[:80], "mime": _clean(mime, 40), "orig_bytes": size,
         "width": img.size[0], "height": img.size[1], "taken_at": None, "make": "", "model": "", "gps_lat": None, "gps_lon": None}
    try:
        e = img.getexif()
        raw = e.get_ifd(0x8769).get(0x9003) or e.get(0x0132)
        if raw:
            m["taken_at"] = datetime.strptime(str(raw).strip()[:19], "%Y:%m:%d %H:%M:%S").isoformat(sep=" ")
        m["make"], m["model"] = _clean(e.get(0x010F), 40), _clean(e.get(0x0110), 40)
        if STORE_GPS:
            g = e.get_ifd(0x8825)
            if g.get(2) and g.get(4):
                m["gps_lat"], m["gps_lon"] = _deg(g[2], g.get(1)), _deg(g[4], g.get(3))
    except Exception:
        pass
    return m


def _n(x):
    return f"{x:.2f}".rstrip("0").rstrip(".").replace(".", ",")


def reading_check(d, nr, value, detail, metertype="Wasser", unit="m³", max_jump=MAX_JUMP):
    """Plausibilität des Zählerstands gegenüber der letzten Ablesung. Pächter erfahren keine Werte."""
    if value is None:
        return {"rlevel": "", "rmsg": ""}
    last = d.execute("SELECT reading, read_date FROM readings WHERE garden_nr=? AND metertype=? AND reading IS NOT NULL ORDER BY read_date DESC, id DESC LIMIT 1", (nr, metertype)).fetchone()
    if not last:
        return {"rlevel": "", "rmsg": ""}
    delta = value - last["reading"]
    if delta < 0:
        return {"rlevel": "warn", "rmsg": f"Zählerstand ist kleiner als die letzte Ablesung ({_n(last['reading'])} {unit} am {last['read_date']})." if detail
                else "Zählerstand wirkt zu niedrig. Bitte Foto und Zahl prüfen."}
    if delta > max_jump:
        return {"rlevel": "warn", "rmsg": f"Verbrauch seit {last['read_date']}: {_n(delta)} {unit} (Grenze {_n(max_jump)} {unit})." if detail
                else "Zählerstand wirkt sehr hoch. Bitte Foto und Zahl prüfen."}
    return {"rlevel": "ok", "rmsg": f"Zählerstand ist plausibel (Verbrauch seit {last['read_date']}: {_n(delta)} {unit})." if detail else "Zählerstand wirkt plausibel."}


def strom_reading_check(d, nr, value, detail=True):
    return reading_check(d, nr, value, detail, "Strom", "kWh", STROM_MAX_JUMP)


def record_issues(d, rid, nr, meter, reading, read_date, photo, metertype="Wasser"):
    """Hält Unstimmigkeiten einer Ablesung (Wasser oder Strom) für den Vorstand fest (Tabelle issues)."""
    strom = metertype == "Strom"
    unit = "kWh" if strom else "m³"
    max_jump = STROM_MAX_JUMP if strom else MAX_JUMP
    decimals = STROM_READING_DECIMALS if strom else READING_DECIMALS
    found = []
    chk = strom_meter_check(d, nr, meter, True) if strom else meter_check(d, nr, meter, True)
    if chk["level"] == "warn":
        found.append(("Zählernummer", "warn", chk["msg"]))
    elif not meter:
        found.append(("Zählernummer fehlt", "info", "Bei der Ablesung wurde keine Zählernummer angegeben."))
    prev = d.execute("SELECT reading, read_date FROM readings WHERE garden_nr=? AND metertype=? AND id<>? AND reading IS NOT NULL ORDER BY read_date DESC, id DESC LIMIT 1", (nr, metertype, rid)).fetchone()
    if prev:
        delta = reading - prev["reading"]
        if delta < 0:
            found.append(("Zählerstand zu niedrig", "warn", f"Stand {_n(reading)} {unit} ist kleiner als die letzte Ablesung ({_n(prev['reading'])} {unit} am {prev['read_date']})."))
        elif delta > max_jump:
            found.append(("Hoher Verbrauch", "warn", f"+{_n(delta)} {unit} seit {prev['read_date']} (Grenze {_n(max_jump)} {unit})."))
    if d.execute("SELECT 1 FROM readings WHERE garden_nr=? AND metertype=? AND read_date=? AND id<>?", (nr, metertype, read_date, rid)).fetchone():
        found.append(("Doppelte Ablesung", "warn", f"Für Garten {nr} gibt es bereits eine Ablesung am {read_date}."))
    m = d.execute("SELECT taken_at FROM photo_meta WHERE photo=?", (photo,)).fetchone()
    if m and m["taken_at"]:
        try:
            diff = abs((datetime.strptime(read_date, "%Y-%m-%d").date() - datetime.strptime(m["taken_at"][:10], "%Y-%m-%d").date()).days)
        except ValueError:
            diff = 0
        if diff > 3:
            found.append(("Foto-Datum", "warn", f"Foto wurde am {m['taken_at'][:10]} aufgenommen, Ablesedatum ist {read_date} ({diff} Tage Abstand)."))
    o = d.execute("SELECT ocr_reading FROM ocr_results WHERE photo=?", (photo,)).fetchone()
    if o and ocr_state(o["ocr_reading"], reading, True, decimals) == "ja":
        found.append(("OCR korrigiert", "info", f"Die OCR erkannte {format_reading(o['ocr_reading'], decimals)} {unit}, gespeichert wurde {_n(reading)} {unit}."))
    now = datetime.now().isoformat(timespec="seconds")
    for kind, sev, msg in found:
        d.execute("INSERT INTO issues(reading_id,garden_nr,metertype,kind,severity,message,created_at) VALUES(?,?,?,?,?,?,?)", (rid, nr, metertype, kind, sev, msg, now))
    d.commit()


def ocr_state(ocr, final, numeric=False, decimals=READING_DECIMALS):
    """'' = kein OCR-Datensatz (ältere Ablesung), 'nicht erkannt' = OCR fand nichts,
    'nein' = Vorschlag unverändert übernommen, 'ja' = vom Nutzer korrigiert."""
    if ocr is None:
        return ""
    if not str(ocr).strip():
        return "nicht erkannt"
    try:
        same = abs(reading_value(ocr, decimals) - float(final)) < 1e-6 if numeric else str(ocr) == str(final or "")
    except (TypeError, ValueError):
        same = False
    return "nein" if same else "ja"


def csv_safe(v):
    v = "" if v is None else str(v)
    return "'" + v if v and v[0] in "=+-@\t\r" else v


CSS = """*{box-sizing:border-box}.top{position:relative;background:#1f5130;color:#fff;padding:14px 56px;font-size:1.25rem;font-weight:600;text-align:center}body{font:16px/1.5 system-ui,sans-serif;background:#f2f5f2;color:#1b2a1f;margin:0}
main{max-width:520px;margin:0 auto;padding:16px}main.wide{max-width:1100px}h1{font-size:1.4rem;margin:.4em 0}h2{font-size:1.15rem}
input,select,textarea,button{font:inherit;min-height:48px;padding:10px 12px;margin:4px 0 12px;width:100%;border:1px solid #9bb09f;border-radius:8px;background:#fff;color:inherit}
label{display:block;margin-top:8px}label>input,label>select,label>textarea{display:block;margin-top:4px}
label.chk{display:flex;align-items:center;gap:10px;margin:0 0 12px;cursor:pointer}label.chk input{width:22px;height:22px;min-height:0;margin:0;padding:0;flex:none;display:inline-block;accent-color:#1f5130}
button,.btn{background:#1f5130;color:#fff;border:0;cursor:pointer;text-decoration:none;display:inline-flex;align-items:center;justify-content:center;padding:10px 16px;border-radius:8px;width:100%}
button.sec,.btn.sec{background:#5c6b5f}.cam{min-height:72px;font-size:1.15rem;font-weight:600;margin-bottom:12px}button:disabled{opacity:.6}.tip{font-size:.9rem;color:#5c6b5f}.bar{display:grid;gap:8px;margin-bottom:16px}.bar a:not(.btn){padding:8px 0}
.btnrows{display:grid;gap:8px;margin-bottom:16px}.btnrow{display:grid;gap:8px}
table{border-collapse:collapse;width:100%;font-size:.9rem}td,th{border-bottom:1px solid #cdd8cf;padding:8px 6px;text-align:left;vertical-align:top}
td button{width:auto;min-height:36px;margin:0;padding:4px 10px}.wrap{overflow-x:auto}
.msg{padding:12px;border-radius:8px;background:#fff3c4;margin-bottom:8px}.ok{background:#d6f0dc}
img{max-width:100%;max-height:60vh;object-fit:contain;border-radius:8px;background:#e4eae5}
:focus-visible{outline:3px solid #e0a100;outline-offset:2px}
@media(min-width:760px){main{max-width:560px;padding:32px 24px}main.wide{padding:32px 24px}
button,.btn{width:auto}.bar{display:flex;flex-wrap:wrap;align-items:center;gap:12px}input,select,textarea{max-width:420px}
.btnrow{display:flex;gap:8px}.btnrow .btn{flex:1 1 0;width:auto;min-width:0;font-size:.88rem;padding:10px 10px;line-height:1.25;text-align:center}
.cols{display:grid;grid-template-columns:1fr 1fr;gap:32px}.pair{display:grid;grid-template-columns:1fr 1fr;gap:32px;align-items:start}}
.contact{margin-top:32px;padding-top:12px;border-top:1px solid #cdd8cf;text-align:center}.dev,.ver{font-size:.8rem;color:#5c6b5f;margin:12px 0 0;text-align:center}.dev{margin-top:32px}.contact+.dev{margin-top:12px}.dev+.ver{margin-top:2px}
.top .burger{position:absolute;left:4px;top:0;width:52px;min-height:100%;margin:0;padding:0;background:transparent;border:0;border-radius:0;color:#fff;font-size:1.7rem}
#menu{background:#fff;border-bottom:1px solid #cdd8cf;box-shadow:0 6px 10px rgba(0,0,0,.12)}
#menu a{display:block;padding:14px 20px;min-height:48px;color:#1b2a1f;text-decoration:none;border-top:1px solid #eef2ee}#menu a:hover{background:#eef4ef}#menu a.out{margin:12px 20px;color:#fff;background:#5c6b5f;border:0;border-radius:8px;justify-content:center;display:flex;align-items:center;width:auto}
@media(min-width:760px){ #menu .mrow{display:flex;gap:8px;padding:8px 20px;border-top:1px solid #eef2ee}#menu .mrow a{flex:1 1 0;display:flex;align-items:center;justify-content:center;text-align:center;border:1px solid #cdd8cf;border-radius:8px;padding:8px 10px;font-size:.86rem;line-height:1.25;background:#eef4ef}#menu .mrow a:hover{background:#dce8de}}
.badge{background:#b3261e;color:#fff;border-radius:12px;padding:2px 10px;font-size:.8rem;vertical-align:middle}.info{background:#e8f1ea;border-radius:8px;padding:10px 12px;margin-bottom:12px;font-size:.95rem}
@media print{.noprint,.burger,#menu{display:none}body{background:#fff}}"""
BASE = """<!doctype html><html lang=de><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><meta name=theme-color content="#1f5130"><link rel=icon type=image/png href=/icon.png><link rel=apple-touch-icon href=/icon.png>
<title>{% if app_title == 'Zählerablesung' %}{{app_title}}{% else %}{{app_title}} · Zählerablesung{% endif %}</title><style>""" + CSS + """</style><header class=top><button type=button class=burger aria-label="Menü" aria-expanded=false aria-controls=menu>&#9776;</button>{{app_title}}</header>
{% if session.admin %}<nav id=menu hidden><a href=/admin>Übersicht</a><a href=/verwaltung>Ablesestand</a>
<div class=mrow><a href="/upload?art=J">Wasser: Jahresablesung rechnungsrelevant erfassen</a><a href="/upload?art=Z">Wasser: Zwischenablesung rechnungsrelevant</a><a href="/upload?art=ZI">Wasser: Zwischenablesung informativ</a></div>
<div class=mrow><a href="/strom/upload?art=J">Strom: Jahresablesung rechnungsrelevant erfassen</a><a href="/strom/upload?art=Z">Strom: Zwischenablesung rechnungsrelevant</a><a href="/strom/upload?art=ZI">Strom: Zwischenablesung informativ</a></div>
<div class=mrow><a href=/admin/export.csv>Wasser-CSV-Export</a><a href=/admin/export_strom.csv>Strom-CSV-Export</a></div>
<a href=/admin#stromwart>Stromwart-PIN</a><a href=/admin#issues>Unstimmigkeiten</a><a href=/admin#backup>Backup</a><a class="btn sec out" href=/logout>Abmelden</a></nav>
{% elif session.wart %}<nav id=menu hidden>{% if session.wart_nr == 1 %}<a href=/verwaltung>Verwaltung</a>{% endif %}<a href=/wart>Letzte Wasserzählerstände</a><a href="/upload?art=J">Jahresablesung rechnungsrelevant erfassen</a><a href="/upload?art=Z">Zwischenablesung rechnungsrelevant</a><a href="/upload?art=ZI">Zwischenablesung informativ</a><a class="btn sec out" href=/logout>Abmelden</a></nav>
{% elif session.stromwart %}<nav id=menu hidden><a href=/stromwart>Letzte Stromzählerstände</a><a href="/strom/upload?art=J">Jahresablesung rechnungsrelevant erfassen</a><a href="/strom/upload?art=Z">Zwischenablesung rechnungsrelevant</a><a href="/strom/upload?art=ZI">Zwischenablesung informativ</a><a class="btn sec out" href=/logout>Abmelden</a></nav>
{% else %}<nav id=menu hidden><a href=/>Startseite</a><a href=/wart/login>Wasserwart</a><a href=/stromwart/login>Stromwart</a><a href=/admin/login>Vorstand</a></nav>{% endif %}<main{% if wide %} class=wide{% endif %}>
{% for c,m in get_flashed_messages(with_categories=true) %}<div class="msg {{c}}">{{m}}</div>{% endfor %}%%BODY%%{% if contact %}<p class=contact>{{contact}}</p>{% endif %}<p class=dev>Entwicklung: Eddie Euwen</p><p class=ver>Version {{version}} {{stage}}</p></main><script>const b=document.querySelector(".burger");if(b){const n=document.getElementById("menu");b.onclick=()=>{n.hidden=!n.hidden;b.setAttribute("aria-expanded",!n.hidden)}}</script></html>"""


def page(body, **ctx):
    return render_template_string(BASE.replace("%%BODY%%", body), **ctx)


def is_admin():
    return session.get("admin") is True


def is_staff():
    """Vorstand oder Wasserwart: darf für alle Gärten Wasser erfassen und die letzten Wasserzählerstände sehen."""
    return session.get("admin") is True or session.get("wart") is True


def is_stromwart():
    return session.get("stromwart") is True


def is_strom_staff():
    """Vorstand oder Stromwart: darf für alle Gärten Strom erfassen und die letzten Stromzählerstände sehen."""
    return session.get("admin") is True or is_stromwart()


WART_SLOTS = (1, 2, 3, 4)  # Wasserwart 1 ist der Haupt-Wasserwart


def wart_name(n):
    return "Haupt-Wasserwart (1)" if n == 1 else f"Wasserwart {n}"


def wart_hashes(d):
    """PIN-Hashes der Wasserwarte: {Nummer: Hash}, nur gesetzte PINs."""
    return {int(r["key"].rsplit("_", 1)[1]): r["value"] for r in d.execute("SELECT key, value FROM settings WHERE key LIKE 'wart_pin_hash_%'")}


def is_haupt():
    return session.get("wart") is True and session.get("wart_nr") == 1


def can_manage():
    """Vorstand oder Haupt-Wasserwart: Ablesestand, Unstimmigkeiten, Wasserwart-PINs."""
    return is_admin() or is_haupt()


def stromwart_hash(d):
    row = d.execute("SELECT value FROM settings WHERE key='stromwart_pin_hash'").fetchone()
    return row["value"] if row else None


def _pin_tag(h):
    return hashlib.sha256(h.encode()).hexdigest()[:16]


@app.before_request
def check_wart():
    """Eine Wasserwart- oder Stromwart-Anmeldung endet, sobald die PIN geändert oder gesperrt wurde."""
    if "garden" in session:  # Pächter-Anmeldung ist derzeit deaktiviert; alte Sitzungen werden verworfen
        session.pop("garden", None)
    if session.get("wart"):
        h = wart_hashes(db()).get(session.get("wart_nr"))
        if not h or session.get("wart_tag") != _pin_tag(h):
            session.clear()
    elif session.get("stromwart"):
        h = stromwart_hash(db())
        if not h or session.get("stromwart_tag") != _pin_tag(h):
            session.clear()


# Pächter-Anmeldung vorübergehend deaktiviert. Hier können später Infos für Pächter stehen.
HOME_HTML = ""


@app.route("/")
def home():
    return page(HOME_HTML)


@app.route("/icon.png")
@app.route("/favicon.ico")
def icon():
    """App-Icon (grün wie Kopfzeile/Buttons, #1f5130) für Browser-Tab und Homescreen."""
    return send_from_directory(os.path.dirname(os.path.abspath(__file__)), "icon.png", mimetype="image/png", max_age=86400)


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if request.method == "POST":
        if throttled():
            flash("Zu viele Versuche. Bitte 10 Minuten warten.")
        elif ADMIN_HASH and check_password_hash(ADMIN_HASH, request.form.get("pw", "")):
            session.clear(); session["admin"] = True
            return redirect("/admin")
        else:
            fail(); flash("Passwort falsch.")
    return page("<h1>Vorstand</h1><form method=post><label>Passwort<input name=pw type=password required></label><button>Anmelden</button></form>")


@app.route("/wart/login", methods=["GET", "POST"])
def wart_login():
    hashes = wart_hashes(db())
    if request.method == "POST":
        if throttled():
            flash("Zu viele Versuche. Bitte 10 Minuten warten.")
        elif nr := next((n for n, h in sorted(hashes.items()) if check_password_hash(h, request.form.get("pin", ""))), None):
            session.clear(); session.update(wart=True, wart_nr=nr, wart_tag=_pin_tag(hashes[nr]))
            return redirect("/verwaltung" if nr == 1 else "/wart")
        else:
            fail(); flash("PIN falsch." if hashes else "Der Zugang ist noch nicht eingerichtet. Der Vorstand muss zuerst eine Wasserwart-PIN setzen.")
    return page("<h1>Wasserwart</h1><form method=post><label>PIN<input name=pin type=password inputmode=numeric required></label><button>Anmelden</button></form>")


@app.route("/wart")
def wart():
    if not is_staff():
        return redirect("/wart/login")
    rows = db().execute("""SELECT g.nr, g.meter_no, r.reading, r.read_date, r.photo, r.art FROM gardens g
        LEFT JOIN readings r ON r.id=(SELECT id FROM readings WHERE garden_nr=g.nr AND metertype='Wasser' ORDER BY read_date DESC, id DESC LIMIT 1)
        ORDER BY CAST(g.nr AS INTEGER), lower(g.nr), g.nr""").fetchall()
    return page("""<h1>Letzte Wasserzählerstände</h1><p class="noprint bar"><a class=btn href="/upload?art=J">Jahresablesung rechnungsrelevant erfassen</a><a class="btn sec" href="/upload?art=Z">Zwischenablesung rechnungsrelevant</a><a class="btn sec" href="/upload?art=ZI">Zwischenablesung informativ</a><a class="btn sec" href=/logout>Abmelden</a></p>
<h2>Wasserzählernummer im Garten hinterlegen</h2><form method=post action=/meter>
<label>Garten<input name=garden placeholder="z. B. 82 oder 82a" pattern="\s*0*[1-9][0-9]{0,3}\s*[a-zA-Z]?\s*" autocomplete=off required></label>
<label>Wasserzählernummer<input name=meter_no autocomplete=off required></label>
<p class=tip>Eine Nummer, die bereits zu einem anderen Garten gehört, wird nicht übernommen.</p><button>Zählernummer speichern</button></form>
<label>Suchen<input id=q placeholder="Gartennummer, Zählernummer oder Art" autocomplete=off></label>
<div class=wrap><table id=tb><tr><th>Garten<th>Zählernummer<th>Letzter Stand (m³)<th>Datum<th>Art<th>Foto</tr>
{% for x in rows %}<tr><td>{{x.nr}}<td>{{x.meter_no}}<td>{% if x.read_date %}{{x.reading}}{% else %}–{% endif %}<td>{{x.read_date or ''}}<td title="{{art_name(x.art) if x.art else ''}}">{{x.art or '–'}}<td>{% if x.photo %}<a href="/photo/{{x.photo}}">Foto</a>{% endif %}</tr>{% endfor %}</table></div>
<script>document.getElementById('q').oninput=e=>{const v=e.target.value.trim().toLowerCase();document.querySelectorAll('#tb tr').forEach((r,i)=>{if(i)r.hidden=!!v&&!r.textContent.toLowerCase().includes(v)})}</script>""", rows=rows, wide=True)


def save_water_reading(d, nr, meter, reading, read_date, note, photo, art=""):
    """Speichert eine Wasserablesung (metertype Wasser, art J/Z/ZI) und liefert Hinweise (Zählernummer, Plausibilität)."""
    art = ableseart(art)
    last = d.execute("SELECT reading FROM readings WHERE garden_nr=? AND metertype='Wasser' ORDER BY read_date DESC, id DESC LIMIT 1", (nr,)).fetchone()
    cur = d.execute("INSERT INTO readings(garden_nr,metertype,meter_no,reading,read_date,note,photo,created_at,art) VALUES(?,?,?,?,?,?,?,?,?)",
              (nr, "Wasser", meter, reading, read_date, note[:500], photo, datetime.now().isoformat(timespec="seconds"), art))
    d.commit()
    record_issues(d, cur.lastrowid, nr, meter, reading, read_date, photo, "Wasser")
    out = []
    chk = meter_check(d, nr, meter, True)
    if chk["level"] == "warn":
        out.append("Hinweis: " + chk["msg"])
    if last and last["reading"] is not None and reading < last["reading"]:
        out.append("Hinweis: Zählerstand ist kleiner als bei der letzten Ablesung. Der Vorstand prüft das.")
    return out


def save_strom_reading(d, nr, meter, reading, read_date, note, photo, art=""):
    """Speichert eine Stromablesung (metertype Strom, art J/Z/ZI) und liefert Hinweise (Zählernummer, Plausibilität)."""
    art = ableseart(art)
    last = d.execute("SELECT reading, read_date FROM readings WHERE garden_nr=? AND metertype='Strom' AND reading IS NOT NULL ORDER BY read_date DESC, id DESC LIMIT 1", (nr,)).fetchone()
    cur = d.execute("INSERT INTO readings(garden_nr,metertype,meter_no,reading,read_date,note,photo,created_at,art) VALUES(?,?,?,?,?,?,?,?,?)",
              (nr, "Strom", meter, reading, read_date, note[:500], photo, datetime.now().isoformat(timespec="seconds"), art))
    d.commit()
    record_issues(d, cur.lastrowid, nr, meter, reading, read_date, photo, "Strom")
    out = []
    chk = strom_meter_check(d, nr, meter, True)
    if chk["level"] == "warn":
        out.append("Hinweis: " + chk["msg"])
    if last and last["reading"] is not None:
        delta = reading - last["reading"]
        if delta < 0:
            out.append("Hinweis: Stromzählerstand ist kleiner als bei der letzten Ablesung. Bitte prüfen.")
        elif delta > STROM_MAX_JUMP:
            out.append(f"Hinweis: Sehr hoher Verbrauch ({_n(delta)} kWh seit {last['read_date']}). Bitte prüfen.")
    return out


@app.route("/stromwart/login", methods=["GET", "POST"])
def stromwart_login():
    h = stromwart_hash(db())
    if request.method == "POST":
        if throttled():
            flash("Zu viele Versuche. Bitte 10 Minuten warten.")
        elif h and check_password_hash(h, request.form.get("pin", "")):
            session.clear(); session.update(stromwart=True, stromwart_tag=_pin_tag(h))
            return redirect("/stromwart")
        else:
            fail(); flash("PIN falsch." if h else "Der Zugang ist noch nicht eingerichtet. Der Vorstand muss zuerst eine Stromwart-PIN setzen.")
    return page("<h1>Stromwart</h1><form method=post><label>PIN<input name=pin type=password inputmode=numeric required></label><button>Anmelden</button></form>")


@app.route("/stromwart")
def stromwart():
    if not is_strom_staff():
        return redirect("/stromwart/login")
    rows = db().execute("""SELECT g.nr, g.strom_meter_no, r.reading, r.read_date, r.photo, r.art FROM gardens g
        LEFT JOIN readings r ON r.id=(SELECT id FROM readings WHERE garden_nr=g.nr AND metertype='Strom' ORDER BY read_date DESC, id DESC LIMIT 1)
        ORDER BY CAST(g.nr AS INTEGER), lower(g.nr), g.nr""").fetchall()
    return page("""<h1>Letzte Stromzählerstände</h1><p class="noprint bar"><a class=btn href="/strom/upload?art=J">Jahresablesung rechnungsrelevant erfassen</a><a class="btn sec" href="/strom/upload?art=Z">Zwischenablesung rechnungsrelevant</a><a class="btn sec" href="/strom/upload?art=ZI">Zwischenablesung informativ</a><a class="btn sec" href=/logout>Abmelden</a></p>
<h2>Stromzählernummer im Garten hinterlegen</h2><form method=post action=/strom/meter>
<label>Garten<input name=garden placeholder="z. B. 82 oder 82a" pattern="\s*0*[1-9][0-9]{0,3}\s*[a-zA-Z]?\s*" autocomplete=off required></label>
<label>Stromzählernummer<input name=meter_no autocomplete=off required></label>
<p class=tip>Eine Nummer, die bereits zu einem anderen Garten gehört, wird nicht übernommen.</p><button>Zählernummer speichern</button></form>
<label>Suchen<input id=q placeholder="Gartennummer, Strom-Zählernummer oder Art" autocomplete=off></label>
<div class=wrap><table id=tb><tr><th>Garten<th>Strom-Zählernummer<th>Letzter Stand (kWh)<th>Datum<th>Art<th>Foto</tr>
{% for x in rows %}<tr><td>{{x.nr}}<td>{{x.strom_meter_no}}<td>{% if x.read_date %}{{x.reading}}{% else %}–{% endif %}<td>{{x.read_date or ''}}<td title="{{art_name(x.art) if x.art else ''}}">{{x.art or '–'}}<td>{% if x.photo %}<a href="/photo/{{x.photo}}">Foto</a>{% endif %}</tr>{% endfor %}</table></div>
<script>document.getElementById('q').oninput=e=>{const v=e.target.value.trim();document.querySelectorAll('#tb tr').forEach((r,i)=>{if(i)r.hidden=!!v&&!r.textContent.includes(v)})}</script>""", rows=rows, wide=True)


@app.route("/strom/lookup")
def strom_lookup():
    if not is_strom_staff():
        abort(403)
    nr = garden_nr(request.args.get("garden"))
    d = db()
    return jsonify({**strom_meter_check(d, nr, request.args.get("meter", "")[:30], True),
                    **strom_reading_check(d, nr, parse_reading(request.args.get("reading", "")), True)})


@app.route("/strom/meter", methods=["POST"])
def strom_meter():
    if not is_strom_staff():
        return redirect("/stromwart/login")
    d = db()
    raw_garden = request.form.get("garden")
    g_row = find_garden(d, raw_garden)
    if not g_row:
        flash(garden_unknown(raw_garden)); return redirect("/stromwart")
    ok, msg = set_strom_meter(d, g_row["nr"], request.form.get("meter_no", "").strip()[:30])
    flash(msg, "ok" if ok else "")
    return redirect("/stromwart")


@app.route("/strom/upload", methods=["GET", "POST"])
def strom_upload():
    if not is_strom_staff():
        return redirect("/stromwart/login")
    d = db()
    art = ableseart(request.form.get("art") or request.args.get("art"))
    art_label = LESE_ART[art]
    back = "/strom/upload?art=" + art
    gardens = d.execute(f"SELECT nr, strom_meter_no FROM gardens ORDER BY {GARDEN_ORDER}").fetchall()
    new_nr = garden_nr(request.args.get("neu"))
    if new_nr and find_garden(d, new_nr):
        new_nr = None
    new_meter = request.args.get("meter", "").strip()[:30]
    raw_garden = request.form.get("garden")
    g_row = find_garden(d, raw_garden) if request.method == "POST" else None
    nr = g_row["nr"] if g_row else garden_nr(raw_garden)
    if request.method == "POST" and request.form.get("step") == "manual":
        if not g_row:
            return garden_unknown_redirect("/strom/upload")
        try:
            reading = float(request.form.get("reading", "").replace(",", "."))
            datetime.strptime(request.form.get("read_date", ""), "%Y-%m-%d")
        except ValueError:
            flash("Stromzählerstand oder Datum ungültig."); return redirect(back)
        meter = request.form.get("meter_no", "").strip()[:30]
        if request.form.get("save_meter"):
            ok, msg = set_strom_meter(d, nr, meter)
            flash(msg, "ok" if ok else "")
        for msg in save_strom_reading(d, nr, meter, reading,
                                      request.form["read_date"], request.form.get("note", ""), None, art):
            flash(msg)
        flash(f"{art_label} für Garten {nr} gespeichert.", "ok")
        return redirect(back)
    if request.method == "POST" and request.form.get("step") == "save":
        photo = request.form.get("photo", "")
        if not g_row or not re.fullmatch(PHOTO_RE, photo) or not os.path.exists(os.path.join(PHOTOS, photo)) or not photo_allowed(d, photo, nr, "strom"):
            abort(400)
        try:
            reading = float(request.form.get("reading", "").replace(",", "."))
            datetime.strptime(request.form.get("read_date", ""), "%Y-%m-%d")
        except ValueError:
            flash("Stromzählerstand oder Datum ungültig."); return redirect(back)
        meter = request.form.get("meter_no", "").strip()[:30]
        if request.form.get("save_meter"):
            ok, msg = set_strom_meter(d, nr, meter)
            flash(msg, "ok" if ok else "")
        for msg in save_strom_reading(d, nr, meter, reading,
                                      request.form["read_date"], request.form.get("note", ""), photo, art):
            flash(msg)
        flash(f"{art_label} für Garten {nr} gespeichert.", "ok")
        return redirect(back)
    if request.method == "POST" and request.files.get("photo"):
        if not g_row:
            return garden_unknown_redirect("/strom/upload")
        row = g_row
        up = request.files["photo"]
        try:
            up.stream.seek(0, 2); size = up.stream.tell(); up.stream.seek(0)
            raw_img = Image.open(up.stream)
            meta = extract_meta(raw_img, size, up.filename, up.mimetype)
            img = ImageOps.exif_transpose(raw_img).convert("RGB")
        except Exception:
            flash("Das ist kein gültiges Bild."); return redirect(back)
        img.thumbnail((1600, 1600))
        name = save_photo(img, nr)
        d.execute("INSERT INTO photo_meta(photo,garden_nr,orig_name,mime,orig_bytes,width,height,taken_at,make,model,gps_lat,gps_lon,uploaded_at,uploaded_by,kind) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (name, nr, meta["orig_name"], meta["mime"], meta["orig_bytes"], meta["width"], meta["height"], meta["taken_at"], meta["make"], meta["model"],
                   meta["gps_lat"], meta["gps_lon"], datetime.now().isoformat(timespec="seconds"),
                   "vorstand" if is_admin() else "stromwart", "strom"))
        d.commit()
        last = d.execute("SELECT reading, read_date FROM readings WHERE garden_nr=? AND metertype='Strom' ORDER BY read_date DESC, id DESC LIMIT 1", (nr,)).fetchone()
        meter, raw_reading, ocr_text, method, conf = ocr(os.path.join(PHOTOS, name), row["strom_meter_no"], last["reading"] if last else None,
                                                          STROM_READING_DECIMALS, STROM_READING_DIGITS, STROM_MAX_JUMP)
        engine = "tesseract"
        try:
            engine += " " + str(pytesseract.get_tesseract_version())
            engine += " + opencv " + cv2.__version__ if cv2 is not None else ""
        except Exception:
            pass
        d.execute("INSERT OR REPLACE INTO ocr_results(photo,ocr_meter_no,ocr_reading,ocr_text,engine,method,confidence,created_at) VALUES(?,?,?,?,?,?,?,?)",
                  (name, meter, raw_reading, " ".join(ocr_text.split())[:2000], engine, method, round(conf, 1), datetime.now().isoformat(timespec="seconds")))
        d.commit()
        meter = request.form.get("meter_no", "").strip()[:30] or meter
        reading = format_reading(raw_reading, STROM_READING_DECIMALS)
        chk = strom_meter_check(d, nr, meter, True)
        rchk = strom_reading_check(d, nr, parse_reading(reading), True)
        return page("""<h1>Garten {{nr}}: {{art_label}} prüfen</h1><p>Automatisch erkannt. Bitte mit dem Foto vergleichen und korrigieren.</p>
<div class=pair><img src="/photo/{{name}}" alt="Stromzähler"><form method=post><input type=hidden name=step value=save><input type=hidden name=photo value="{{name}}">
<input type=hidden name=garden value="{{nr}}"><input type=hidden name=art value="{{art}}">
<div class=info><strong>Zur Kontrolle (Garten {{nr}})</strong><br>Hinterlegte Strom-Zählernummer: <b>{{reg or 'nicht hinterlegt'}}</b><br>
{% if last %}Letzte Stromablesung: <b>{{last.reading}} kWh</b> am {{last.read_date}}{% else %}Noch keine Stromablesung vorhanden{% endif %}</div>
<label>Strom-Zählernummer<input id=meter name=meter_no value="{{meter}}" autocomplete=off></label>
<div id=chk class="msg {{ 'ok' if chk.level=='ok' }}"{% if not chk.msg %} hidden{% endif %}>{{chk.msg}}</div>
<label class=chk><input type=checkbox name=save_meter value=1> Stromzählernummer für Garten {{nr}} hinterlegen</label>
<label>Stromzählerstand (kWh)<input id=reading name=reading value="{{reading}}" inputmode=decimal required autocomplete=off></label>
<div id=chk2 class="msg {{ 'ok' if rchk.rlevel=='ok' }}"{% if not rchk.rmsg %} hidden{% endif %}>{{rchk.rmsg}}</div>
<label>Ablesedatum<input name=read_date type=date value="{{today}}" required></label><label>Notiz<textarea name=note rows=2></textarea></label>
<button>Speichern</button></form></div>
<script>const m=document.getElementById('meter'),c=document.getElementById('chk'),rd=document.getElementById('reading'),c2=document.getElementById('chk2');let t;
function show(el,msg,lv){el.textContent=msg;el.hidden=!msg;el.className='msg '+(lv=='ok'?'ok':'')}
function upd(){clearTimeout(t);t=setTimeout(async()=>{try{const r=await fetch('/strom/lookup?garden={{nr|urlencode}}&meter='+encodeURIComponent(m.value)+'&reading='+encodeURIComponent(rd.value));const j=await r.json();
show(c,j.msg,j.level);show(c2,j.rmsg,j.rlevel)}catch(e){}},300)}
m.oninput=upd;rd.oninput=upd</script>""",
                    wide=True, nr=nr, name=name, meter=meter, reading=reading, today=date.today().isoformat(),
                    reg=row["strom_meter_no"], last=last, chk=chk, rchk=rchk, art=art, art_label=art_label)
    return page("""<h1>{{art_label}} erfassen</h1>
{% if new_nr %}<div class=msg><p>Garten {{new_nr}} ist noch nicht angelegt.</p><form method=post action=/garden/create>
<input type=hidden name=nr value="{{new_nr}}"><input type=hidden name=kind value=strom><input type=hidden name=art value="{{art}}">
<label>Stromzählernummer (optional)<input name=meter_no value="{{new_meter}}" autocomplete=off></label>
<button>Garten {{new_nr}} anlegen</button></form></div>{% endif %}
<h2>Mit Foto (OCR)</h2><form method=post enctype=multipart/form-data>
<input type=hidden name=art value="{{art}}">
<label>Garten<input name=garden placeholder="z. B. 12 oder 12a" pattern="\s*0*[1-9][0-9]{0,3}\s*[a-zA-Z]?\s*" autocomplete=off required></label>
<label>Stromzählernummer (optional, falls bekannt)<input name=meter_no inputmode=numeric autocomplete=off></label>
<input id=p type=file name=photo accept="image/*" hidden>
<div id=pickbox>
<button type=button class=cam onclick="pick(1)"><svg width=26 height=26 viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=2 stroke-linecap=round stroke-linejoin=round aria-hidden=true style="margin-right:10px"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx=12 cy=13 r=4 /></svg>Stromzähler fotografieren</button>
<button type=button class=sec onclick="pick(0)">Foto aus Galerie wählen</button>
<p class=tip>Tipp: Zähler von vorn und gerade aufnehmen, Zahlenfeld scharf und ohne Spiegelung.</p>
</div>
<div id=previewbox hidden>
<p><strong>Foto prüfen:</strong> Ist das Zahlenfeld gut lesbar?</p>
<img id=prev alt="Vorschau des Fotos">
<button id=up class=cam style="margin-top:12px">Hochladen</button>
<button type=button class=sec id=again>Anderes Foto aufnehmen</button>
</div>
<p id=busy hidden class=msg>Foto wird hochgeladen und gelesen. Bitte kurz warten …</p>
<noscript><label>Foto<input type=file name=photo accept="image/*" capture=environment required></label><button>Foto senden</button></noscript>
</form>
<h2>Von Hand eingeben</h2>
<form method=post>
<input type=hidden name=step value=manual><input type=hidden name=art value="{{art}}">
<label>Garten<input name=garden placeholder="z. B. 12 oder 12a" pattern="\s*0*[1-9][0-9]{0,3}\s*[a-zA-Z]?\s*" autocomplete=off required></label>
<label>Stromzählernummer (optional)<input name=meter_no inputmode=numeric autocomplete=off></label>
<label class=chk><input type=checkbox name=save_meter value=1> Stromzählernummer im Garten hinterlegen</label>
<label>Stromzählerstand (kWh)<input name=reading inputmode=decimal required autocomplete=off></label>
<label>Ablesedatum<input name=read_date type=date value="{{today}}" required></label>
<label>Notiz<textarea name=note rows=2></textarea></label>
<button>Von Hand speichern</button>
</form>
<p class=bar><a class="btn sec" href=/logout>Abmelden</a><a class=btn href=/stromwart>Letzte Stromzählerstände</a></p>
<script>
const p=document.getElementById('p'),f=p.form,$=id=>document.getElementById(id);let url;
function pick(cam){cam?p.setAttribute('capture','environment'):p.removeAttribute('capture');p.click()}
p.onchange=()=>{if(!p.files.length)return;if(url)URL.revokeObjectURL(url);url=URL.createObjectURL(p.files[0]);$('prev').src=url;$('pickbox').hidden=true;$('previewbox').hidden=false}
$('again').onclick=()=>{p.value='';$('previewbox').hidden=true;$('pickbox').hidden=false;pick(1)}
f.onsubmit=()=>{$('busy').hidden=false;setTimeout(()=>f.querySelectorAll('button').forEach(b=>b.disabled=true),0)}
const meters={{ meters|tojson }};
function gnr(v){const m=v.trim().match(/^0*([1-9]\d{0,3})\s*([a-zA-Z]?)$/);return m?m[1]+m[2].toLowerCase():''}
document.querySelectorAll('input[name=garden]').forEach(inp=>{const i=inp.closest('form').querySelector('input[name=meter_no]'),set=()=>{if(i)i.value=meters[gnr(inp.value)]||''};inp.oninput=set;inp.onchange=set;set()})
</script>""", gardens=gardens, meters={x["nr"]: x["strom_meter_no"] or "" for x in gardens}, new_nr=new_nr, new_meter=new_meter, today=date.today().isoformat(), art=art, art_label=art_label)


@app.route("/logout")
def logout():
    session.clear()
    return redirect("/")


@app.route("/meter", methods=["POST"])
def water_meter():
    if not is_staff():
        return redirect("/wart/login")
    d = db()
    raw_garden = request.form.get("garden")
    g_row = find_garden(d, raw_garden)
    if not g_row:
        flash(garden_unknown(raw_garden)); return redirect("/wart")
    ok, msg = set_water_meter(d, g_row["nr"], request.form.get("meter_no", "").strip()[:30])
    flash(msg, "ok" if ok else "")
    return redirect("/wart")


@app.route("/upload", methods=["GET", "POST"])
def upload():
    if not is_staff():
        return redirect("/")
    d = db()
    art = ableseart(request.form.get("art") or request.args.get("art"))
    art_label = LESE_ART[art]
    back = "/upload?art=" + art
    gardens = d.execute(f"SELECT nr, meter_no FROM gardens ORDER BY {GARDEN_ORDER}").fetchall()
    new_nr = garden_nr(request.args.get("neu"))
    if new_nr and find_garden(d, new_nr):
        new_nr = None
    new_meter = request.args.get("meter", "").strip()[:30]
    raw_garden = request.form.get("garden")
    g_row = find_garden(d, raw_garden) if request.method == "POST" else None
    nr = g_row["nr"] if g_row else garden_nr(raw_garden)
    if request.method == "POST" and request.form.get("step") == "manual":
        if not g_row:
            return garden_unknown_redirect("/upload")
        try:
            reading = float(request.form.get("reading", "").replace(",", "."))
            datetime.strptime(request.form.get("read_date", ""), "%Y-%m-%d")
        except ValueError:
            flash("Zählerstand oder Datum ungültig."); return redirect(back)
        meter = request.form.get("meter_no", "").strip()[:30]
        if request.form.get("save_meter"):
            ok, msg = set_water_meter(d, nr, meter)
            flash(msg, "ok" if ok else "")
        hints = save_water_reading(d, nr, meter, reading,
                                   request.form["read_date"], request.form.get("note", ""), None, art)
        flash(f"{art_label} für Garten {nr} gespeichert.", "ok")
        for msg in hints:
            flash(msg)
        return redirect(back)
    if request.method == "POST" and request.form.get("step") == "save":
        photo = request.form.get("photo", "")
        if not g_row or not re.fullmatch(PHOTO_RE, photo) or not os.path.exists(os.path.join(PHOTOS, photo)) or not photo_allowed(d, photo, nr, "wasser"):
            abort(400)
        try:
            reading = float(request.form.get("reading", "").replace(",", "."))
            datetime.strptime(request.form.get("read_date", ""), "%Y-%m-%d")
        except ValueError:
            flash("Zählerstand oder Datum ungültig."); return redirect(back)
        meter = request.form.get("meter_no", "").strip()[:30]
        if request.form.get("save_meter"):
            ok, msg = set_water_meter(d, nr, meter)
            flash(msg, "ok" if ok else "")
        hints = save_water_reading(d, nr, meter, reading,
                                   request.form["read_date"], request.form.get("note", ""), photo, art)
        flash(f"{art_label} für Garten {nr} gespeichert.", "ok")
        for msg in hints:
            flash(msg)
        return redirect(back)
    if request.method == "POST" and request.files.get("photo"):
        if not g_row:
            return garden_unknown_redirect("/upload")
        up = request.files["photo"]
        try:
            up.stream.seek(0, 2); size = up.stream.tell(); up.stream.seek(0)
            raw_img = Image.open(up.stream)
            meta = extract_meta(raw_img, size, up.filename, up.mimetype)
            img = ImageOps.exif_transpose(raw_img).convert("RGB")
        except Exception:
            flash("Das ist kein gültiges Bild."); return redirect(back)
        row = g_row
        img.thumbnail((1600, 1600))
        name = save_photo(img, nr)
        d.execute("INSERT INTO photo_meta(photo,garden_nr,orig_name,mime,orig_bytes,width,height,taken_at,make,model,gps_lat,gps_lon,uploaded_at,uploaded_by,kind) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                  (name, nr, meta["orig_name"], meta["mime"], meta["orig_bytes"], meta["width"], meta["height"], meta["taken_at"], meta["make"], meta["model"],
                   meta["gps_lat"], meta["gps_lon"], datetime.now().isoformat(timespec="seconds"),
                   "vorstand" if is_admin() else f"wasserwart {session.get('wart_nr')}" if session.get("wart") else "paechter", "wasser"))
        d.commit()
        last = d.execute("SELECT reading, read_date FROM readings WHERE garden_nr=? AND metertype='Wasser' ORDER BY read_date DESC, id DESC LIMIT 1", (nr,)).fetchone()
        meter, raw_reading, ocr_text, method, conf = ocr(os.path.join(PHOTOS, name), row["meter_no"], last["reading"] if last else None)
        engine = "tesseract"
        try:
            engine += " " + str(pytesseract.get_tesseract_version())
            engine += " + opencv " + cv2.__version__ if cv2 is not None else ""
        except Exception:
            pass
        d.execute("INSERT OR REPLACE INTO ocr_results(photo,ocr_meter_no,ocr_reading,ocr_text,engine,method,confidence,created_at) VALUES(?,?,?,?,?,?,?,?)",
                  (name, meter, raw_reading, " ".join(ocr_text.split())[:2000], engine, method, round(conf, 1), datetime.now().isoformat(timespec="seconds")))  # reines OCR-Ergebnis, getrennt vom bestätigten Wert
        d.commit()
        meter = request.form.get("meter_no", "").strip()[:30] or meter  # manuell eingetippt hat Vorrang
        reading = format_reading(raw_reading)
        chk = meter_check(d, nr, meter, is_staff())
        rchk = reading_check(d, nr, parse_reading(reading), is_staff())
        return page("""<h1>Garten {{nr}}: {{art_label}} prüfen</h1><p>Automatisch erkannt. Bitte mit dem Foto vergleichen und korrigieren.</p>
<div class=pair><img src="/photo/{{name}}" alt="Wasserzähler"><form method=post><input type=hidden name=step value=save><input type=hidden name=photo value="{{name}}">
<input type=hidden name=garden value="{{nr}}"><input type=hidden name=art value="{{art}}">
{% if admin %}<div class=info><strong>Zur Kontrolle (Garten {{nr}})</strong><br>Hinterlegte Zählernummer: <b>{{reg or 'nicht hinterlegt'}}</b><br>
{% if last %}Letzte Ablesung: <b>{{last.reading}} m³</b> am {{last.read_date}}{% else %}Noch keine Ablesung vorhanden{% endif %}</div>{% endif %}
<label>Zählernummer<input id=meter name=meter_no value="{{meter}}" autocomplete=off></label>
<div id=chk class="msg {{ 'ok' if chk.level=='ok' }}"{% if not chk.msg %} hidden{% endif %}>{{chk.msg}}</div>
<label class=chk><input type=checkbox name=save_meter value=1> Wasserzählernummer für Garten {{nr}} hinterlegen</label>
<label>Zählerstand (m³)<input id=reading name=reading value="{{reading}}" inputmode=decimal required autocomplete=off></label>
<div id=chk2 class="msg {{ 'ok' if rchk.rlevel=='ok' }}"{% if not rchk.rmsg %} hidden{% endif %}>{{rchk.rmsg}}</div>
<label>Ablesedatum<input name=read_date type=date value="{{today}}" required></label><label>Notiz<textarea name=note rows=2></textarea></label>
<button>Speichern</button></form></div>
<script>const m=document.getElementById('meter'),c=document.getElementById('chk'),rd=document.getElementById('reading'),c2=document.getElementById('chk2');let t;
function show(el,msg,lv){el.textContent=msg;el.hidden=!msg;el.className='msg '+(lv=='ok'?'ok':'')}
function upd(){clearTimeout(t);t=setTimeout(async()=>{try{const r=await fetch('/lookup?garden={{nr|urlencode}}&meter='+encodeURIComponent(m.value)+'&reading='+encodeURIComponent(rd.value));const j=await r.json();
show(c,j.msg,j.level);show(c2,j.rmsg,j.rlevel)}catch(e){}},300)}
m.oninput=upd;rd.oninput=upd</script>""",
                    wide=True, nr=nr, name=name, meter=meter, reading=reading, today=date.today().isoformat(),
                    admin=is_staff(), reg=row["meter_no"], last=last, chk=chk, rchk=rchk, art=art, art_label=art_label)
    return page("""<h1>{{art_label}} erfassen</h1>
{% if new_nr %}<div class=msg><p>Garten {{new_nr}} ist noch nicht angelegt.</p><form method=post action=/garden/create>
<input type=hidden name=nr value="{{new_nr}}"><input type=hidden name=kind value=wasser><input type=hidden name=art value="{{art}}">
<label>Wasserzählernummer (optional)<input name=meter_no value="{{new_meter}}" autocomplete=off></label>
<button>Garten {{new_nr}} anlegen</button></form></div>{% endif %}
<h2>Mit Foto (OCR)</h2><form method=post enctype=multipart/form-data>
<input type=hidden name=art value="{{art}}">
<label>Garten<input name=garden placeholder="z. B. 12 oder 12a" pattern="\s*0*[1-9][0-9]{0,3}\s*[a-zA-Z]?\s*" autocomplete=off required></label>
<label>Zählernummer (optional, falls bekannt)<input name=meter_no inputmode=numeric autocomplete=off></label>
<input id=p type=file name=photo accept="image/*" hidden>
<div id=pickbox>
<button type=button class=cam onclick="pick(1)"><svg width=26 height=26 viewBox="0 0 24 24" fill=none stroke=currentColor stroke-width=2 stroke-linecap=round stroke-linejoin=round aria-hidden=true style="margin-right:10px"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx=12 cy=13 r=4 /></svg>Wasserzähler fotografieren</button>
<button type=button class=sec onclick="pick(0)">Foto aus Galerie wählen</button>
<p class=tip>Tipp: Zähler von vorn und gerade aufnehmen, Zahlenfeld scharf und ohne Spiegelung.</p>
</div>
<div id=previewbox hidden>
<p><strong>Foto prüfen:</strong> Ist das Zahlenfeld gut lesbar?</p>
<img id=prev alt="Vorschau des Fotos">
<button id=up class=cam style="margin-top:12px">Hochladen</button>
<button type=button class=sec id=again>Anderes Foto aufnehmen</button>
</div>
<p id=busy hidden class=msg>Foto wird hochgeladen und gelesen. Bitte kurz warten …</p>
<noscript><label>Foto<input type=file name=photo accept="image/*" capture=environment required></label><button>Foto senden</button></noscript>
</form>
<h2>Von Hand eingeben</h2>
<form method=post>
<input type=hidden name=step value=manual><input type=hidden name=art value="{{art}}">
<label>Garten<input name=garden placeholder="z. B. 12 oder 12a" pattern="\s*0*[1-9][0-9]{0,3}\s*[a-zA-Z]?\s*" autocomplete=off required></label>
<label>Zählernummer (optional)<input name=meter_no inputmode=numeric autocomplete=off></label>
<label class=chk><input type=checkbox name=save_meter value=1> Wasserzählernummer im Garten hinterlegen</label>
<label>Zählerstand (m³)<input name=reading inputmode=decimal required autocomplete=off></label>
<label>Ablesedatum<input name=read_date type=date value="{{today}}" required></label>
<label>Notiz<textarea name=note rows=2></textarea></label>
<button>Von Hand speichern</button>
</form>
<p class=bar><a class="btn sec" href=/logout>Abmelden</a><a class=btn href=/wart>Letzte Wasserzählerstände</a>{% if admin %}<a class=btn href={{home}}>Übersicht</a>{% endif %}</p>
<script>
const p=document.getElementById('p'),f=p.form,$=id=>document.getElementById(id);let url;
function pick(cam){cam?p.setAttribute('capture','environment'):p.removeAttribute('capture');p.click()}
p.onchange=()=>{if(!p.files.length)return;if(url)URL.revokeObjectURL(url);url=URL.createObjectURL(p.files[0]);$('prev').src=url;$('pickbox').hidden=true;$('previewbox').hidden=false}
$('again').onclick=()=>{p.value='';$('previewbox').hidden=true;$('pickbox').hidden=false;pick(1)}
f.onsubmit=()=>{$('busy').hidden=false;setTimeout(()=>f.querySelectorAll('button').forEach(b=>b.disabled=true),0)}
</script>
<script>
const meters={{ meters|tojson }};
function gnr(v){const m=v.trim().match(/^0*([1-9]\d{0,3})\s*([a-zA-Z]?)$/);return m?m[1]+m[2].toLowerCase():''}
document.querySelectorAll('input[name=garden]').forEach(inp=>{const i=inp.closest('form').querySelector('input[name=meter_no]'),set=()=>{if(i)i.value=meters[gnr(inp.value)]||''};inp.oninput=set;inp.onchange=set;set()})
</script>""", admin=is_staff(), home="/verwaltung" if is_haupt() else "/wart" if session.get("wart") else "/admin", gardens=gardens, meters={x["nr"]: x["meter_no"] or "" for x in gardens}, new_nr=new_nr, new_meter=new_meter, today=date.today().isoformat(), art=art, art_label=art_label)


@app.route("/garden/create", methods=["POST"])
def garden_create():
    """Neuen Garten anlegen, wenn die Gartennummer beim Erfassen unbekannt war (Wasserwart oder Stromwart)."""
    kind = request.form.get("kind", "")
    if kind == "wasser":
        if not is_staff():
            abort(403)
        back = "/upload?art=" + ableseart(request.form.get("art"))
    elif kind == "strom":
        if not is_strom_staff():
            abort(403)
        back = "/strom/upload?art=" + ableseart(request.form.get("art"))
    else:
        abort(400)
    d = db()
    nr = garden_nr(request.form.get("nr"))
    if not nr:
        flash("Gartennummer ungültig. Erlaubt: Zahl mit optionalem Buchstaben, z. B. 12, 1a oder 1C.")
        return redirect(back)
    if find_garden(d, nr):
        flash(f"Garten {nr} ist bereits vorhanden.")
        return redirect(back)
    meter = request.form.get("meter_no", "").strip()[:30]
    # Pächter-PIN wird nicht angezeigt: der Vorstand kann sie später im Vorstandsbereich setzen.
    d.execute("INSERT INTO gardens(nr,meter_no,strom_meter_no,pin_hash) VALUES(?,?,?,?)",
              (nr, meter if kind == "wasser" else "", meter if kind == "strom" else "",
               generate_password_hash(secrets.token_hex(16))))
    d.commit()
    flash(f"Garten {nr} angelegt. Die Pächter-PIN kann der Vorstand setzen.", "ok")
    return redirect(back)


@app.route("/lookup")
def lookup():
    if not is_staff():
        abort(403)
    nr = garden_nr(request.args.get("garden"))
    d = db()
    return jsonify({**meter_check(d, nr, request.args.get("meter", "")[:30], True),
                    **reading_check(d, nr, parse_reading(request.args.get("reading", "")), True)})


@app.route("/photo/<name>")
def photo(name):
    if not (is_staff() or is_stromwart()):
        abort(403)
    if not re.fullmatch(PHOTO_RE, name):
        abort(404)
    if not photo_allowed(db(), name):  # Dateinamen sind lesbar: Zugriff nur für die zuständige Rolle
        abort(403)
    return send_from_directory(PHOTOS, name)


def admin_only():
    if not is_admin():
        abort(403)


@app.route("/admin")
def admin():
    admin_only()
    d = db()
    return page("""<h1>Vorstand</h1><div class="noprint btnrows">
<div class=btnrow><a class=btn href="/upload?art=J">Wasser: Jahresablesung rechnungsrelevant erfassen</a> <a class="btn sec" href="/upload?art=Z">Wasser: Zwischenablesung rechnungsrelevant</a> <a class="btn sec" href="/upload?art=ZI">Wasser: Zwischenablesung informativ</a></div>
<div class=btnrow><a class=btn href="/strom/upload?art=J">Strom: Jahresablesung rechnungsrelevant erfassen</a> <a class="btn sec" href="/strom/upload?art=Z">Strom: Zwischenablesung rechnungsrelevant</a> <a class="btn sec" href="/strom/upload?art=ZI">Strom: Zwischenablesung informativ</a></div>
<div class=btnrow><a class=btn href=/admin/export.csv>Wasser-CSV-Export</a> <a class=btn href=/admin/export_strom.csv>Strom-CSV-Export</a></div>
</div><p class="noprint bar"><a class="btn sec" href=/logout>Abmelden</a></p>
""" + ISSUES_HTML + """
<div><h2>Garten anlegen / ändern</h2><form method=post action=/admin/garden id=gform>
<label>Gartennummer<input id=nr name=nr placeholder="z. B. 12 oder 12a" pattern="\s*[0-9]{1,4}\s*[a-zA-Z]?\s*" autocomplete=off required></label>
<label>Stromzählernummer<input id=strom_meter_no name=strom_meter_no autocomplete=off></label>
<label>Wasserzählernummer<input id=meter_no name=meter_no autocomplete=off></label>
<label>Neue PIN (leer = unverändert)<input id=pin name=pin autocomplete=new-password></label>
<input type=hidden name=orig_meter_no id=orig_meter_no><input type=hidden name=orig_strom_meter_no id=orig_strom_meter_no>
<p id=gstat class=tip></p><button>Speichern</button></form>
<script>
const gn=document.getElementById('nr'),gsm=document.getElementById('strom_meter_no'),gwm=document.getElementById('meter_no'),gom=document.getElementById('orig_meter_no'),gos=document.getElementById('orig_strom_meter_no'),gst=document.getElementById('gstat');let gt;
async function gardenLookup(){const v=gn.value.trim();if(!v){gom.value='';gos.value='';gst.textContent='';return}try{const r=await fetch('/admin/garden_lookup?nr='+encodeURIComponent(v));const j=await r.json();if(gn.value.trim()!==v)return;if(j.exists){gn.value=j.nr;gsm.value=j.strom_meter_no;gwm.value=j.meter_no;gos.value=j.strom_meter_no;gom.value=j.meter_no;gst.textContent='Garten vorhanden. PIN '+(j.pin_set?'ist gesetzt (leer = unverändert)':'ist nicht gesetzt')}else{gsm.value='';gwm.value='';gos.value='';gom.value='';gst.textContent='Neuer Garten – wird beim Speichern angelegt.'}}catch(e){}}
gn.oninput=()=>{clearTimeout(gt);gt=setTimeout(gardenLookup,300)};gn.onchange=()=>{clearTimeout(gt);gardenLookup()};
if(gn.value) gardenLookup();
</script></div>
<div class=cols><div>""" + WART_HTML + """</div>
<div id=backup><h2>Backup</h2><p>Sichert die Datenbank mit allen Ablesungen. Sie enthält auch die (gehashten) PINs, bitte sicher aufbewahren.</p>
<p class=bar><a class=btn href=/admin/backup.db>Datenbank (.db)</a><a class="btn sec" href=/admin/backup.zip>Komplett mit Fotos (ZIP)</a></p></div></div>
""" + STROM_HTML + """
<h2>Gärten</h2><div class=wrap><table><tr><th>Nr<th>Wasserzählernummer<th>Stromzählernummer</tr>{% for x in gardens %}<tr><td>{{x.nr}}<td>{{x.meter_no}}<td>{{x.strom_meter_no}}</tr>{% endfor %}</table></div>
<h2>Letzte Ablesungen</h2><div class=wrap><table><tr><th>Datum<th>Garten<th>Metertype<th>Art<th>Zähler<th>Stand<th>Notiz<th>Aufnahme<th>Kamera<th>OCR-Stand<th>Foto<th></tr>
{% for r in rows %}<tr><td>{{r.read_date}}<td>{{r.garden_nr}}<td>{{r.metertype or '–'}}<td title="{{art_name(r.art) if r.art else ''}}">{{r.art or '–'}}<td>{{r.meter_no}}<td>{{r.reading}} {{'kWh' if r.metertype == 'Strom' else 'm³'}}<td>{{r.note}}<td>{{r.taken_at or '–'}}<td>{{(r.make ~ ' ' ~ r.model).strip() or '–'}}<td>{% set st = ocr_state(r.ocr_reading, r.reading, true) %}{% if st == '' %}–{% elif st == 'nicht erkannt' %}nicht erkannt{% else %}{{fmt(r.ocr_reading)}}{% if st == 'ja' %} (korrigiert){% endif %}{% endif %}<td>{% if r.photo %}<a href="/photo/{{r.photo}}">Foto</a>{% else %}–{% endif %}
<td><form method=post action="/admin/delete/{{r.id}}" onsubmit="return confirm('Löschen?')"><button class=sec>Löschen</button></form></tr>{% endfor %}</table></div>""",
                gardens=d.execute(f"SELECT nr, meter_no, strom_meter_no FROM gardens ORDER BY {GARDEN_ORDER}").fetchall(),
                rows=d.execute("SELECT r.*, m.taken_at, m.make, m.model, o.ocr_reading, o.ocr_meter_no FROM readings r LEFT JOIN photo_meta m ON m.photo=r.photo LEFT JOIN ocr_results o ON o.photo=r.photo ORDER BY r.read_date DESC, r.id DESC LIMIT 200").fetchall(), ocr_state=ocr_state, fmt=format_reading,
                **manage_ctx(d), wide=True)


ISSUES_HTML = """<h2 id=issues>Unstimmigkeiten{% if open_n %} <span class=badge>{{open_n}} offen</span>{% endif %}</h2>
{% if issues %}<div class=wrap><table><tr><th>Erfasst<th>Garten<th>Metertype<th>Art<th>Hinweis<th></tr>
{% for i in issues %}<tr><td>{{i.created_at[:16]|replace('T',' ')}}<td>{{i.garden_nr}}<td>{{i.metertype or '–'}}<td>{{i.kind}}{% if i.severity=='info' %} (Info){% endif %}<td>{{i.message}}
<td><form method=post action="/issue/{{i.id}}/done"><button class=sec>Erledigt</button></form></tr>{% endfor %}</table></div>{% else %}<p>Keine offenen Unstimmigkeiten.</p>{% endif %}"""
WART_HTML = """<h2 id=wart>Wasserwarte</h2><p>Wasserwarte erfassen Ablesungen für alle Gärten und sehen die letzten Zählerstände.
Der Haupt-Wasserwart sieht zusätzlich den Ablesestand, bearbeitet Unstimmigkeiten und setzt die PINs der Wasserwarte 2-4.</p>
<table><tr><th>Wasserwart<th>PIN<th></tr>{% for n, name, isset in warts %}<tr><td>{{name}}<td>{% if isset %}gesetzt{% else %}–{% endif %}
<td>{% if isset and n in wart_slots %}<form method=post action=/wart/pin onsubmit="return confirm('Zugang von {{name}} sperren?')"><input type=hidden name=slot value={{n}}><input type=hidden name=delete value=1><button class=sec>Sperren</button></form>{% endif %}</tr>{% endfor %}</table>
<form method=post action=/wart/pin><label>Wasserwart<select name=slot>{% for n, name, isset in warts if n in wart_slots %}<option value={{n}}>{{name}}</option>{% endfor %}</select></label>
<label>Neue PIN<input name=pin type=password inputmode=numeric autocomplete=new-password minlength=4 required></label><button>PIN speichern</button></form>"""


STROM_HTML = """<h2 id=stromwart>Stromwart</h2><p>Der Stromwart erfasst Jahresablesungen rechnungsrelevant, Zwischenablesungen rechnungsrelevant und Zwischenablesungen informativ für alle Gärten (mit Foto und OCR oder von Hand)
und sieht die letzten Stromzählerstände. Seine PIN legt der Vorstand hier fest. <a href=/stromwart>Letzte Stromzählerstände ansehen</a></p>
<table><tr><th>Stromwart<th>PIN<th></tr><tr><td>Stromwart<td>{% if strom_pin %}gesetzt{% else %}–{% endif %}</td>
<td>{% if strom_pin %}<form method=post action=/stromwart/pin onsubmit="return confirm('Zugang des Stromwarts sperren?')"><input type=hidden name=delete value=1><button class=sec>Sperren</button></form>{% endif %}</td></tr></table>
<form method=post action=/stromwart/pin><label>Neue PIN<input name=pin type=password inputmode=numeric autocomplete=new-password minlength=4 required></label><button>PIN speichern</button></form>"""


def manage_ctx(d):
    """Daten für Unstimmigkeiten, Wasserwart- und Stromwart-PINs (Vorstand und Haupt-Wasserwart)."""
    hashes = wart_hashes(d)
    # Datenschutz: der Haupt-Wasserwart sieht nur Wasser-Unstimmigkeiten, der Vorstand alle.
    where = "" if is_admin() else " AND metertype='Wasser'"
    return {"issues": d.execute(f"SELECT * FROM issues WHERE resolved=0{where} ORDER BY id DESC LIMIT 100").fetchall(),
            "open_n": d.execute(f"SELECT COUNT(*) FROM issues WHERE resolved=0{where}").fetchone()[0],
            "warts": [(n, wart_name(n), n in hashes) for n in WART_SLOTS], "wart_slots": wart_slots(),
            "strom_pin": bool(stromwart_hash(d))}


def wart_slots():
    """Welche Wasserwart-PINs darf der Angemeldete setzen? Vorstand alle, Haupt-Wasserwart 2-4."""
    return WART_SLOTS if is_admin() else WART_SLOTS[1:] if is_haupt() else ()


def manage_home():
    return "/admin" if is_admin() else "/verwaltung"


@app.route("/issue/<int:iid>/done", methods=["POST"])
def issue_done(iid):
    if not can_manage():
        abort(403)
    d = db()
    row = d.execute("SELECT metertype FROM issues WHERE id=?", (iid,)).fetchone()
    if not is_admin() and row and row["metertype"] == "Strom":
        abort(403)
    d.execute("UPDATE issues SET resolved=1, resolved_at=? WHERE id=?", (datetime.now().isoformat(timespec="seconds"), iid)); d.commit()
    return redirect(manage_home() + "#issues")


@app.route("/wart/pin", methods=["POST"])
def wart_pin():
    slot = request.form.get("slot", type=int)
    if not can_manage() or slot not in wart_slots():
        abort(403)
    d, back = db(), redirect(manage_home() + "#wart")
    if request.form.get("delete"):
        d.execute("DELETE FROM settings WHERE key=?", (f"wart_pin_hash_{slot}",)); d.commit()
        flash(f"Zugang von {wart_name(slot)} gesperrt.", "ok")
        return back
    pin = request.form.get("pin", "").strip()
    if len(pin) < 4:
        flash("Die PIN braucht mindestens 4 Zeichen.")
        return back
    if any(check_password_hash(h, pin) for n, h in wart_hashes(d).items() if n != slot):
        flash("Diese PIN hat schon ein anderer Wasserwart. Bitte eine andere wählen.")  # sonst wäre die Anmeldung nicht eindeutig
        return back
    d.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)", (f"wart_pin_hash_{slot}", generate_password_hash(pin))); d.commit()
    flash(f"PIN für {wart_name(slot)} gespeichert.", "ok")
    return back


@app.route("/stromwart/pin", methods=["POST"])
def stromwart_pin():
    admin_only()
    d = db()
    if request.form.get("delete"):
        d.execute("DELETE FROM settings WHERE key='stromwart_pin_hash'"); d.commit()
        flash("Zugang des Stromwarts gesperrt.", "ok")
        return redirect("/admin#stromwart")
    pin = request.form.get("pin", "").strip()
    if len(pin) < 4:
        flash("Die PIN braucht mindestens 4 Zeichen.")
        return redirect("/admin#stromwart")
    d.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('stromwart_pin_hash',?)", (generate_password_hash(pin),)); d.commit()
    flash("PIN für den Stromwart gespeichert.", "ok")
    return redirect("/admin#stromwart")


def stichtag(d):
    row = d.execute("SELECT value FROM settings WHERE key='stichtag'").fetchone()
    return row["value"] if row else f"{date.today().year}-01-01"


@app.route("/verwaltung", methods=["GET", "POST"])
def verwaltung():
    """Ablesestand seit Stichtag, Unstimmigkeiten, Wasserwart-PINs (Haupt-Wasserwart und Vorstand)."""
    if not can_manage():
        return redirect("/wart" if is_staff() else "/wart/login")
    d = db()
    if request.method == "POST":
        try:
            day = datetime.strptime(request.form.get("stichtag", ""), "%Y-%m-%d").date().isoformat()
        except ValueError:
            flash("Datum ungültig.")
        else:
            d.execute("INSERT OR REPLACE INTO settings(key,value) VALUES('stichtag',?)", (day,)); d.commit()
            flash("Stichtag gespeichert.", "ok")
        return redirect("/verwaltung")
    day = stichtag(d)
    rows = d.execute("""SELECT g.nr, r.read_date, r.reading, m.uploaded_by FROM gardens g
        LEFT JOIN readings r ON r.id=(SELECT id FROM readings WHERE garden_nr=g.nr AND metertype='Wasser' AND read_date>=? ORDER BY read_date DESC, id DESC LIMIT 1)
        LEFT JOIN photo_meta m ON m.photo=r.photo ORDER BY CAST(g.nr AS INTEGER), lower(g.nr), g.nr""", (day,)).fetchall()
    done = sum(1 for r in rows if r["read_date"])
    return page("""<h1>{% if session.admin %}Ablesestand{% else %}Verwaltung{% endif %}</h1>
<p class="noprint bar"><a class=btn href="/upload?art=J">Jahresablesung rechnungsrelevant erfassen</a><a class="btn sec" href="/upload?art=Z">Zwischenablesung rechnungsrelevant</a><a class="btn sec" href="/upload?art=ZI">Zwischenablesung informativ</a><a class="btn sec" href=/logout>Abmelden</a></p>
<h2>Ablesestand</h2><form method=post class=noprint><label>Stichtag (Ablesungen ab diesem Tag zählen)<input name=stichtag type=date value="{{day}}" required></label><button class=sec>Stichtag speichern</button></form>
<p><b>{{done}} von {{rows|length}}</b> Gärten seit {{day}} abgelesen, <b>{{rows|length - done}}</b> offen.</p>
<p class="noprint bar"><button type=button class=sec data-f=all>Alle</button><button type=button class=sec data-f=offen>Nur offene</button><button type=button class=sec data-f=ok>Nur abgelesene</button></p>
<div class=wrap><table id=st><tr><th>Garten<th>Status<th>Ablesedatum<th>Stand (m³)<th>Erfasst von</tr>
{% for r in rows %}<tr data-s="{{'ok' if r.read_date else 'offen'}}"><td>{{r.nr}}<td>{% if r.read_date %}abgelesen{% else %}<b>offen</b>{% endif %}<td>{{r.read_date or ''}}<td>{{r.reading if r.read_date else ''}}<td>{{r.uploaded_by or ''}}</tr>{% endfor %}</table></div>
<script>document.querySelectorAll('[data-f]').forEach(b=>b.onclick=()=>document.querySelectorAll('#st tr[data-s]').forEach(r=>r.hidden=b.dataset.f!='all'&&r.dataset.s!=b.dataset.f))</script>
""" + ISSUES_HTML + WART_HTML, rows=rows, done=done, day=day, wide=True, **manage_ctx(d))


def snapshot(path):
    """Konsistente Kopie der laufenden Datenbank (SQLite-Backup-Funktion)."""
    dst = sqlite3.connect(path)
    db().backup(dst)
    dst.close()


def send_temp(path, name, mime):
    f = open(path, "rb")
    os.remove(path)  # Datei bleibt bis zum Ende des Downloads geöffnet, danach ist nichts zurückgeblieben
    return send_file(f, as_attachment=True, download_name=name, mimetype=mime)


@app.route("/admin/backup.db")
def backup_db():
    admin_only()
    fd, tmp = tempfile.mkstemp(suffix=".db"); os.close(fd)
    snapshot(tmp)
    return send_temp(tmp, f"zaehlerablesung_backup_{date.today()}.db", "application/octet-stream")


@app.route("/admin/backup.zip")
def backup_zip():
    admin_only()
    fd, dbtmp = tempfile.mkstemp(suffix=".db"); os.close(fd)
    snapshot(dbtmp)
    fd, ztmp = tempfile.mkstemp(suffix=".zip"); os.close(fd)
    with zipfile.ZipFile(ztmp, "w", zipfile.ZIP_STORED) as z:
        z.write(dbtmp, "daten.db")
        for n in sorted(os.listdir(PHOTOS)):
            z.write(os.path.join(PHOTOS, n), "photos/" + n)
    os.remove(dbtmp)
    return send_temp(ztmp, f"zaehlerablesung_backup_komplett_{date.today()}.zip", "application/zip")


@app.route("/admin/garden_lookup")
def admin_garden_lookup():
    admin_only()
    row = find_garden(db(), request.args.get("nr"))
    if not row:
        return jsonify({"exists": False})
    return jsonify({"exists": True, "nr": row["nr"], "meter_no": row["meter_no"] or "",
                    "strom_meter_no": row["strom_meter_no"] or "", "pin_set": bool(row["pin_hash"])})


@app.route("/admin/garden", methods=["POST"])
def admin_garden():
    admin_only()
    nr, pin, d = garden_nr(request.form.get("nr")), request.form.get("pin", "").strip(), db()
    if not nr:
        flash("Gartennummer ungültig. Erlaubt: Zahl mit optionalem Buchstaben, z. B. 12, 1a oder 1C.")
        return redirect("/admin")
    new_meter = request.form.get("meter_no", "").strip()
    new_strom = request.form.get("strom_meter_no", "").strip()
    row = find_garden(d, nr)
    if row:
        old_meter, old_strom = row["meter_no"] or "", row["strom_meter_no"] or ""
        # Nur geänderte Felder schreiben. Die ausgeblendeten Felder enthalten die Werte, die beim Laden im Formular
        # standen; fehlen sie (z. B. ohne JavaScript), wird ein leeres Feld nicht als Löschen gewertet.
        if "orig_meter_no" in request.form:
            meter_changed = new_meter != request.form["orig_meter_no"].strip()
        else:
            meter_changed = bool(new_meter) and new_meter != old_meter
        if "orig_strom_meter_no" in request.form:
            strom_changed = new_strom != request.form["orig_strom_meter_no"].strip()
        else:
            strom_changed = bool(new_strom) and new_strom != old_strom
        sets, vals = [], []
        if meter_changed:
            sets.append("meter_no=?"); vals.append(new_meter)
        if strom_changed:
            sets.append("strom_meter_no=?"); vals.append(new_strom)
        if pin:
            sets.append("pin_hash=?"); vals.append(generate_password_hash(pin))
        if sets:
            d.execute(f"UPDATE gardens SET {', '.join(sets)} WHERE nr=?", (*vals, row["nr"])); d.commit()
            flash("Gespeichert.", "ok")
        else:
            flash("Keine Änderungen.")
    else:
        new_pin = pin or str(secrets.randbelow(900000) + 100000)
        d.execute("INSERT INTO gardens(nr,meter_no,strom_meter_no,pin_hash) VALUES(?,?,?,?)",
                  (nr, new_meter, new_strom, generate_password_hash(new_pin)))
        d.commit()
        flash(f"Garten {nr} angelegt." + (f" PIN: {new_pin} (nur jetzt sichtbar, bitte notieren)" if not pin else ""), "ok")
    return redirect("/admin")


@app.route("/admin/seed", methods=["POST"])
def admin_seed():
    admin_only()
    abort(403)  # "Alle Gärten auf einmal" ist deaktiviert, weil die Pächter-Anmeldung ausgesetzt ist


@app.route("/admin/delete/<int:rid>", methods=["POST"])
def admin_delete(rid):
    admin_only()
    d = db()
    d.execute("DELETE FROM issues WHERE reading_id=?", (rid,)); d.execute("DELETE FROM readings WHERE id=?", (rid,)); d.commit()
    return redirect("/admin")


@app.route("/admin/export.csv")
def export():
    admin_only()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Wasserzaehlernummer", "Ablesedatum", "Art", "Wasserzaehlerstand_m3"])
    for r in db().execute("SELECT meter_no, read_date, art, reading FROM readings WHERE metertype='Wasser' "
                          "ORDER BY read_date, CAST(garden_nr AS INTEGER), lower(garden_nr), garden_nr"):
        w.writerow([csv_safe(r["meter_no"]), r["read_date"], r["art"] or "", str(r["reading"]).replace(".", ",")])
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=Wasserablesungen_{date.today()}.csv"})


@app.route("/admin/export_strom.csv")
def export_strom():
    admin_only()
    buf = io.StringIO()
    w = csv.writer(buf, delimiter=";")
    w.writerow(["Stromzaehlernummer", "Ablesedatum", "Art", "Stromzaehlerstand_kWh"])
    for r in db().execute("SELECT meter_no, read_date, art, reading FROM readings WHERE metertype='Strom' "
                          "ORDER BY read_date, CAST(garden_nr AS INTEGER), lower(garden_nr), garden_nr"):
        w.writerow([csv_safe(r["meter_no"]), r["read_date"], r["art"] or "", str(r["reading"]).replace(".", ",")])
    return Response("\ufeff" + buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": f"attachment; filename=Stromablesungen_{date.today()}.csv"})


if __name__ == "__main__":
    from waitress import serve
    try:
        rename_old_photos()
    except Exception as e:  # die App startet trotzdem, alte Namen funktionieren weiter
        print(f"Umbenennen alter Fotos fehlgeschlagen: {e}")
    serve(app, host="0.0.0.0", port=int(os.environ.get("PORT", 8010)))
