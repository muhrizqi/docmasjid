"""Mesin PDF: blok tanda tangan + QR verifikasi, penempelan ke surat, dan pembuatan sertifikat."""
import io
import os

from PIL import Image
from pypdf import PdfReader, PdfWriter
from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import Color, HexColor, white
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
pdfmetrics.registerFont(TTFont("DejaVuSerif", os.path.join(FONT_DIR, "DejaVuSerif.ttf")))
pdfmetrics.registerFont(TTFont("DejaVuSerif-Bold", os.path.join(FONT_DIR, "DejaVuSerif-Bold.ttf")))
pdfmetrics.registerFont(TTFont("DejaVuSans", os.path.join(FONT_DIR, "DejaVuSans.ttf")))

GREEN = HexColor("#0f5132")
GOLD = HexColor("#b8892b")
GREY = HexColor("#555555")

# Ukuran dasar blok tanda tangan (point) pada skala 1
BLOCK_W = 230
SIG_H = 62
TEXT_H = 30


def block_size(scale=1.0, show_name=True):
    return BLOCK_W * scale, (SIG_H + (TEXT_H if show_name else 0)) * scale


def _font(name, bold=False, serif=True):
    """Pakai font standar, kecuali teks memuat karakter di luar Latin-1."""
    try:
        (name or "").encode("latin-1")
        if serif:
            return "Times-Bold" if bold else "Times-Roman"
        return "Helvetica-Bold" if bold else "Helvetica"
    except UnicodeEncodeError:
        if serif:
            return "DejaVuSerif-Bold" if bold else "DejaVuSerif"
        return "DejaVuSans"


def clean_signature_image(raw_bytes, remove_white=True, max_w=1200):
    """Rapikan foto/scan tanda tangan: buang latar putih, potong tepi kosong, kecilkan."""
    img = Image.open(io.BytesIO(raw_bytes)).convert("RGBA")
    if img.width > max_w:
        ratio = max_w / img.width
        img = img.resize((max_w, int(img.height * ratio)), Image.LANCZOS)
    if remove_white:
        px = img.load()
        for y in range(img.height):
            for x in range(img.width):
                r, g, b, a = px[x, y]
                lum = (r * 299 + g * 587 + b * 114) / 1000
                if lum > 200:
                    px[x, y] = (r, g, b, 0)
                elif lum > 150:
                    px[x, y] = (r, g, b, int(a * (200 - lum) / 50))
    bbox = img.getbbox()
    if bbox:
        pad = 6
        bbox = (max(bbox[0] - pad, 0), max(bbox[1] - pad, 0),
                min(bbox[2] + pad, img.width), min(bbox[3] + pad, img.height))
        img = img.crop(bbox)
    out = io.BytesIO()
    img.save(out, "PNG")
    return out.getvalue()


def draw_qr(c, data, x, y, size):
    w = QrCodeWidget(data)
    w.barLevel = "M"
    b = w.getBounds()
    bw, bh = b[2] - b[0], b[3] - b[1]
    d = Drawing(size, size, transform=[size / bw, 0, 0, size / bh, 0, 0])
    d.add(w)
    renderPDF.draw(d, c, x, y)


def _fit_image(path, box_w, box_h):
    img = ImageReader(path)
    iw, ih = img.getSize()
    r = min(box_w / iw, box_h / ih)
    return img, iw * r, ih * r


def draw_signature_block(c, x, y_top, *, verify_url, doc_id, signer_name, signer_title,
                         signature_path, stamp_path=None, scale=1.0, show_name=True,
                         center_text=True):
    """Gambar blok [QR | tanda tangan (+stempel)] dengan nama & jabatan di bawahnya.
    (x, y_top) = pojok kiri-atas blok dalam koordinat PDF (point)."""
    s = scale
    bw, bh = block_size(s, show_name)
    y0 = y_top - bh  # dasar blok

    # QR verifikasi
    qr = 50 * s
    qr_y = y_top - qr - 2 * s
    draw_qr(c, verify_url, x, qr_y, qr)
    c.setFillColor(GREY)
    c.setFont("Helvetica", 4.6 * s)
    c.drawCentredString(x + qr / 2, qr_y - 4.5 * s, "Pindai untuk verifikasi")
    c.setFont("Courier", 4.6 * s)
    c.drawCentredString(x + qr / 2, qr_y - 9.5 * s, doc_id)

    # Area tanda tangan
    sx = x + qr + 8 * s
    sw = bw - qr - 8 * s
    sig_box_h = SIG_H * s
    sig_bottom = y_top - sig_box_h
    if stamp_path and os.path.exists(stamp_path):
        st, stw, sth = _fit_image(stamp_path, 62 * s, 62 * s)
        c.saveState()
        c.drawImage(st, sx + 2 * s, sig_bottom + (sig_box_h - sth) / 2, stw, sth, mask="auto")
        c.restoreState()
    if signature_path and os.path.exists(signature_path):
        img, iw, ih = _fit_image(signature_path, sw - 4 * s, sig_box_h - 2 * s)
        c.drawImage(img, sx + (sw - iw) / 2, sig_bottom + (sig_box_h - ih) / 2, iw, ih, mask="auto")

    if show_name:
        cx = sx + sw / 2
        fn = _font(signer_name, bold=True)
        size = 10 * s
        while pdfmetrics.stringWidth(signer_name, fn, size) > sw and size > 6 * s:
            size -= 0.5
        c.setFillColor(HexColor("#111111"))
        c.setFont(fn, size)
        ny = sig_bottom - 11 * s
        c.drawCentredString(cx, ny, signer_name)
        tw = pdfmetrics.stringWidth(signer_name, fn, size)
        c.setLineWidth(0.6 * s)
        c.setStrokeColor(HexColor("#111111"))
        c.line(cx - tw / 2, ny - 2 * s, cx + tw / 2, ny - 2 * s)
        ft = _font(signer_title)
        c.setFont(ft, 8.5 * s)
        c.drawCentredString(cx, ny - 11 * s, signer_title)
    return bw, bh


