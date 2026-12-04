"""Aplikasi Tanda Tangan Digital — surat & sertifikat dengan verifikasi QR."""
import csv
import hashlib
import hmac
import io
import json
import os
import secrets
import sqlite3
import time
import zipfile
from datetime import datetime
from functools import wraps
from zoneinfo import ZoneInfo

from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   send_file, session, url_for)
from pypdf import PdfReader, PdfWriter
from werkzeug.middleware.proxy_fix import ProxyFix

import pdfsign

# ------------------------------------------------------------------ Konfigurasi
DATA_DIR = os.environ.get("DATA_DIR", os.path.join(os.path.dirname(os.path.abspath(__file__)), "data"))
DB_PATH = os.path.join(DATA_DIR, "ttd.sqlite3")
FILES_DIR = os.path.join(DATA_DIR, "files")
ASSET_DIR = os.path.join(DATA_DIR, "assets")
for d in (DATA_DIR, FILES_DIR, ASSET_DIR):
    os.makedirs(d, exist_ok=True)

ADMIN_USERNAME = os.environ.get("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
BASE_URL = os.environ.get("BASE_URL", "").rstrip("/")
MAX_BATCH = int(os.environ.get("MAX_BATCH", "300"))
TZ = ZoneInfo(os.environ.get("TZ_NAME", "Asia/Jakarta"))


def _secret_key():
    env = os.environ.get("SECRET_KEY")
    if env:
        return env
    p = os.path.join(DATA_DIR, ".secret_key")
    if not os.path.exists(p):
        with open(p, "w") as f:
            f.write(secrets.token_hex(32))
    return open(p).read().strip()


app = Flask(__name__)
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1)
app.config.update(
    SECRET_KEY=_secret_key(),
    MAX_CONTENT_LENGTH=40 * 1024 * 1024,
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=os.environ.get("COOKIE_SECURE", "1") == "1",
    PERMANENT_SESSION_LIFETIME=60 * 60 * 12,
)

BULAN = ["Januari", "Februari", "Maret", "April", "Mei", "Juni", "Juli", "Agustus",
         "September", "Oktober", "November", "Desember"]
ROMAWI = ["I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"]


def now():
    return datetime.now(TZ)


def tanggal_id(dt):
    return f"{dt.day} {BULAN[dt.month - 1]} {dt.year}"


app.jinja_env.filters["tgl"] = lambda s: tanggal_id(datetime.fromisoformat(s)) if s else ""
app.jinja_env.filters["jam"] = lambda s: datetime.fromisoformat(s).strftime("%H:%M") if s else ""


# ------------------------------------------------------------------ Database
SCHEMA = """
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    nama TEXT NOT NULL,
    acara_text TEXT,
    tanggal_text TEXT,
    nomor_format TEXT,
    template_kind TEXT DEFAULT 'default',
    template_file TEXT,
    config TEXT,
    created_at TEXT
);
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    nomor TEXT,
    judul TEXT,
    keterangan TEXT,
    event_id INTEGER,
    signer_name TEXT,
    signer_title TEXT,
    original_name TEXT,
    filename TEXT,
    sha256 TEXT,
    created_at TEXT,
    revoked INTEGER DEFAULT 0,
    revoked_at TEXT,
    revoked_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_doc_event ON documents(event_id);
"""

DEFAULT_SETTINGS = {
    "org_name": "Takmir Masjid Jogokariyan",
    "org_address": "Jl. Jogokariyan No. 36, Mantrijeron, Yogyakarta",
    "city": "Yogyakarta",
    "signer_name": "",
    "signer_title": "Ketua Takmir Masjid Jogokariyan",
}


def db():
    if "db" not in g:
        g.db = sqlite3.connect(DB_PATH)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def _close_db(_exc):
    d = g.pop("db", None)
    if d is not None:
        d.close()


def init_db():
    con = sqlite3.connect(DB_PATH)
    con.executescript(SCHEMA)
    for k, v in DEFAULT_SETTINGS.items():
        con.execute("INSERT OR IGNORE INTO settings(key, value) VALUES (?, ?)", (k, v))
    con.commit()
    con.close()


init_db()


def get_settings():
    return {r["key"]: r["value"] for r in db().execute("SELECT key, value FROM settings")}


