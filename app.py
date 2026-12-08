"""Aplikasi web POS Indomaret (Flask). Route = halaman UI (W1-W5/M1-M6) = use case (UC01-UC15).

Hak akses (RBAC): setiap route dilindungi @wajib(peran). Tidak login -> redirect ke W1;
peran salah -> 403. Rincian ada pada tabel "Matriks Hak Akses" di README.md.
"""
import os
import re
import secrets
from datetime import date
from functools import wraps

from flask import Flask, abort, flash, g, redirect, render_template, request, session, url_for
from markupsafe import Markup

import models as m


def create_app(db_path=None):
    if db_path:
        m.DB_PATH = db_path
    app = Flask(__name__)
    app.secret_key = os.environ.get("POS_SECRET", "dev-only-ganti-di-produksi")
    app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")
    m.init_db()

    # ---------------------------------------------------------------- util
    def db():
        if "con" not in g:
            g.con = m.get_db()
        return g.con

    @app.teardown_appcontext
    def tutup(_):
        con = g.pop("con", None)
        if con:
            con.close()

    def pengguna():
        if "u" not in g:
            g.u = m.Pengguna.dariId(db(), session["uid"]) if session.get("uid") else None
        return g.u

    def wajib(*peran):
        def deko(f):
            @wraps(f)
            def w(*a, **k):
                u = pengguna()
                if not u:
                    return redirect(url_for("login"))
                if u.role not in peran:
                    abort(403)
                return f(*a, **k)
            return w
        return deko

    @app.before_request
    def csrf():
        if request.method == "POST":
            t = session.get("csrf")
            if not t or not secrets.compare_digest(t, request.form.get("csrf", "")):
                abort(400)

    @app.context_processor
    def konteks():
        session.setdefault("csrf", secrets.token_hex(16))
        toko = m.Toko.aktif(db())
        return dict(user=pengguna(), toko=toko, csrf_input=lambda: Markup(f'<input type="hidden" name="csrf" value="{session["csrf"]}">'))

    @app.template_filter("rp")
    def rp(n):
        return "Rp{:,}".format(int(n or 0)).replace(",", ".")

    @app.errorhandler(400)
    @app.errorhandler(403)
    @app.errorhandler(404)
    def galat(e):
        info = {400: "Permintaan tidak valid (token keamanan salah/kedaluwarsa).", 403: "Anda tidak berhak mengakses halaman ini.",
                404: "Halaman tidak ditemukan."}
        return render_template("error.html", kode=e.code, pesan=info[e.code]), e.code

    def trx_aktif():
        """Draft transaksi milik kasir yang login; dibuat bila belum ada (Kasir.mulaiTransaksi)."""
        t = m.Transaksi.ambil(db(), session.get("trx", ""))
        if not t or t.status != "draft" or t.idKasir != pengguna().id:
            t = pengguna().mulaiTransaksi(db())
            session["trx"] = t.noTransaksi
        return t

    def galat_bisnis(f):
        @wraps(f)
        def w(*a, **k):
            try:
                return f(*a, **k)
            except m.PosError as e:
                flash(("!", str(e)))
                return redirect(url_for("transaksi"))
        return w

    # ---------------------------------------------------------------- W1 Login (UC01)
    @app.get("/")
    def beranda():
        u = pengguna()
        return redirect(url_for("transaksi" if u and u.role == "kasir" else "admin" if u else "login"))

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            u = m.Pengguna.login(db(), request.form.get("username"), request.form.get("password"))
            if u:
                session.clear()
                session.update(uid=u.id, csrf=secrets.token_hex(16))
                return redirect(url_for("beranda"))
            flash(("✖", "Username atau password salah."))
        return render_template("login.html")

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    # ---------------------------------------------------------------- W2 Transaksi (UC02-UC07), Kasir
    @app.get("/transaksi")
    @wajib("kasir")
    def transaksi():
        t = trx_aktif().hitungTotal(db())
        return render_template("transaksi.html", t=t, items=t.items(db()), member=t.member(db()), langkah=2 if t.items(db()) else 1,
                               manual=request.args.get("manual"))

    @app.post("/transaksi/scan")
    @wajib("kasir")
    def scan():  # UC02 Pindai Barang / UC04 Input Kode Manual -> UC03 Cari Data Produk
        kode = request.form.get("kode", "").strip()
        manual = request.form.get("manual") == "1"
        if manual:
            kode = re.sub(r"[\s\-]", "", kode)
        t = trx_aktif()
        p = m.Produk.cari(db(), kode)
        if not p:
            flash(("✖", f"Barcode “{kode}” tidak valid. Gunakan Kode manual."))
            return redirect(url_for("transaksi", manual=1))
        try:
            t.tambahItem(db(), p, 1)
        except m.StokTidakCukup as e:
            flash(("!", f"Stok tidak cukup: {e}"))
        return redirect(url_for("transaksi"))

    @app.post("/transaksi/item/<kode>/ubah")
    @wajib("kasir")
    @galat_bisnis
    def ubah_item(kode):
        try:
            n = int(request.form.get("jumlah", ""))
        except ValueError:
            raise m.PosError("Jumlah harus angka.")
        trx_aktif().ubahJumlah(db(), kode, n)
        return redirect(url_for("transaksi"))

    @app.post("/transaksi/item/<kode>/hapus")
    @wajib("kasir")
    def hapus_item(kode):
        trx_aktif().hapusItem(db(), kode)
        return redirect(url_for("transaksi"))

    @app.post("/transaksi/member")
    @wajib("kasir")
    @galat_bisnis
    def member():  # UC05
        t = trx_aktif()
        if request.form.get("aksi") == "lepas":
            t.lepasMember(db())
        else:
            t.inputMember(db(), request.form.get("no_member"))
        return redirect(url_for("transaksi"))

    @app.post("/transaksi/batal")
    @wajib("kasir")
    def batal():
        trx_aktif().batal(db())
        session.pop("trx", None)
        flash(("✓", "Transaksi dibatalkan."))
        return redirect(url_for("transaksi"))

    # ---------------------------------------------------------------- W3 Pembayaran (UC08-UC11) -> W4 Struk (UC12-13)
    @app.route("/pembayaran", methods=["GET", "POST"])
    @wajib("kasir")
    def pembayaran():
        t = trx_aktif().hitungTotal(db())  # total SELALU dihitung ulang di server, bukan dari form
        if not t.items(db()):
            flash(("!", "Belum ada barang pada transaksi."))
            return redirect(url_for("transaksi"))
        ctx = dict(t=t, items=t.items(db()), langkah=3, metode=request.values.get("metode", "tunai"), hasil=None, galat=None)
        if request.method == "GET":
            return render_template("pembayaran.html", **ctx)
        p = m.Pembayaran.bayar(ctx["metode"], t.totalBayar, uangDiterima=request.form.get("cepat") or request.form.get("uang_diterima"),
                               jenis=request.form.get("jenis"), refOtorisasi=request.form.get("ref"))
        if not p.prosesPembayaran():  # alt [gagal] -> kembali ke pesan 12 (revisi no. 5); stok tidak disentuh
            p.catat(db(), t.noTransaksi)
            ctx["hasil"] = p
            return render_template("pembayaran.html", **ctx)
        try:
            s = t.simpanTransaksi(db(), p)
        except m.StokTidakCukup as e:
            ctx["galat"] = f"Transaksi gagal disimpan, stok tidak berubah. {e}"
            return render_template("pembayaran.html", **ctx), 409
        except Exception:
            app.logger.exception("simpanTransaksi gagal")
            ctx["galat"] = "Transaksi gagal disimpan; stok tidak berubah. Coba lagi."
            return render_template("pembayaran.html", **ctx), 500
        session.pop("trx", None)
        return redirect(url_for("struk", no=s.noTransaksi))

    @app.get("/struk/<no>")
    @wajib("kasir", "admin")
    def struk(no):
        t = m.Transaksi.ambil(db(), no)
        s = m.Struk.ambil(db(), no)
        if not t or not s:
            abort(404)
        if pengguna().role == "kasir" and t.idKasir != pengguna().id:
            abort(403)  # kasir hanya boleh melihat struk transaksinya sendiri
        b = db().execute("SELECT * FROM pembayaran WHERE no_transaksi=? AND status='berhasil'", (no,)).fetchone()
        return render_template("struk.html", t=t, teks=s.cetakStruk(db()), b=b, langkah=4)

    @app.post("/transaksi/baru")
    @wajib("kasir")
    def transaksi_baru():
        session.pop("trx", None)
        return redirect(url_for("transaksi"))

    # ---------------------------------------------------------------- W5 Admin Toko (UC14-UC15 + Laporan), Admin
    ENTITAS = {"produk": ("kelolaProduk", "kode_barcode"), "promo": ("kelolaPromo", "id"), "member": ("kelolaMember", "no_member")}

    @app.get("/admin")
    @wajib("admin")
    def admin():
        tab = request.args.get("tab", "produk")
        c = db()
        ctx = dict(tab=tab, edit=None, today=date.today().isoformat())
        if tab in ("produk", "stok"):
            ctx["rows"] = c.execute("SELECT * FROM produk ORDER BY " + ("stok, nama_produk" if tab == "stok" else "nama_produk")).fetchall()
            if request.args.get("edit"):
                ctx["edit"] = c.execute("SELECT * FROM produk WHERE kode_barcode=?", (request.args["edit"],)).fetchone()
        elif tab == "promo":
            ctx["rows"] = c.execute("SELECT * FROM promo ORDER BY periode_selesai DESC").fetchall()
            if request.args.get("edit"):
                ctx["edit"] = c.execute("SELECT * FROM promo WHERE id=?", (request.args["edit"],)).fetchone()
        elif tab == "member":
            ctx["rows"] = c.execute("SELECT * FROM member ORDER BY no_member").fetchall()
            if request.args.get("edit"):
                ctx["edit"] = c.execute("SELECT * FROM member WHERE no_member=?", (request.args["edit"],)).fetchone()
        elif tab == "laporan":
            ctx["dari"], ctx["sampai"] = request.args.get("dari", ctx["today"]), request.args.get("sampai", ctx["today"])
            ctx["rows"], ctx["tot"] = pengguna().lihatLaporanPenjualan(c, ctx["dari"], ctx["sampai"])
        else:
            abort(404)
        ctx["menipis"] = m.STOK_MENIPIS
        return render_template("admin.html", **ctx)

    @app.post("/admin/<ent>/simpan")
    @wajib("admin")
    def admin_simpan(ent):
        if ent not in ENTITAS:
            abort(404)
        try:
            getattr(pengguna(), ENTITAS[ent][0])(db(), "simpan", **request.form.to_dict())
            flash(("✓", "Data disimpan."))
        except (m.PosError, ValueError) as e:
            flash(("✖", str(e)))
        return redirect(url_for("admin", tab=ent))

    @app.post("/admin/<ent>/<key>/hapus")
    @wajib("admin")
    def admin_hapus(ent, key):
        if ent not in ENTITAS:
            abort(404)
        try:
            getattr(pengguna(), ENTITAS[ent][0])(db(), "hapus", **{ENTITAS[ent][1]: key})
            flash(("✓", "Data dihapus."))
        except m.PosError as e:
            flash(("✖", str(e)))
        return redirect(url_for("admin", tab=ent))

    return app


if __name__ == "__main__":
    create_app().run(debug=False, port=5000)