def _overlay_for_page(page_w, page_h, draw_fn):
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(page_w, page_h))
    draw_fn(c)
    c.showPage()
    c.save()
    buf.seek(0)
    return PdfReader(buf).pages[0]


def sign_pdf(src_bytes, *, page_index, x_pct, y_pct, scale, show_name, preview=False, **block_kw):
    """Tempel blok tanda tangan ke halaman PDF. x_pct/y_pct = posisi pojok kiri-atas blok,
    dalam persen lebar/tinggi halaman yang terlihat, diukur dari kiri-atas."""
    reader = PdfReader(io.BytesIO(src_bytes))
    if reader.is_encrypted:
        raise ValueError("PDF terkunci/terenkripsi. Buka kuncinya dulu sebelum ditandatangani.")
    n = len(reader.pages)
    if page_index < 0:
        page_index = n + page_index
    if not 0 <= page_index < n:
        raise ValueError(f"Halaman tidak ada (dokumen hanya {n} halaman).")

    writer = PdfWriter()
    writer.append(reader)
    page = writer.pages[page_index]
    # Normalisasi rotasi agar koordinat sesuai tampilan
    if page.rotation:
        page.transfer_rotation_to_content()
    box = page.mediabox
    llx, lly = float(box.left), float(box.bottom)
    pw, ph = float(box.width), float(box.height)

    def draw(c):
        c.translate(llx, lly)
        bx = pw * x_pct / 100.0
        by_top = ph - ph * y_pct / 100.0
        draw_signature_block(c, bx, by_top, scale=scale, show_name=show_name, **block_kw)
        if preview:
            _preview_mark(c, pw, ph)

    overlay = _overlay_for_page(llx + pw, lly + ph, draw)
    page.merge_page(overlay)
    writer.add_metadata({"/DocumentID": block_kw.get("doc_id", ""),
                         "/VerifyURL": block_kw.get("verify_url", "")})
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def _preview_mark(c, pw, ph):
    c.saveState()
    c.setFillColor(Color(0.85, 0.1, 0.1, alpha=0.18))
    c.setFont("Helvetica-Bold", min(pw, ph) / 7)
    c.translate(pw / 2, ph / 2)
    c.rotate(30)
    c.drawCentredString(0, 0, "PRATINJAU")
    c.restoreState()


# ---------------------------------------------------------------- Sertifikat

DEFAULT_CERT_CONFIG = {
    "nomor_y": 30.5,       # % dari atas
    "nomor_size": 11,
    "name_y": 47,
    "name_size": 34,
    "ket_y": 57,
    "ket_size": 15,
    "acara_y": 63.5,
    "acara_size": 12,
    "show_acara": True,
    "sig_x": 55,           # % kiri blok
    "sig_y": 71,           # % atas blok
    "sig_scale": 1.0,
    "text_color": "#0f5132",
    "date_line": True,
}


def _draw_default_background(c, pw, ph, org_name, org_address):
    # Latar lembut
    c.setFillColor(HexColor("#fbf8f0"))
    c.rect(0, 0, pw, ph, stroke=0, fill=1)
    # Bingkai ganda
    c.setStrokeColor(GREEN)
    c.setLineWidth(6)
    c.rect(22, 22, pw - 44, ph - 44)
    c.setStrokeColor(GOLD)
    c.setLineWidth(1.5)
    c.rect(34, 34, pw - 68, ph - 68)
    # Ornamen sudut
    for (cx, cy, sx, sy) in [(34, 34, 1, 1), (pw - 34, 34, -1, 1), (34, ph - 34, 1, -1), (pw - 34, ph - 34, -1, -1)]:
        c.setFillColor(GOLD)
        p = c.beginPath()
        p.moveTo(cx, cy)
        p.lineTo(cx + 46 * sx, cy)
        p.lineTo(cx, cy + 46 * sy)
        p.close()
        c.drawPath(p, stroke=0, fill=1)
    # Kepala
    c.setFillColor(GREEN)
    c.setFont(_font(org_name, bold=True, serif=False), 15)
    c.drawCentredString(pw / 2, ph - 78, (org_name or "").upper())
    if org_address:
        c.setFillColor(GREY)
        c.setFont(_font(org_address, serif=False), 9)
        c.drawCentredString(pw / 2, ph - 92, org_address)
    c.setStrokeColor(GOLD)
    c.setLineWidth(1)
    c.line(pw / 2 - 140, ph - 100, pw / 2 + 140, ph - 100)
    # Judul
    c.setFillColor(GREEN)
    c.setFont("Times-Bold", 44)
    c.drawCentredString(pw / 2, ph - 150, "SERTIFIKAT")
    c.setFillColor(GREY)
    c.setFont("Times-Italic", 14)
    c.drawCentredString(pw / 2, ph * (1 - 0.40), "Diberikan kepada:")


