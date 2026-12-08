"""Uji end-to-end + hak akses. Jalankan:  python -m unittest discover -s tests -v
Setiap test diberi tag ke Use Case / Sequence / revisi UML agar hasil uji dapat ditelusuri ke desain."""
import os, re, sys, tempfile, unittest
from unittest import mock
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import models as m
from app import create_app

AQUA, MIE, SUSU, ROTI, HABIS = "8990000000011", "8990000000028", "8990000000035", "8990000000042", "8990000000066"


class Dasar(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.app = create_app(os.path.join(self.tmp, "t.db"))
        self.c = self.app.test_client()

    def token(self):
        return re.search(r'name="csrf" value="(\w+)"', self.c.get("/login").get_data(as_text=True) if False else
                         self.c.get("/transaksi" if self._u == "kasir" else "/admin", follow_redirects=True).get_data(as_text=True)).group(1)

    def masuk(self, u, p):
        self._u = "kasir" if u.startswith("kasir") else "admin"
        self.c.get("/login")
        with self.c.session_transaction() as s:
            tok = s.setdefault("csrf", "tok0")
        r = self.c.post("/login", data={"username": u, "password": p, "csrf": tok})
        with self.c.session_transaction() as s:
            self.tok = s["csrf"]
        return r

    def post(self, url, **d):
        return self.c.post(url, data={"csrf": self.tok, **d}, follow_redirects=True)

    def stok(self, kode):
        return m.get_db().execute("SELECT stok FROM produk WHERE kode_barcode=?", (kode,)).fetchone()[0]

    def isi_keranjang(self):  # 2 air + 4 mi + 3 susu = Rp40.000 (data contoh laporan 4.3)
        for kode, n in [(AQUA, 2), (MIE, 4), (SUSU, 3)]:
            for _ in range(n):
                self.post("/transaksi/scan", kode=kode)


class TestAkses(Dasar):  # Hak akses / RBAC
    def test_belum_login_diarahkan_ke_login(self):
        for url in ("/transaksi", "/pembayaran", "/admin"):
            r = self.c.get(url)
            self.assertEqual((r.status_code, r.location), (302, "/login"), url)

    def test_login_salah(self):  # UC01
        self.assertIn("Username atau password salah", self.masuk("kasir1", "salah").get_data(as_text=True))

    def test_kasir_tidak_boleh_admin(self):  # UC14-15 hanya Admin
        self.masuk("kasir1", "kasir123")
        for url in ("/admin", "/admin?tab=laporan"):
            self.assertEqual(self.c.get(url).status_code, 403)
        self.assertEqual(self.post("/admin/produk/simpan", kode_barcode="X1X", nama_produk="x", harga=1, stok=1).status_code, 403)

    def test_admin_tidak_boleh_transaksi(self):  # UC02-13 hanya Kasir
        self.masuk("admin", "admin123")
        for url in ("/transaksi", "/pembayaran"):
            self.assertEqual(self.c.get(url).status_code, 403)
        self.assertEqual(self.post("/transaksi/scan", kode=AQUA).status_code, 403)

    def test_csrf_wajib(self):
        self.masuk("kasir1", "kasir123")
        self.assertEqual(self.c.post("/transaksi/scan", data={"kode": AQUA}).status_code, 400)

    def test_kasir_tak_bisa_lihat_struk_kasir_lain(self):
        self.masuk("kasir1", "kasir123"); self.isi_keranjang()
        self.post("/pembayaran", metode="tunai", uang_diterima=50000)
        no = m.get_db().execute("SELECT no_transaksi FROM transaksi").fetchone()[0]
        self.assertEqual(self.c.get(f"/struk/{no}").status_code, 200)
        self.c.post("/logout", data={"csrf": self.tok}); self.masuk("kasir2", "kasir123")
        self.assertEqual(self.c.get(f"/struk/{no}").status_code, 403)


class TestAlurTransaksi(Dasar):
    def test_alur_tunai_end_to_end(self):  # UC01-UC13, Sequence 2-18
        self.masuk("kasir1", "kasir123")
        self.isi_keranjang()
        self.post("/transaksi/member", no_member="m-0001")  # UC05, tidak peka huruf besar/kecil
        html = self.c.get("/transaksi").get_data(as_text=True)
        self.assertIn("Rp40.000", html); self.assertIn("Rp38.000", html)  # UC06-07 diskon member 5%
        r = self.post("/pembayaran", metode="tunai", uang_diterima=50000)  # UC09
        self.assertIn("Kembalian Rp12.000", r.get_data(as_text=True))
        self.assertIn("TOTAL", r.get_data(as_text=True))                  # UC13 struk
        self.assertEqual((self.stok(AQUA), self.stok(MIE), self.stok(SUSU)), (118, 196, 57))  # UC12
        con = m.get_db()
        self.assertEqual(con.execute("SELECT poin FROM member WHERE no_member='M-0001'").fetchone()[0], 123)  # +3 poin
        self.assertEqual(con.execute("SELECT status,total_bayar FROM transaksi").fetchone()[:], ("selesai", 38000))

    def test_tanpa_member_tidak_ada_diskon(self):
        self.masuk("kasir1", "kasir123"); self.isi_keranjang()
        self.assertIn("Rp40.000", self.c.get("/transaksi").get_data(as_text=True))
        self.assertEqual(m.get_db().execute("SELECT total_bayar FROM transaksi").fetchone()[0], 40000)

    def test_promo_kedaluwarsa_tidak_berlaku(self):  # periode Promo
        self.masuk("kasir1", "kasir123"); self.post("/transaksi/scan", kode=AQUA)
        self.assertEqual(m.get_db().execute("SELECT total_diskon FROM transaksi").fetchone()[0], 0)

    def test_uang_kurang_ditolak_dan_stok_tetap(self):
        self.masuk("kasir1", "kasir123"); self.isi_keranjang()
        r = self.post("/pembayaran", metode="tunai", uang_diterima=1000)
        self.assertIn("DITOLAK", r.get_data(as_text=True)); self.assertEqual(self.stok(AQUA), 120)

    def test_nontunai_ditolak_lalu_ulangi_berhasil(self):  # revisi no. 5 (alt gagal -> kembali ke pesan 12)
        self.masuk("kasir1", "kasir123"); self.isi_keranjang()
        r = self.post("/pembayaran", metode="nontunai", jenis="QRIS", ref="TOLAK123")
        self.assertIn("Otorisasi ditolak", r.get_data(as_text=True)); self.assertEqual(self.stok(MIE), 200)
        r = self.post("/pembayaran", metode="nontunai", jenis="QRIS", ref="QR123456")
        self.assertIn("QRIS ref QR123456", r.get_data(as_text=True)); self.assertEqual(self.stok(MIE), 196)
        n = m.get_db().execute("SELECT status FROM pembayaran ORDER BY id").fetchall()
        self.assertEqual([x[0] for x in n], ["gagal", "berhasil"])

    def test_stok_habis_dan_melebihi_stok(self):  # revisi no. 2 "Stok cukup?"
        self.masuk("kasir1", "kasir123")
        self.assertIn("Stok tidak cukup", self.post("/transaksi/scan", kode=HABIS).get_data(as_text=True))
        for _ in range(7):
            self.post("/transaksi/scan", kode=ROTI)  # stok roti 6
        qty = m.get_db().execute("SELECT jumlah FROM detail_transaksi").fetchone()[0]
        self.assertEqual(qty, 6)

    def test_barcode_tidak_valid_lalu_kode_manual(self):  # UC04 extend
        self.masuk("kasir1", "kasir123")
        self.assertIn("tidak valid", self.post("/transaksi/scan", kode="000").get_data(as_text=True))
        self.post("/transaksi/scan", kode="8990 0000-00011", manual="1")
        self.assertEqual(m.get_db().execute("SELECT kode_barcode FROM detail_transaksi").fetchone()[0], AQUA)

    def test_ubah_dan_hapus_item(self):  # revisi no. 8
        self.masuk("kasir1", "kasir123"); self.post("/transaksi/scan", kode=AQUA)
        self.post(f"/transaksi/item/{AQUA}/ubah", jumlah=5)
        self.assertEqual(m.get_db().execute("SELECT jumlah FROM detail_transaksi").fetchone()[0], 5)
        self.post(f"/transaksi/item/{AQUA}/hapus")
        self.assertIsNone(m.get_db().execute("SELECT 1 FROM detail_transaksi").fetchone())

    def test_penyimpanan_atomik_bila_gagal(self):  # revisi no. 3: simpan gagal -> stok tidak berubah
        self.masuk("kasir1", "kasir123"); self.isi_keranjang()
        with mock.patch.object(m.Struk, "buat", side_effect=RuntimeError("disk penuh")):
            r = self.post("/pembayaran", metode="tunai", uang_diterima=50000)
        self.assertIn("stok tidak berubah", r.get_data(as_text=True))
        con = m.get_db()
        self.assertEqual((self.stok(AQUA), self.stok(MIE), self.stok(SUSU)), (120, 200, 60))
        self.assertEqual(con.execute("SELECT status FROM transaksi").fetchone()[0], "draft")
        self.assertEqual(con.execute("SELECT COUNT(*) FROM pembayaran").fetchone()[0], 0)

    def test_stok_direbut_kasir_lain_saat_bayar(self):  # cek ulang stok di dalam transaksi DB
        self.masuk("kasir1", "kasir123"); self.isi_keranjang()
        con = m.get_db(); con.execute("UPDATE produk SET stok=1 WHERE kode_barcode=?", (AQUA,)); con.close()
        r = self.post("/pembayaran", metode="tunai", uang_diterima=50000)
        self.assertIn("stok tidak berubah", r.get_data(as_text=True)); self.assertEqual(self.stok(MIE), 200)

    def test_batal_transaksi(self):
        self.masuk("kasir1", "kasir123"); self.post("/transaksi/scan", kode=AQUA); self.post("/transaksi/batal")
        self.assertEqual(m.get_db().execute("SELECT status FROM transaksi ORDER BY no_transaksi").fetchone()[0], "batal")
        self.assertEqual(self.stok(AQUA), 120)


class TestAdmin(Dasar):
    def test_crud_produk_validasi_dan_laporan(self):  # UC14, UC15, Laporan
        self.masuk("admin", "admin123")
        self.post("/admin/produk/simpan", kode_barcode="8990000000099", nama_produk="Kopi", harga=2500, stok=30, kategori="Minuman")
        self.assertIn("Kopi", self.c.get("/admin?tab=produk").get_data(as_text=True))
        self.assertIn("Harga tidak boleh", self.post("/admin/produk/simpan", kode_barcode="ABC", nama_produk="x", harga=-1, stok=1).get_data(as_text=True))
        self.post("/admin/promo/simpan", nama_promo="Hemat", jenis="nominal", nilai=1000, periode_mulai="2026-01-01", periode_selesai="2026-12-31")
        self.assertIn("Periode tidak valid", self.post("/admin/promo/simpan", nama_promo="x", jenis="persen", nilai=5, periode_mulai="2026-02-01", periode_selesai="2026-01-01").get_data(as_text=True))
        self.post("/admin/member/simpan", no_member="m-9", nama="Dewi", poin=0)
        self.assertIn("M-9", self.c.get("/admin?tab=member").get_data(as_text=True))
        self.assertIn("MENIPIS", self.c.get("/admin?tab=stok").get_data(as_text=True)); 
        self.assertIn("HABIS", self.c.get("/admin?tab=stok").get_data(as_text=True))
        self.post("/admin/produk/8990000000099/hapus")
        self.assertNotIn("Kopi", self.c.get("/admin?tab=produk").get_data(as_text=True))

    def test_laporan_memuat_transaksi_kasir(self):
        self.masuk("kasir1", "kasir123"); self.isi_keranjang(); self.post("/pembayaran", metode="tunai", uang_diterima=50000)
        self.c.post("/logout", data={"csrf": self.tok}); self.masuk("admin", "admin123")
        h = self.c.get("/admin?tab=laporan").get_data(as_text=True)
        self.assertIn("TRX-", h); self.assertIn("Rp40.000", h)
        self.assertIn("(1 transaksi)", h)

    def test_produk_bertransaksi_tidak_bisa_dihapus(self):
        self.masuk("kasir1", "kasir123"); self.isi_keranjang(); self.post("/pembayaran", metode="tunai", uang_diterima=50000)
        self.c.post("/logout", data={"csrf": self.tok}); self.masuk("admin", "admin123")
        self.assertIn("sudah dipakai transaksi", self.post(f"/admin/produk/{AQUA}/hapus").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