def set_setting(k, v):
    db().execute("INSERT INTO settings(key, value) VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (k, v))


SIG_PATH = os.path.join(ASSET_DIR, "signature.png")
STAMP_PATH = os.path.join(ASSET_DIR, "stamp.png")


def new_doc_id():
    # 10 karakter, tanpa huruf/angka yang mirip (0/O, 1/I/L)
    alphabet = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
    while True:
        did = "".join(secrets.choice(alphabet) for _ in range(10))
        if not db().execute("SELECT 1 FROM documents WHERE id=?", (did,)).fetchone():
            return did


def base_url():
    return BASE_URL or request.host_url.rstrip("/")


def verify_url(doc_id):
    return f"{base_url()}/v/{doc_id}"


def sha256(b):
    return hashlib.sha256(b).hexdigest()


def safe_name(name, fallback="dokumen"):
    keep = "".join(ch if ch.isalnum() or ch in " -_." else "_" for ch in (name or ""))
    return keep.strip()[:80] or fallback


# ------------------------------------------------------------------ Keamanan
@app.before_request
def csrf_protect():
    if "csrf" not in session:
        session["csrf"] = secrets.token_urlsafe(32)
    if request.method == "POST" and request.endpoint not in ("verify_upload",):
        token = request.form.get("csrf_token", "")
        if not hmac.compare_digest(token, session.get("csrf", "")):
            abort(400, "Token formulir kedaluwarsa. Muat ulang halaman lalu coba lagi.")


@app.context_processor
def inject_globals():
    return {"csrf_token": session.get("csrf", ""), "org_name": get_settings().get("org_name") or ""}


@app.after_request
def security_headers(resp):
    resp.headers.setdefault("X-Content-Type-Options", "nosniff")
    resp.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    resp.headers.setdefault("Referrer-Policy", "same-origin")
    return resp


def login_required(fn):
    @wraps(fn)
    def wrapper(*a, **kw):
        if not session.get("auth"):
            return redirect(url_for("login", next=request.path))
        return fn(*a, **kw)
    return wrapper


_failed = {}


@app.route("/login", methods=["GET", "POST"])
def login():
    if not ADMIN_PASSWORD:
        return render_template("login.html", no_password=True)
    if request.method == "POST":
        # Di belakang Cloudflare, IP asli pengunjung ada di header CF-Connecting-IP
        ip = request.headers.get("CF-Connecting-IP") or request.remote_addr or "?"
        fails = _failed.get(ip, [])
        fails = [t for t in fails if time.time() - t < 900]
        if len(fails) >= 8:
            flash("Terlalu banyak percobaan gagal. Coba lagi 15 menit lagi.", "error")
            return render_template("login.html"), 429
        u = request.form.get("username", "")
        p = request.form.get("password", "")
        if hmac.compare_digest(u, ADMIN_USERNAME) and hmac.compare_digest(p, ADMIN_PASSWORD):
            session.clear()
            session["auth"] = True
            session["csrf"] = secrets.token_urlsafe(32)
            session.permanent = True
            _failed.pop(ip, None)
            nxt = request.args.get("next", "")
            return redirect(nxt if nxt.startswith("/") and not nxt.startswith("//") else url_for("dashboard"))
        fails.append(time.time())
        _failed[ip] = fails
        time.sleep(1)
        flash("Nama pengguna atau kata sandi salah.", "error")
    return render_template("login.html")


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    return redirect(url_for("login"))


# ------------------------------------------------------------------ Dasbor
@app.route("/")
@login_required
def dashboard():
    d = db()
    stats = {
        "surat": d.execute("SELECT COUNT(*) FROM documents WHERE kind='surat'").fetchone()[0],
        "sertifikat": d.execute("SELECT COUNT(*) FROM documents WHERE kind='sertifikat'").fetchone()[0],
        "acara": d.execute("SELECT COUNT(*) FROM events").fetchone()[0],
        "dicabut": d.execute("SELECT COUNT(*) FROM documents WHERE revoked=1").fetchone()[0],
    }
    recent = d.execute("SELECT * FROM documents ORDER BY created_at DESC LIMIT 8").fetchall()
    s = get_settings()
    ready = bool(s.get("signer_name")) and os.path.exists(SIG_PATH)
    return render_template("dashboard.html", stats=stats, recent=recent, ready=ready, s=s)


# ------------------------------------------------------------------ Pengaturan
@app.route("/pengaturan", methods=["GET", "POST"])
@login_required
def settings_page():
    if request.method == "POST":
        for k in DEFAULT_SETTINGS:
            set_setting(k, request.form.get(k, "").strip())
        remove_white = request.form.get("remove_white") == "1"
        sig_file = request.files.get("signature_file")
        sig_drawn = request.form.get("signature_drawn", "")
        try:
            if sig_file and sig_file.filename:
                with open(SIG_PATH, "wb") as f:
                    f.write(pdfsign.clean_signature_image(sig_file.read(), remove_white))
            elif sig_drawn.startswith("data:image/png;base64,"):
                import base64
                raw = base64.b64decode(sig_drawn.split(",", 1)[1])
                with open(SIG_PATH, "wb") as f:
                    f.write(pdfsign.clean_signature_image(raw, False))
            stamp = request.files.get("stamp_file")
            if stamp and stamp.filename:
                with open(STAMP_PATH, "wb") as f:
                    f.write(pdfsign.clean_signature_image(stamp.read(), remove_white))
        except Exception:
            flash("Gambar tidak bisa dibaca. Gunakan file PNG atau JPG.", "error")
            return redirect(url_for("settings_page"))
        if request.form.get("delete_stamp") == "1" and os.path.exists(STAMP_PATH):
            os.remove(STAMP_PATH)
        db().commit()
        flash("Pengaturan tersimpan.", "ok")
        return redirect(url_for("settings_page"))
    return render_template("settings.html", s=get_settings(),
                           has_sig=os.path.exists(SIG_PATH), has_stamp=os.path.exists(STAMP_PATH),
                           v=int(time.time()))


@app.route("/aset/<name>")
@login_required
def asset(name):
    p = {"signature": SIG_PATH, "stamp": STAMP_PATH}.get(name)
    if not p or not os.path.exists(p):
        abort(404)
    return send_file(p, mimetype="image/png", max_age=0)


def block_kwargs(doc_id):
    s = get_settings()
    return dict(verify_url=verify_url(doc_id), doc_id=doc_id,
                signer_name=s.get("signer_name") or "-", signer_title=s.get("signer_title") or "",
                signature_path=SIG_PATH, stamp_path=STAMP_PATH if os.path.exists(STAMP_PATH) else None)


def require_ready():
    s = get_settings()
    if not s.get("signer_name") or not os.path.exists(SIG_PATH):
        flash("Lengkapi dulu nama penandatangan dan gambar tanda tangan di menu Pengaturan.", "error")
        return False
    return True


# ------------------------------------------------------------------ Surat
@app.route("/surat", methods=["GET"])
@login_required
def letters():
    q = request.args.get("q", "").strip()
    sql = "SELECT * FROM documents WHERE kind='surat'"
    args = []
    if q:
        sql += " AND (nomor LIKE ? OR judul LIKE ? OR keterangan LIKE ? OR id LIKE ?)"
        args = [f"%{q}%"] * 4
    rows = db().execute(sql + " ORDER BY created_at DESC LIMIT 300", args).fetchall()
    return render_template("letters.html", rows=rows, q=q)


@app.route("/surat/baru", methods=["GET", "POST"])
@login_required
def letter_new():
    if request.method == "GET":
        return render_template("letter_new.html", s=get_settings(),
                               has_sig=os.path.exists(SIG_PATH), v=int(time.time()))
    if not require_ready():
        return redirect(url_for("settings_page"))
    f = request.files.get("pdf")
    if not f or not f.filename.lower().endswith(".pdf"):
        flash("Pilih file surat berformat PDF.", "error")
        return redirect(url_for("letter_new"))
    if not request.form.get("perihal", "").strip():
        flash("Perihal surat wajib diisi, karena ditampilkan di halaman verifikasi.", "error")
        return redirect(url_for("letter_new"))
    src = f.read()
    try:
        page = int(request.form.get("page") or 0)
        x = float(request.form.get("x_pct") or 60)
        y = float(request.form.get("y_pct") or 70)
        scale = float(request.form.get("scale") or 1)
    except ValueError:
        flash("Posisi tanda tangan tidak valid.", "error")
        return redirect(url_for("letter_new"))
    page_index = page - 1 if page > 0 else -1
    show_name = request.form.get("show_name") == "1"
    preview = request.form.get("action") == "preview"
    doc_id = "PRATINJAU" if preview else new_doc_id()
    try:
        out = pdfsign.sign_pdf(src, page_index=page_index, x_pct=x, y_pct=y, scale=scale,
                               show_name=show_name, preview=preview, **block_kwargs(doc_id))
    except Exception as e:
        flash(f"Gagal memproses PDF: {e}", "error")
        return redirect(url_for("letter_new"))
    if preview:
        return send_file(io.BytesIO(out), mimetype="application/pdf", download_name="pratinjau.pdf")

    s = get_settings()
    fname = f"{doc_id}.pdf"
    with open(os.path.join(FILES_DIR, fname), "wb") as fh:
        fh.write(out)
    db().execute(
        """INSERT INTO documents(id, kind, nomor, judul, keterangan, signer_name, signer_title,
           original_name, filename, sha256, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (doc_id, "surat", request.form.get("nomor", "").strip(), request.form.get("perihal", "").strip(),
         request.form.get("tujuan", "").strip(), s.get("signer_name"), s.get("signer_title"),
         f.filename, fname, sha256(out), now().isoformat()))
    db().commit()
    flash("Surat berhasil ditandatangani.", "ok")
    return redirect(url_for("doc_detail", doc_id=doc_id))


# ------------------------------------------------------------------ Dokumen umum
def get_doc(doc_id):
    row = db().execute("SELECT * FROM documents WHERE id=?", (doc_id.upper(),)).fetchone()
    if not row:
        abort(404)
    return row


@app.route("/dokumen/<doc_id>")
@login_required
def doc_detail(doc_id):
    doc = get_doc(doc_id)
    ev = None
    if doc["event_id"]:
        ev = db().execute("SELECT * FROM events WHERE id=?", (doc["event_id"],)).fetchone()
    return render_template("doc_detail.html", doc=doc, ev=ev, vurl=verify_url(doc["id"]))


@app.route("/dokumen/<doc_id>/unduh")
@login_required
def doc_download(doc_id):
    doc = get_doc(doc_id)
    base = safe_name(doc["judul"] or doc["original_name"] or doc["id"])
    prefix = "Sertifikat" if doc["kind"] == "sertifikat" else "Surat"
    return send_file(os.path.join(FILES_DIR, doc["filename"]), mimetype="application/pdf",
                     as_attachment=request.args.get("lihat") != "1",
                     download_name=f"{prefix} - {base} - {doc['id']}.pdf")


@app.route("/dokumen/<doc_id>/cabut", methods=["POST"])
@login_required
def doc_revoke(doc_id):
    doc = get_doc(doc_id)
    if request.form.get("undo") == "1":
        db().execute("UPDATE documents SET revoked=0, revoked_at=NULL, revoked_reason=NULL WHERE id=?", (doc["id"],))
        flash("Pencabutan dibatalkan; dokumen kembali sah.", "ok")
    else:
        db().execute("UPDATE documents SET revoked=1, revoked_at=?, revoked_reason=? WHERE id=?",
                     (now().isoformat(), request.form.get("reason", "").strip(), doc["id"]))
        flash("Dokumen dicabut. Halaman verifikasi kini menampilkan status TIDAK BERLAKU.", "ok")
    db().commit()
    return redirect(url_for("doc_detail", doc_id=doc["id"]))


# ------------------------------------------------------------------ Acara / sertifikat
CFG_FIELDS = {k: type(v) for k, v in pdfsign.DEFAULT_CERT_CONFIG.items()}


def parse_cfg(form):
    cfg = {}
    for k, t in CFG_FIELDS.items():
        if t is bool:
            cfg[k] = form.get(k) == "1"
        elif t is str:
            cfg[k] = form.get(k) or pdfsign.DEFAULT_CERT_CONFIG[k]
        else:
            try:
                cfg[k] = float(form.get(k))
            except (TypeError, ValueError):
                cfg[k] = pdfsign.DEFAULT_CERT_CONFIG[k]
    return cfg


def event_cfg(ev):
    cfg = dict(pdfsign.DEFAULT_CERT_CONFIG)
    if ev and ev["config"]:
        cfg.update(json.loads(ev["config"]))
    return cfg


def save_template(file, event_id):
    name = file.filename.lower()
    if name.endswith(".pdf"):
        kind, ext = "pdf", "pdf"
    elif name.endswith((".png", ".jpg", ".jpeg")):
        kind, ext = "image", name.rsplit(".", 1)[1]
    else:
        raise ValueError("Template harus PDF, PNG, atau JPG.")
    fname = f"template_{event_id}_{int(time.time())}.{ext}"
    path = os.path.join(ASSET_DIR, fname)
    file.save(path)
    if kind == "pdf":
        PdfReader(path).pages[0]  # validasi
    else:
        from PIL import Image
        Image.open(path).verify()
    return kind, fname


@app.route("/acara")
@login_required
def events():
    rows = db().execute("""SELECT e.*, (SELECT COUNT(*) FROM documents d WHERE d.event_id=e.id) AS jumlah
                           FROM events e ORDER BY e.created_at DESC""").fetchall()
    return render_template("events.html", rows=rows)


@app.route("/acara/baru", methods=["GET", "POST"])
@app.route("/acara/<int:event_id>/ubah", methods=["GET", "POST"])
@login_required
def event_form(event_id=None):
    ev = None
    if event_id:
        ev = db().execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone() or abort(404)
    if request.method == "POST":
        nama = request.form.get("nama", "").strip()
        if not nama:
            flash("Nama acara wajib diisi.", "error")
            return redirect(request.url)
        fields = (nama, request.form.get("acara_text", "").strip(), request.form.get("tanggal_text", "").strip(),
                  request.form.get("nomor_format", "").strip(), json.dumps(parse_cfg(request.form)))
        d = db()
        if ev:
            d.execute("UPDATE events SET nama=?, acara_text=?, tanggal_text=?, nomor_format=?, config=? WHERE id=?",
                      fields + (ev["id"],))
            eid = ev["id"]
        else:
            cur = d.execute("INSERT INTO events(nama, acara_text, tanggal_text, nomor_format, config, created_at) VALUES (?,?,?,?,?,?)",
                            fields + (now().isoformat(),))
            eid = cur.lastrowid
        tpl = request.files.get("template")
        if request.form.get("use_default") == "1":
            d.execute("UPDATE events SET template_kind='default', template_file=NULL WHERE id=?", (eid,))
        elif tpl and tpl.filename:
            try:
                kind, fname = save_template(tpl, eid)
            except Exception as e:
                d.commit()
                flash(f"Template gagal dibaca: {e}", "error")
                return redirect(url_for("event_form", event_id=eid))
            d.execute("UPDATE events SET template_kind=?, template_file=? WHERE id=?", (kind, fname, eid))
        d.commit()
        flash("Data acara tersimpan.", "ok")
        return redirect(url_for("event_detail", event_id=eid))
    today = now()
    return render_template("event_form.html", ev=ev, cfg=event_cfg(ev),
                           default_tanggal=tanggal_id(today),
                           default_nomor=f"{{no}}/SERT/TMJ/{ROMAWI[today.month - 1]}/{today.year}")


@app.route("/acara/<int:event_id>")
@login_required
def event_detail(event_id):
    ev = db().execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone() or abort(404)
    docs = db().execute("SELECT * FROM documents WHERE event_id=? ORDER BY created_at, rowid", (event_id,)).fetchall()
    return render_template("event_detail.html", ev=ev, docs=docs)


def parse_participants(text, upload):
    rows = []
    if upload and upload.filename:
        name = upload.filename.lower()
        data = upload.read()
        if name.endswith((".xlsx", ".xlsm")):
            import openpyxl
            wb = openpyxl.load_workbook(io.BytesIO(data), read_only=True, data_only=True)
            ws = wb.active
            raw = [[("" if c is None else str(c)).strip() for c in r] for r in ws.iter_rows(values_only=True)]
        else:
            txt = data.decode("utf-8-sig", errors="replace")
            dialect = csv.Sniffer().sniff(txt[:2000], delimiters=",;\t") if txt.strip() else csv.excel
            raw = [[c.strip() for c in r] for r in csv.reader(io.StringIO(txt), dialect)]
        raw = [r for r in raw if any(r)]
        if raw and raw[0] and raw[0][0].lower() in ("nama", "name", "nama peserta", "nama lengkap"):
            raw = raw[1:]
        for r in raw:
            if r and r[0]:
                rows.append((r[0], r[1] if len(r) > 1 else ""))
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        sep = ";" if ";" in line else ("\t" if "\t" in line else "|" if "|" in line else None)
        if sep:
            a, b = line.split(sep, 1)
            rows.append((a.strip(), b.strip()))
        else:
            rows.append((line, ""))
    return rows


def render_cert_for(ev, doc_id, nama, ket, nomor, preview=False):
    s = get_settings()
    tpl_path = os.path.join(ASSET_DIR, ev["template_file"]) if ev["template_file"] else None
    return pdfsign.render_certificate(
        template_path=tpl_path, template_kind=ev["template_kind"] or "default", cfg=event_cfg(ev),
        recipient=nama, keterangan=ket, nomor=nomor, acara_text=ev["acara_text"],
        date_text=ev["tanggal_text"], org_name=s.get("org_name"), org_address=s.get("org_address"),
        city=s.get("city"), preview=preview, **block_kwargs(doc_id))


def next_number(ev):
    n = db().execute("SELECT COUNT(*) FROM documents WHERE event_id=?", (ev["id"],)).fetchone()[0]
    return n + 1


def format_nomor(ev, n):
    fmt = ev["nomor_format"] or ""
    if not fmt:
        return ""
    return fmt.replace("{no}", f"{n:03d}")


@app.route("/acara/<int:event_id>/pratinjau", methods=["POST"])
@login_required
def event_preview(event_id):
    ev = db().execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone() or abort(404)
    rows = parse_participants(request.form.get("peserta", ""), None)
    nama, ket = rows[0] if rows else ("Muhammad Fulan bin Fulan", "Juara 1 Lomba Adzan")
    out = render_cert_for(ev, "PRATINJAU", nama, ket, format_nomor(ev, next_number(ev)), preview=True)
    return send_file(io.BytesIO(out), mimetype="application/pdf", download_name="pratinjau-sertifikat.pdf")


@app.route("/acara/<int:event_id>/terbitkan", methods=["POST"])
@login_required
def event_issue(event_id):
    ev = db().execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone() or abort(404)
    if not require_ready():
        return redirect(url_for("settings_page"))
    try:
        rows = parse_participants(request.form.get("peserta", ""), request.files.get("file_peserta"))
    except Exception as e:
        flash(f"Daftar peserta tidak bisa dibaca: {e}", "error")
        return redirect(url_for("event_detail", event_id=event_id))
    if not rows:
        flash("Daftar peserta masih kosong.", "error")
        return redirect(url_for("event_detail", event_id=event_id))
    if len(rows) > MAX_BATCH:
        flash(f"Maksimal {MAX_BATCH} sertifikat sekali proses (batas waktu Cloudflare 100 detik). "
              "Bagi daftar menjadi beberapa kali terbit; nomor urut tetap bersambung.", "error")
        return redirect(url_for("event_detail", event_id=event_id))
    s = get_settings()
    d = db()
    n = next_number(ev)
    for nama, ket in rows:
        doc_id = new_doc_id()
        nomor = format_nomor(ev, n)
        out = render_cert_for(ev, doc_id, nama, ket, nomor)
        fname = f"{doc_id}.pdf"
        with open(os.path.join(FILES_DIR, fname), "wb") as fh:
            fh.write(out)
        d.execute("""INSERT INTO documents(id, kind, nomor, judul, keterangan, event_id, signer_name, signer_title,
                     filename, sha256, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                  (doc_id, "sertifikat", nomor, nama, ket, ev["id"], s.get("signer_name"), s.get("signer_title"),
                   fname, sha256(out), now().isoformat()))
        n += 1
    d.commit()
    flash(f"{len(rows)} sertifikat berhasil diterbitkan.", "ok")
    return redirect(url_for("event_detail", event_id=event_id))


def _event_docs(event_id, only_valid=True):
    sql = "SELECT * FROM documents WHERE event_id=?" + (" AND revoked=0" if only_valid else "")
    return db().execute(sql + " ORDER BY created_at, rowid", (event_id,)).fetchall()


@app.route("/acara/<int:event_id>/unduh.zip")
@login_required
def event_zip(event_id):
    ev = db().execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone() or abort(404)
    buf = io.BytesIO()
    used = set()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for doc in _event_docs(event_id):
            nm = f"{safe_name(doc['judul'])} - {doc['id']}.pdf"
            if nm in used:
                continue
            used.add(nm)
            z.write(os.path.join(FILES_DIR, doc["filename"]), nm)
    buf.seek(0)
    return send_file(buf, mimetype="application/zip", as_attachment=True,
                     download_name=f"Sertifikat - {safe_name(ev['nama'])}.zip")


@app.route("/acara/<int:event_id>/gabungan.pdf")
@login_required
def event_merged(event_id):
    ev = db().execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone() or abort(404)
    w = PdfWriter()
    for doc in _event_docs(event_id):
        w.append(os.path.join(FILES_DIR, doc["filename"]))
    buf = io.BytesIO()
    w.write(buf)
    buf.seek(0)
    return send_file(buf, mimetype="application/pdf", as_attachment=True,
                     download_name=f"Sertifikat gabungan - {safe_name(ev['nama'])}.pdf")


@app.route("/acara/<int:event_id>/rekap.csv")
@login_required
def event_csv(event_id):
    ev = db().execute("SELECT * FROM events WHERE id=?", (event_id,)).fetchone() or abort(404)
    out = io.StringIO()
    w = csv.writer(out, delimiter=";")
    w.writerow(["Nomor", "Nama", "Keterangan", "ID Dokumen", "Status", "Link Verifikasi"])
    for doc in _event_docs(event_id, only_valid=False):
        w.writerow([doc["nomor"], doc["judul"], doc["keterangan"], doc["id"],
                    "DICABUT" if doc["revoked"] else "SAH", verify_url(doc["id"])])
    return send_file(io.BytesIO(out.getvalue().encode("utf-8-sig")), mimetype="text/csv", as_attachment=True,
                     download_name=f"Rekap - {safe_name(ev['nama'])}.csv")


# ------------------------------------------------------------------ Verifikasi publik
@app.route("/v/<doc_id>", methods=["GET"])
def verify(doc_id):
    row = db().execute("SELECT * FROM documents WHERE id=?", (doc_id.upper().strip(),)).fetchone()
    ev = None
    if row and row["event_id"]:
        ev = db().execute("SELECT nama FROM events WHERE id=?", (row["event_id"],)).fetchone()
    return render_template("verify.html", doc=row, ev=ev, doc_id=doc_id, s=get_settings(), check=None)


@app.route("/v/<doc_id>", methods=["POST"])
def verify_upload(doc_id):
    row = db().execute("SELECT * FROM documents WHERE id=?", (doc_id.upper().strip(),)).fetchone()
    ev = None
    if row and row["event_id"]:
        ev = db().execute("SELECT nama FROM events WHERE id=?", (row["event_id"],)).fetchone()
    f = request.files.get("file")
    check = None
    if row and f and f.filename:
        check = "cocok" if sha256(f.read()) == row["sha256"] else "beda"
    return render_template("verify.html", doc=row, ev=ev, doc_id=doc_id, s=get_settings(), check=check)


@app.route("/verifikasi", methods=["GET"])
def verify_lookup():
    q = request.args.get("id", "").strip().upper()
    if q:
        if "/V/" in q:
            q = q.rsplit("/V/", 1)[1]
        return redirect(url_for("verify", doc_id=q))
    return render_template("verify_lookup.html", s=get_settings())


@app.route("/healthz")
def healthz():
    return "ok"


@app.errorhandler(404)
def not_found(_e):
    return render_template("error.html", code=404, msg="Halaman tidak ditemukan."), 404


@app.errorhandler(400)
def bad_request(e):
    return render_template("error.html", code=400, msg=getattr(e, "description", "Permintaan tidak valid.")), 400


@app.errorhandler(413)
def too_large(_e):
    return render_template("error.html", code=413, msg="File terlalu besar (maksimal 40 MB)."), 413


if __name__ == "__main__":
    app.run(debug=True, port=int(os.environ.get("PORT", 8000)))