def _fit_center(c, text, font, size, y, pw, max_ratio=0.8, min_size=8):
    while pdfmetrics.stringWidth(text, font, size) > pw * max_ratio and size > min_size:
        size -= 0.5
    c.setFont(font, size)
    c.drawCentredString(pw / 2, y, text)
    return size


def _wrap_center(c, text, font, size, y, pw, max_ratio=0.78, leading=1.25):
    words = text.split()
    lines, cur = [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if pdfmetrics.stringWidth(t, font, size) <= pw * max_ratio:
            cur = t
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    c.setFont(font, size)
    for i, ln in enumerate(lines):
        c.drawCentredString(pw / 2, y - i * size * leading, ln)


def render_certificate(*, template_path, template_kind, cfg, recipient, keterangan, nomor,
                       acara_text, date_text, org_name, org_address, city, preview=False,
                       **block_kw):
    """Hasilkan satu halaman sertifikat (bytes PDF)."""
    conf = dict(DEFAULT_CERT_CONFIG)
    conf.update(cfg or {})
    bg_page = None
    if template_kind == "pdf" and template_path:
        bg_page = PdfReader(template_path).pages[0]
        if bg_page.rotation:
            bg_page.transfer_rotation_to_content()
        pw, ph = float(bg_page.mediabox.width), float(bg_page.mediabox.height)
    else:
        pw, ph = landscape(A4)
        if template_kind == "image" and template_path:
            iw, ih = Image.open(template_path).size
            if ih > iw:  # potret
                pw, ph = A4

    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(pw, ph))
    if template_kind == "image" and template_path:
        c.drawImage(ImageReader(template_path), 0, 0, pw, ph)
    elif not template_kind or template_kind == "default":
        _draw_default_background(c, pw, ph, org_name, org_address)

    color = HexColor(conf.get("text_color") or "#0f5132")
    Y = lambda pct: ph - ph * float(pct) / 100.0

    if nomor:
        c.setFillColor(GREY)
        c.setFont(_font(nomor, serif=False), float(conf["nomor_size"]))
        c.drawCentredString(pw / 2, Y(conf["nomor_y"]), f"Nomor: {nomor}")

    c.setFillColor(color)
    _fit_center(c, recipient, _font(recipient, bold=True), float(conf["name_size"]), Y(conf["name_y"]), pw)
    # garis bawah nama
    if not template_kind or template_kind == "default":
        c.setStrokeColor(GOLD)
        c.setLineWidth(0.8)
        c.line(pw / 2 - 200, Y(conf["name_y"]) - 9, pw / 2 + 200, Y(conf["name_y"]) - 9)

    if keterangan:
        c.setFillColor(HexColor("#222222"))
        _fit_center(c, keterangan, _font(keterangan, bold=True), float(conf["ket_size"]), Y(conf["ket_y"]), pw)

    if conf.get("show_acara") and acara_text:
        c.setFillColor(HexColor("#333333"))
        _wrap_center(c, acara_text, _font(acara_text), float(conf["acara_size"]), Y(conf["acara_y"]), pw)

    scale = float(conf["sig_scale"])
    bx = pw * float(conf["sig_x"]) / 100.0
    by_top = Y(conf["sig_y"])
    if conf.get("date_line") and date_text:
        line = f"{city}, {date_text}" if city else date_text
        c.setFillColor(HexColor("#222222"))
        c.setFont(_font(line), 10 * scale)
        bw, _ = block_size(scale)
        sig_cx = bx + 58 * scale + (bw - 58 * scale) / 2
        c.drawCentredString(sig_cx, by_top + 4 * scale, line)
    draw_signature_block(c, bx, by_top, scale=scale, show_name=True, **block_kw)
    if preview:
        _preview_mark(c, pw, ph)
    c.showPage()
    c.save()

    if bg_page is not None:
        writer = PdfWriter()
        writer.add_page(bg_page)
        page = writer.pages[0]
        buf.seek(0)
        ov = PdfReader(buf).pages[0]
        llx, lly = float(page.mediabox.left), float(page.mediabox.bottom)
        if llx or lly:
            from pypdf import Transformation
            page.merge_transformed_page(ov, Transformation().translate(llx, lly))
        else:
            page.merge_page(ov)
        writer.add_metadata({"/DocumentID": block_kw.get("doc_id", "")})
        out = io.BytesIO()
        writer.write(out)
        return out.getvalue()
    return buf.getvalue()
