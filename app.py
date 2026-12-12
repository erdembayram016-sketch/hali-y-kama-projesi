import os
import sqlite3
import struct
import zlib
from functools import wraps
from flask import Flask, render_template, request, redirect, url_for, jsonify, Response, session

app = Flask(__name__)


BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, "ayka_hali.db")

app.secret_key = os.environ.get("SECRET_KEY", "ornek_gelistirme_anahtari")

KULLANICILAR = {
    "admin": {"sifre": "1234", "rol": "Yönetici", "ad": "Demo Yönetici"},
    "personel": {"sifre": "1234", "rol": "Personel", "ad": "Demo Personel"}
}
def get_db_connection():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn

def veritabani_hazirla():
    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS musteriler (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            musteri_ad TEXT NOT NULL,
            telefon TEXT NOT NULL UNIQUE,
            adres TEXT NOT NULL,
            kayit_tarihi DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    cursor.execute("""
        CREATE TABLE IF NOT EXISTS siparisler (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            hali_kodu TEXT DEFAULT NULL,
            musteri_ad TEXT NOT NULL,
            telefon TEXT NOT NULL,
            adres TEXT NOT NULL,
            hali_adedi INTEGER DEFAULT 1,
            toplam_m2 REAL DEFAULT 0.00,
            toplam_tutar REAL DEFAULT 0.00,
            notlar TEXT,
            durum TEXT DEFAULT 'Alınacak',
            teslim_tarihi DATETIME NULL DEFAULT NULL,
            olusturma_tarihi DATETIME DEFAULT CURRENT_TIMESTAMP,
            silindi INTEGER NOT NULL DEFAULT 0,
            arsiv_sayac INTEGER NOT NULL DEFAULT 0
        )
    """)

    conn.commit()
    cursor.close()
    conn.close()

veritabani_hazirla()

def giris_gerekli(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if "kullanici" not in session:
            if request.path.startswith("/api/"):
                return jsonify({"hata": "Oturum kapalı"}), 401
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated_function

def sonraki_etiket_kodu(cursor):
    cursor.execute("SELECT hali_kodu FROM siparisler WHERE arsiv_sayac = 0 AND hali_kodu LIKE 'AYK-%'")
    en_buyuk = 1000
    for row in cursor.fetchall():
        kod = row["hali_kodu"] or ""
        parca = kod.replace("AYK-", "").strip()
        if parca.isdigit():
            en_buyuk = max(en_buyuk, int(parca))
    return f"AYK-{en_buyuk + 1}"

def make_ayka_png(size):
    border = max(4, size // 8)
    rows = []
    for y in range(size):
        row = bytearray([0])
        for x in range(size):
            if border <= x < size - border and border <= y < size - border:
                row.extend((13, 148, 136))
            else:
                row.extend((15, 41, 66))
        rows.append(bytes(row))
    raw_data = b"".join(rows)

    def chunk(tag, data):
        return struct.pack("!I", len(data)) + tag + data + struct.pack("!I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack("!IIBBBBB", size, size, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw_data)) + chunk(b"IEND", b"")

@app.route("/icon-<int:size>.png")
def app_icon(size):
    return Response(make_ayka_png(size), mimetype="image/png")

@app.route("/login", methods=["GET", "POST"])
def login():
    if "kullanici" in session:
        return redirect(url_for("index"))

    hata = None
    if request.method == "POST":
        k_adi = request.form.get("kullanici_adi", "").strip().lower()
        sifre = request.form.get("sifre", "").strip()
        hesap = KULLANICILAR.get(k_adi)

        if hesap and hesap["sifre"] == sifre:
            session["kullanici"] = k_adi
            session["rol"] = hesap["rol"]
            session["ad"] = hesap["ad"]
            return redirect(url_for("index"))
        hata = "Kullanıcı adı veya şifre hatalı!"

    return render_template("login.html", hata=hata)

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

@app.route("/")
@giris_gerekli
def index():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("""
        SELECT * FROM siparisler
        WHERE silindi = 0
          AND (
              durum != 'Teslim Edildi'
              OR teslim_tarihi IS NULL
              OR teslim_tarihi >= datetime('now', 'localtime', '-1 day')
          )
        ORDER BY CASE durum
                    WHEN 'Alınacak' THEN 1
                    WHEN 'Alındı' THEN 2
                    WHEN 'Teslim Edildi' THEN 3
                    ELSE 4
                 END,
                 id DESC
    """)
    siparisler = [dict(row) for row in cursor.fetchall()]
    varsayilan_kod = sonraki_etiket_kodu(cursor)

    cursor.close()
    conn.close()

    ozet = {
        "alinacak": sum(1 for s in siparisler if s["durum"] == "Alınacak"),
        "alindi": sum(1 for s in siparisler if s["durum"] == "Alındı"),
        "teslim": sum(1 for s in siparisler if s["durum"] == "Teslim Edildi"),
        "toplam_m2": sum(float(s["toplam_m2"] or 0) for s in siparisler),
        "toplam_tutar": sum(float(s["toplam_tutar"] or 0) for s in siparisler),
    }
    sifirlandi = request.args.get("sifirlandi") == "1"
    return render_template(
        "index.html",
        siparisler=siparisler,
        ozet=ozet,
        varsayilan_kod=varsayilan_kod,
        sifirlandi=sifirlandi,
        kullanici_ad=session.get("ad"),
        kullanici_rol=session.get("rol")
    )

@app.route("/siparis-ekle", methods=["POST"])
@giris_gerekli
def siparis_ekle():
    hali_kodu = request.form.get("hali_kodu", "").strip().upper()
    musteri_ad = request.form.get("musteri_ad", "").strip()
    telefon = request.form.get("telefon", "").strip()
    adres = request.form.get("adres", "").strip()
    hali_adedi = request.form.get("hali_adedi") or 1
    toplam_m2 = request.form.get("toplam_m2") or 0
    toplam_tutar = request.form.get("toplam_tutar") or 0
    notlar = request.form.get("notlar", "").strip()

    temiz_tel = "".join(ch for ch in telefon if ch.isdigit()) or telefon

    conn = get_db_connection()
    cursor = conn.cursor()

    cursor.execute("SELECT id FROM siparisler WHERE arsiv_sayac = 0 AND hali_kodu = ?", (hali_kodu,))
    if not hali_kodu or cursor.fetchone():
        hali_kodu = sonraki_etiket_kodu(cursor)

    cursor.execute("""
        INSERT INTO musteriler (musteri_ad, telefon, adres)
        VALUES (?, ?, ?)
        ON CONFLICT(telefon) DO UPDATE SET
            musteri_ad = excluded.musteri_ad,
            adres = excluded.adres
    """, (musteri_ad, temiz_tel, adres))

    cursor.execute("""
        INSERT INTO siparisler (hali_kodu, musteri_ad, telefon, adres, hali_adedi, toplam_m2, toplam_tutar, notlar)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
    """, (hali_kodu, musteri_ad, temiz_tel, adres, hali_adedi, toplam_m2, toplam_tutar, notlar))

    conn.commit()
    cursor.close()
    conn.close()
    return redirect(url_for("index"))

@app.route("/siparis-guncelle/<int:siparis_id>", methods=["POST"])
@giris_gerekli
def siparis_guncelle(siparis_id):
    durum = request.form.get("durum")
    toplam_m2 = request.form.get("toplam_m2") or 0
    toplam_tutar = request.form.get("toplam_tutar") or 0

    conn = get_db_connection()
    cursor = conn.cursor()
    if durum == "Teslim Edildi":
        cursor.execute("""
            UPDATE siparisler
            SET durum = ?, toplam_m2 = ?, toplam_tutar = ?,
                teslim_tarihi = COALESCE(teslim_tarihi, datetime('now', 'localtime'))
            WHERE id = ?
        """, (durum, toplam_m2, toplam_tutar, siparis_id))
    else:
        cursor.execute("""
            UPDATE siparisler
            SET durum = ?, toplam_m2 = ?, toplam_tutar = ?,
                teslim_tarihi = NULL
            WHERE id = ?
        """, (durum, toplam_m2, toplam_tutar, siparis_id))
    conn.commit()
    cursor.close()
    conn.close()
    return redirect(url_for("index"))

@app.route("/siparis-duzenle/<int:siparis_id>", methods=["POST"])
@giris_gerekli
def siparis_duzenle(siparis_id):
    hali_kodu = request.form.get("hali_kodu", "").strip().upper()
    musteri_ad = request.form.get("musteri_ad", "").strip()
    telefon = request.form.get("telefon", "").strip()
    adres = request.form.get("adres", "").strip()
    hali_adedi = request.form.get("hali_adedi") or 1
    notlar = request.form.get("notlar", "").strip()
    toplam_m2 = request.form.get("toplam_m2") or 0
    toplam_tutar = request.form.get("toplam_tutar") or 0
    durum = request.form.get("durum")

    conn = get_db_connection()
    cursor = conn.cursor()
    if durum == "Teslim Edildi":
        cursor.execute("""
            UPDATE siparisler
            SET hali_kodu = ?, musteri_ad = ?, telefon = ?, adres = ?, hali_adedi = ?,
                notlar = ?, toplam_m2 = ?, toplam_tutar = ?, durum = ?,
                teslim_tarihi = COALESCE(teslim_tarihi, datetime('now', 'localtime'))
            WHERE id = ?
        """, (hali_kodu, musteri_ad, telefon, adres, hali_adedi, notlar, toplam_m2, toplam_tutar, durum, siparis_id))
    else:
        cursor.execute("""
            UPDATE siparisler
            SET hali_kodu = ?, musteri_ad = ?, telefon = ?, adres = ?, hali_adedi = ?,
                notlar = ?, toplam_m2 = ?, toplam_tutar = ?, durum = ?,
                teslim_tarihi = NULL
            WHERE id = ?
        """, (hali_kodu, musteri_ad, telefon, adres, hali_adedi, notlar, toplam_m2, toplam_tutar, durum, siparis_id))
    conn.commit()
    cursor.close()
    conn.close()
    return redirect(url_for("index"))

@app.route("/siparis-sil/<int:siparis_id>", methods=["POST"])
@giris_gerekli
def siparis_sil(siparis_id):
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("UPDATE siparisler SET silindi = 1 WHERE id = ?", (siparis_id,))
    conn.commit()
    cursor.close()
    conn.close()
    return redirect(url_for("index"))

@app.route("/etiket-sifirla", methods=["POST"])
@giris_gerekli
def etiket_sifirla():
    if session.get("rol") != "Yönetici":
        return redirect(url_for("index"))

    onay = request.form.get("onay_metni", "").strip().upper()
    if onay != "SIFIRLA":
        return redirect(url_for("index"))

    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM siparisler WHERE silindi = 1")
    cursor.execute("UPDATE siparisler SET arsiv_sayac = 1")
    conn.commit()
    cursor.close()
    conn.close()
    return redirect(url_for("index", sifirlandi=1))

@app.route("/api/musteri-ara")
@giris_gerekli
def api_musteri_ara():
    q = request.args.get("q", "").strip()
    if len(q) < 2:
        return jsonify([])

    rakamlar = "".join(ch for ch in q if ch.isdigit())
    conn = get_db_connection()
    cursor = conn.cursor()

    if rakamlar and len(rakamlar) == len(q.replace(" ", "").replace("-", "")):
        cursor.execute("""
            SELECT id, musteri_ad, telefon, adres
            FROM musteriler
            WHERE telefon LIKE ?
            ORDER BY id DESC
            LIMIT 6
        """, (f"%{rakamlar}%",))
    else:
        cursor.execute("""
            SELECT id, musteri_ad, telefon, adres
            FROM musteriler
            WHERE musteri_ad LIKE ? OR telefon LIKE ?
            ORDER BY id DESC
            LIMIT 6
        """, (f"%{q}%", f"%{q}%"))

    sonuclar = [dict(row) for row in cursor.fetchall()]
    cursor.close()
    conn.close()
    return jsonify(sonuclar)

@app.route("/api/son-durum")
@giris_gerekli
def api_son_durum():
    conn = get_db_connection()
    cursor = conn.cursor()
    cursor.execute("SELECT MAX(id) AS son_id, COUNT(*) AS toplam FROM siparisler WHERE silindi = 0")
    veri = dict(cursor.fetchone())
    cursor.close()
    conn.close()
    return jsonify({
        "son_id": veri["son_id"] or 0,
        "toplam": veri["toplam"] or 0
    })

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=True)