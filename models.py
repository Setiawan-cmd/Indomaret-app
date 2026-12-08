"""Model domain + persistensi SQLite untuk Sistem POS Indomaret.

Nama kelas, atribut, dan method mengikuti Class Diagram laporan Tugas 3 (setelah revisi no. 6
"samakan nama mengikuti gambar"), sengaja memakai camelCase agar mudah ditelusuri ke diagram.
Setiap kelas/method diberi tag  [CD:...] (Class Diagram), [SD:n] (pesan Sequence Diagram) dan
[UC..] (Use Case) -- lihat README.md bagian Matriks Keterlacakan.
"""
import os
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime

from werkzeug.security import check_password_hash, generate_password_hash

DB_PATH = os.environ.get("POS_DB", os.path.join(os.path.dirname(os.path.abspath(__file__)), "pos.db"))
STOK_MENIPIS = 10      # batas "stok menipis" pada tab Stok (W5/M6)
POIN_PER = 10_000      # 1 poin untuk setiap Rp10.000 totalBayar (UC06)


class PosError(Exception):
    """Kesalahan aturan bisnis yang aman ditampilkan ke pengguna."""


class StokTidakCukup(PosError):
    pass


def get_db():
    con = sqlite3.connect(DB_PATH, isolation_level=None)  # transaksi dikendalikan manual (atomik)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    return con


@contextmanager
def atomik(con):
    """Semua-atau-tidak-sama-sekali. Dasar revisi UML no. 3 (simpan + kurangi stok atomik)."""
    con.execute("BEGIN IMMEDIATE")
    try:
        yield
    except BaseException:
        con.execute("ROLLBACK")
        raise
    else:
        con.execute("COMMIT")


SCHEMA = """
CREATE TABLE IF NOT EXISTS toko(id INTEGER PRIMARY KEY, nama_cabang TEXT NOT NULL, alamat TEXT);
CREATE TABLE IF NOT EXISTS pengguna(
  id INTEGER PRIMARY KEY, username TEXT UNIQUE NOT NULL, password_hash TEXT NOT NULL,
  role TEXT NOT NULL CHECK(role IN('kasir','admin')), nama TEXT NOT NULL, no_kasa TEXT);
CREATE TABLE IF NOT EXISTS produk(
  kode_barcode TEXT PRIMARY KEY, nama_produk TEXT NOT NULL,
  harga INTEGER NOT NULL CHECK(harga>=0), stok INTEGER NOT NULL CHECK(stok>=0), kategori TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS promo(
  id INTEGER PRIMARY KEY, nama_promo TEXT NOT NULL, jenis TEXT NOT NULL CHECK(jenis IN('persen','nominal')),
  nilai INTEGER NOT NULL CHECK(nilai>0), periode_mulai TEXT NOT NULL, periode_selesai TEXT NOT NULL,
  khusus_member INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS member(
  no_member TEXT PRIMARY KEY, nama TEXT NOT NULL, poin INTEGER NOT NULL DEFAULT 0 CHECK(poin>=0));
CREATE TABLE IF NOT EXISTS transaksi(
  no_transaksi TEXT PRIMARY KEY, id_kasir INTEGER NOT NULL REFERENCES pengguna(id),
  no_member TEXT REFERENCES member(no_member), status TEXT NOT NULL DEFAULT 'draft'
    CHECK(status IN('draft','selesai','batal')),
  total_belanja INTEGER NOT NULL DEFAULT 0, total_diskon INTEGER NOT NULL DEFAULT 0,
  total_bayar INTEGER NOT NULL DEFAULT 0, nama_promo TEXT, poin_didapat INTEGER NOT NULL DEFAULT 0,
  waktu TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS detail_transaksi(
  id INTEGER PRIMARY KEY, no_transaksi TEXT NOT NULL REFERENCES transaksi(no_transaksi),
  kode_barcode TEXT NOT NULL REFERENCES produk(kode_barcode), jumlah INTEGER NOT NULL CHECK(jumlah>0),
  harga_satuan INTEGER NOT NULL, UNIQUE(no_transaksi, kode_barcode));
CREATE TABLE IF NOT EXISTS pembayaran(
  id INTEGER PRIMARY KEY, no_transaksi TEXT NOT NULL REFERENCES transaksi(no_transaksi),
  tipe TEXT NOT NULL CHECK(tipe IN('tunai','nontunai')), jumlah_bayar INTEGER NOT NULL,
  status TEXT NOT NULL CHECK(status IN('berhasil','gagal')), uang_diterima INTEGER, kembalian INTEGER,
  jenis TEXT, ref_otorisasi TEXT, waktu TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS struk(
  no_struk TEXT PRIMARY KEY, no_transaksi TEXT UNIQUE NOT NULL REFERENCES transaksi(no_transaksi),
  waktu_cetak TEXT NOT NULL);
"""


def init_db(seed=True):
    con = get_db()
    con.executescript(SCHEMA)
    if seed and not con.execute("SELECT 1 FROM pengguna").fetchone():
        _seed(con)
    con.close()


def _seed(con):
    con.execute("INSERT INTO toko(nama_cabang,alamat) VALUES('Indomaret Cakranegara','Jl. Contoh No. 1, Mataram')")
    for u, p, r, n, k in [("admin", "admin123", "admin", "Admin Toko", None),
                          ("kasir1", "kasir123", "kasir", "Rina (Kasir)", "01"),
                          ("kasir2", "kasir123", "kasir", "Budi (Kasir)", "02")]:
        con.execute("INSERT INTO pengguna(username,password_hash,role,nama,no_kasa) VALUES(?,?,?,?,?)",
                    (u, generate_password_hash(p), r, n, k))
    con.executemany("INSERT INTO produk VALUES(?,?,?,?,?)", [  # data contoh (barcode fiktif)
        ("8990000000011", "Air Mineral 600ml", 4000, 120, "Minuman"),
        ("8990000000028", "Mi Goreng", 3500, 200, "Makanan"),
        ("8990000000035", "Susu UHT 250ml", 6000, 60, "Minuman"),
        ("8990000000042", "Roti Tawar", 15000, 6, "Makanan"),
        ("8990000000059", "Teh Botol 350ml", 5000, 48, "Minuman"),
        ("8990000000066", "Permen Mint", 2000, 0, "Snack"),
    ])
    con.execute("INSERT INTO member VALUES('M-0001','Siti Aminah',120)")
    con.execute("INSERT INTO member VALUES('M-0002','Lalu Ahmad',15)")
    con.execute("INSERT INTO promo(nama_promo,jenis,nilai,periode_mulai,periode_selesai,khusus_member) "
                "VALUES('Diskon Member 5%','persen',5,'2026-01-01','2030-12-31',1)")
    con.execute("INSERT INTO promo(nama_promo,jenis,nilai,periode_mulai,periode_selesai,khusus_member) "
                "VALUES('Promo Akhir Tahun 2025','nominal',5000,'2025-12-01','2025-12-31',0)")


def _int(nilai, nama, minimum=0):
    try:
        n = int(str(nilai).strip())
    except (TypeError, ValueError):
        raise PosError(f"{nama} harus berupa angka bulat.")
    if n < minimum:
        raise PosError(f"{nama} tidak boleh kurang dari {minimum}.")
    return n


# --------------------------------------------------------------------------- Toko / Pengguna / Kasir / Admin
class Toko:  # [CD usulan: Toko/Cabang, revisi no. 7] -> nama cabang pada header
    @staticmethod
    def aktif(con):
        return con.execute("SELECT * FROM toko LIMIT 1").fetchone()


class Pengguna:  # [CD: Pengguna(username, password)] [UC01]
    role = None

    def __init__(self, row):
        self.id, self.username, self.nama, self.noKasa = row["id"], row["username"], row["nama"], row["no_kasa"]

    @staticmethod
    def _bangun(row):
        return (Kasir if row["role"] == "kasir" else Admin)(row) if row else None

    @staticmethod
    def login(con, username, password):  # [SD login] [UC01]
        row = con.execute("SELECT * FROM pengguna WHERE username=?", ((username or "").strip(),)).fetchone()
        if row and check_password_hash(row["password_hash"], password or ""):
            return Pengguna._bangun(row)
        return None  # pesan sama untuk username/password salah (tidak membocorkan akun)

    @staticmethod
    def dariId(con, uid):
        return Pengguna._bangun(con.execute("SELECT * FROM pengguna WHERE id=?", (uid,)).fetchone())


class Kasir(Pengguna):  # [CD: Kasir(noKasa) + mulaiTransaksi()]
    role = "kasir"

    def mulaiTransaksi(self, con):  # [UC02 awal alur] [W2]
        return Transaksi.baru(con, self)


class Admin(Pengguna):  # [CD: Admin kelolaProduk(), kelolaPromo(), kelolaMember()] [UC14-15]
    role = "admin"

    def kelolaProduk(self, con, aksi, **d):  # [UC14]
        return Produk.simpan(con, d) if aksi == "simpan" else Produk.hapus(con, d["kode_barcode"])

    def kelolaPromo(self, con, aksi, **d):  # [UC15]
        return Promo.simpan(con, d) if aksi == "simpan" else Promo.hapus(con, d["id"])

    def kelolaMember(self, con, aksi, **d):  # [UC15]; ada di diagram, tidak di gambar kelas (lihat 5.3)
        return Member.simpan(con, d) if aksi == "simpan" else Member.hapus(con, d["no_member"])

    def lihatLaporanPenjualan(self, con, dari, sampai):  # [UC baru: Lihat Laporan Penjualan, revisi no. 7]
        rows = con.execute(
            "SELECT t.*, p.nama AS kasir, (SELECT tipe||COALESCE(' '||jenis,'') FROM pembayaran b "
            "WHERE b.no_transaksi=t.no_transaksi AND b.status='berhasil') AS metode "
            "FROM transaksi t JOIN pengguna p ON p.id=t.id_kasir "
            "WHERE t.status='selesai' AND date(t.waktu) BETWEEN ? AND ? ORDER BY t.waktu DESC", (dari, sampai)).fetchall()
        return rows, {k: sum(r[k] for r in rows) for k in ("total_belanja", "total_diskon", "total_bayar")}


# --------------------------------------------------------------------------- Produk / Promo / Member
class Produk:  # [CD: Produk(kodeBarcode, namaProduk, harga, stok, kategori)]
    def __init__(self, row):
        self.kodeBarcode, self.namaProduk, self.harga = row["kode_barcode"], row["nama_produk"], row["harga"]
        self.stok, self.kategori = row["stok"], row["kategori"]

    @staticmethod
    def cari(con, kode):  # [SD:3 cariProduk] [UC03]
        row = con.execute("SELECT * FROM produk WHERE kode_barcode=?", (kode,)).fetchone()
        return Produk(row) if row else None

    def cekStok(self, jumlah):  # [SD alt "Stok cukup?", revisi no. 2]
        return self.stok >= jumlah

    def kurangiStok(self, con, jumlah):  # [SD:17 kurangiStok] -- UPDATE bersyarat: stok tak bisa negatif
        cur = con.execute("UPDATE produk SET stok=stok-? WHERE kode_barcode=? AND stok>=?",
                          (jumlah, self.kodeBarcode, jumlah))
        if cur.rowcount != 1:
            raise StokTidakCukup(f"Stok {self.namaProduk} tidak mencukupi.")

    @staticmethod
    def simpan(con, d):  # [UC14]
        kode, nama = (d.get("kode_barcode") or "").strip(), (d.get("nama_produk") or "").strip()
        if not re.fullmatch(r"[0-9A-Za-z\-]{3,30}", kode):
            raise PosError("Kode barcode 3-30 karakter (huruf/angka/-).")
        if not nama:
            raise PosError("Nama produk wajib diisi.")
        vals = (nama, _int(d.get("harga"), "Harga"), _int(d.get("stok"), "Stok"), (d.get("kategori") or "Umum").strip())
        con.execute("INSERT INTO produk(kode_barcode,nama_produk,harga,stok,kategori) VALUES(?,?,?,?,?) "
                    "ON CONFLICT(kode_barcode) DO UPDATE SET nama_produk=excluded.nama_produk, harga=excluded.harga, "
                    "stok=excluded.stok, kategori=excluded.kategori", (kode,) + vals)

    @staticmethod
    def hapus(con, kode):
        try:
            con.execute("DELETE FROM produk WHERE kode_barcode=?", (kode,))
        except sqlite3.IntegrityError:
            raise PosError("Produk sudah dipakai transaksi; ubah stok menjadi 0 sebagai gantinya.")


class Promo:  # [CD: Promo(namaPromo, jenis, nilai, periode, khususMember)]
    def __init__(self, row):
        self.id, self.namaPromo, self.jenis, self.nilai = row["id"], row["nama_promo"], row["jenis"], row["nilai"]

    def hitungDiskon(self, total):
        d = total * self.nilai // 100 if self.jenis == "persen" else self.nilai
        return min(d, total)

    @staticmethod
    def berlaku(con, hari, adalahMember):  # [UC06]
        rows = con.execute("SELECT * FROM promo WHERE periode_mulai<=? AND periode_selesai>=? "
                           "AND (khusus_member=0 OR ?=1)", (hari, hari, int(adalahMember))).fetchall()
        return [Promo(r) for r in rows]

    @staticmethod
    def simpan(con, d):  # [UC15]
        nama = (d.get("nama_promo") or "").strip()
        jenis = d.get("jenis")
        nilai = _int(d.get("nilai"), "Nilai", 1)
        if not nama or jenis not in ("persen", "nominal"):
            raise PosError("Nama promo dan jenis (persen/nominal) wajib diisi.")
        if jenis == "persen" and nilai > 100:
            raise PosError("Promo persen maksimal 100.")
        mulai, selesai = d.get("periode_mulai"), d.get("periode_selesai")
        try:
            ok = date.fromisoformat(mulai) <= date.fromisoformat(selesai)
        except (TypeError, ValueError):
            ok = False
        if not ok:
            raise PosError("Periode tidak valid (mulai harus <= selesai, format YYYY-MM-DD).")
        khusus = 1 if d.get("khusus_member") else 0
        if d.get("id"):
            con.execute("UPDATE promo SET nama_promo=?,jenis=?,nilai=?,periode_mulai=?,periode_selesai=?,khusus_member=? "
                        "WHERE id=?", (nama, jenis, nilai, mulai, selesai, khusus, int(d["id"])))
        else:
            con.execute("INSERT INTO promo(nama_promo,jenis,nilai,periode_mulai,periode_selesai,khusus_member) "
                        "VALUES(?,?,?,?,?,?)", (nama, jenis, nilai, mulai, selesai, khusus))

    @staticmethod
    def hapus(con, pid):
        con.execute("DELETE FROM promo WHERE id=?", (int(pid),))


class Member:  # [CD: Member(noMember, nama, poin)]
    def __init__(self, row):
        self.noMember, self.nama, self.poin = row["no_member"], row["nama"], row["poin"]

    @staticmethod
    def cek(con, no):  # [SD:7-8 cekMember] [UC05]
        row = con.execute("SELECT * FROM member WHERE no_member=?", ((no or "").strip().upper(),)).fetchone()
        return Member(row) if row else None

    @staticmethod
    def simpan(con, d):  # [UC15]
        no, nama = (d.get("no_member") or "").strip().upper(), (d.get("nama") or "").strip()
        if not no or not nama:
            raise PosError("No. member dan nama wajib diisi.")
        con.execute("INSERT INTO member(no_member,nama,poin) VALUES(?,?,?) "
                    "ON CONFLICT(no_member) DO UPDATE SET nama=excluded.nama, poin=excluded.poin", (no, nama, _int(d.get("poin", 0), "Poin")))

    @staticmethod
    def hapus(con, no):
        try:
            con.execute("DELETE FROM member WHERE no_member=?", (no,))
        except sqlite3.IntegrityError:
            raise PosError("Member sudah punya riwayat transaksi, tidak dapat dihapus.")


# --------------------------------------------------------------------------- Transaksi / DetailTransaksi
@dataclass
class DetailTransaksi:  # [CD: DetailTransaksi(jumlah, hargaSatuan, subtotal)]
    kodeBarcode: str
    namaProduk: str
    jumlah: int
    hargaSatuan: int
    stok: int

    @property
    def subtotal(self):
        return self.jumlah * self.hargaSatuan

    def ubahJumlah(self, con, no_transaksi, jumlah):  # [revisi no. 8, opsional]
        con.execute("UPDATE detail_transaksi SET jumlah=? WHERE no_transaksi=? AND kode_barcode=?",
                    (jumlah, no_transaksi, self.kodeBarcode))


class Transaksi:  # [CD: Transaksi(noTransaksi, totalBelanja, totalDiskon, totalBayar)]
    def __init__(self, row):
        self.noTransaksi, self.idKasir, self.noMember = row["no_transaksi"], row["id_kasir"], row["no_member"]
        self.status, self.totalBelanja, self.totalDiskon = row["status"], row["total_belanja"], row["total_diskon"]
        self.totalBayar, self.namaPromo, self.poinDidapat = row["total_bayar"], row["nama_promo"], row["poin_didapat"]
        self.waktu = row["waktu"]

    @staticmethod
    def baru(con, kasir):
        now = datetime.now()
        n = con.execute("SELECT COUNT(*) FROM transaksi WHERE substr(no_transaksi,5,8)=?",
                        (now.strftime("%Y%m%d"),)).fetchone()[0] + 1
        no = f"TRX-{now:%Y%m%d}-{n:04d}"
        con.execute("INSERT INTO transaksi(no_transaksi,id_kasir,waktu) VALUES(?,?,?)",
                    (no, kasir.id, now.isoformat(timespec="seconds")))
        return Transaksi.ambil(con, no)

    @staticmethod
    def ambil(con, no):
        row = con.execute("SELECT * FROM transaksi WHERE no_transaksi=?", (no,)).fetchone()
        return Transaksi(row) if row else None

    def items(self, con):
        rows = con.execute("SELECT d.kode_barcode,p.nama_produk,d.jumlah,d.harga_satuan,p.stok FROM detail_transaksi d "
                           "JOIN produk p USING(kode_barcode) WHERE d.no_transaksi=? ORDER BY d.id", (self.noTransaksi,))
        return [DetailTransaksi(*r) for r in rows]

    def member(self, con):
        return Member.cek(con, self.noMember) if self.noMember else None

    def _harusDraft(self):
        if self.status != "draft":
            raise PosError("Transaksi sudah selesai/dibatalkan.")

    def tambahItem(self, con, produk, jumlah=1):  # [SD:2-5 scanBarcode -> cariProduk -> tampilkanItem] [UC02-03]
        self._harusDraft()
        ada = con.execute("SELECT jumlah FROM detail_transaksi WHERE no_transaksi=? AND kode_barcode=?",
                          (self.noTransaksi, produk.kodeBarcode)).fetchone()
        baru = (ada["jumlah"] if ada else 0) + jumlah
        if not produk.cekStok(baru):  # keputusan "Stok cukup?" (revisi no. 2) -- hitung termasuk isi keranjang
            raise StokTidakCukup(f"Stok {produk.namaProduk} tersisa {produk.stok}.")
        if ada:
            con.execute("UPDATE detail_transaksi SET jumlah=? WHERE no_transaksi=? AND kode_barcode=?",
                        (baru, self.noTransaksi, produk.kodeBarcode))
        else:  # harga disalin saat scan: perubahan harga kemudian tidak mengubah transaksi berjalan
            con.execute("INSERT INTO detail_transaksi(no_transaksi,kode_barcode,jumlah,harga_satuan) VALUES(?,?,?,?)",
                        (self.noTransaksi, produk.kodeBarcode, jumlah, produk.harga))

    def ubahJumlah(self, con, kode, jumlah):  # [revisi no. 8]
        self._harusDraft()
        if jumlah <= 0:
            return self.hapusItem(con, kode)
        d = next((i for i in self.items(con) if i.kodeBarcode == kode), None)
        if not d:
            raise PosError("Item tidak ditemukan.")
        if jumlah > d.stok:
            raise StokTidakCukup(f"Stok {d.namaProduk} tersisa {d.stok}.")
        d.ubahJumlah(con, self.noTransaksi, jumlah)

    def hapusItem(self, con, kode):  # [revisi no. 8]
        self._harusDraft()
        con.execute("DELETE FROM detail_transaksi WHERE no_transaksi=? AND kode_barcode=?", (self.noTransaksi, kode))

    def inputMember(self, con, noMember):  # [SD:6-8 inputMember -> cekMember] [UC05]; opsional
        self._harusDraft()
        m = Member.cek(con, noMember)
        if not m:
            raise PosError("Nomor member tidak ditemukan.")
        con.execute("UPDATE transaksi SET no_member=? WHERE no_transaksi=?", (m.noMember, self.noTransaksi))

    def lepasMember(self, con):
        self._harusDraft()
        con.execute("UPDATE transaksi SET no_member=NULL WHERE no_transaksi=?", (self.noTransaksi,))

    def hitungTotal(self, con):  # [SD:9-10 hitungTotal] [UC06-07] -- selalu dihitung ulang di server
        self._harusDraft()
        belanja = sum(i.subtotal for i in self.items(con))
        calon = Promo.berlaku(con, date.today().isoformat(), bool(self.noMember))
        terbaik = max(calon, key=lambda p: p.hitungDiskon(belanja), default=None)  # satu promo terbaik, tidak ditumpuk
        diskon = terbaik.hitungDiskon(belanja) if terbaik else 0
        con.execute("UPDATE transaksi SET total_belanja=?,total_diskon=?,total_bayar=?,nama_promo=? WHERE no_transaksi=?",
                    (belanja, diskon, belanja - diskon, terbaik.namaPromo if diskon else None, self.noTransaksi))
        self.__dict__.update(Transaksi.ambil(con, self.noTransaksi).__dict__)
        return self

    def batal(self, con):  # tombol Batal (garis putus-putus) pada W2/W3
        self._harusDraft()
        con.execute("UPDATE transaksi SET status='batal' WHERE no_transaksi=?", (self.noTransaksi,))

    def simpanTransaksi(self, con, pembayaran):  # [SD:16-17 simpanTransaksi, kurangiStok] [UC12] -- ATOMIK
        if pembayaran.status != "berhasil":
            raise PosError("Pembayaran belum berhasil.")
        with atomik(con):
            fresh = Transaksi.ambil(con, self.noTransaksi)
            fresh._harusDraft()
            items = fresh.items(con)
            if not items:
                raise PosError("Keranjang kosong.")
            for i in items:  # cek ulang stok di dalam transaksi DB (kasir lain mungkin menjual lebih dulu)
                Produk(con.execute("SELECT * FROM produk WHERE kode_barcode=?", (i.kodeBarcode,)).fetchone()) \
                    .kurangiStok(con, i.jumlah)
            poin = fresh.totalBayar // POIN_PER if fresh.noMember else 0
            if poin:
                con.execute("UPDATE member SET poin=poin+? WHERE no_member=?", (poin, fresh.noMember))
            pembayaran.catat(con, fresh.noTransaksi)
            con.execute("UPDATE transaksi SET status='selesai',poin_didapat=? WHERE no_transaksi=?",
                        (poin, fresh.noTransaksi))
            return Struk.buat(con, fresh.noTransaksi)


# --------------------------------------------------------------------------- Pembayaran (Tunai / Nontunai)
class PenyediaPembayaran:  # aktor eksternal [UC11] -- SIMULASI untuk keperluan tugas
    @staticmethod
    def otorisasi(jenis, ref, jumlah):  # [SD:14 otorisasi]
        ref = (ref or "").strip().upper()
        return bool(re.fullmatch(r"[A-Z0-9]{6,20}", ref)) and not ref.startswith("TOLAK") and jumlah > 0


class Pembayaran:  # [CD: Pembayaran(jumlahBayar, status)] -- kelas induk
    tipe = None

    def __init__(self, jumlahBayar):
        self.jumlahBayar, self.status, self.pesan = jumlahBayar, "menunggu", ""
        self.uangDiterima = self.kembalian = self.jenis = self.refOtorisasi = None

    @staticmethod
    def bayar(metode, jumlah, **kw):  # [SD:12 bayar(metode, jumlah)]
        if metode == "tunai":
            return Tunai(jumlah, kw.get("uangDiterima"))
        if metode == "nontunai":
            return Nontunai(jumlah, kw.get("jenis"), kw.get("refOtorisasi"))
        raise PosError("Metode pembayaran tidak dikenal.")

    def prosesPembayaran(self):  # [SD:13]
        raise NotImplementedError

    def catat(self, con, no_transaksi):
        con.execute("INSERT INTO pembayaran(no_transaksi,tipe,jumlah_bayar,status,uang_diterima,kembalian,jenis,"
                    "ref_otorisasi,waktu) VALUES(?,?,?,?,?,?,?,?,?)",
                    (no_transaksi, self.tipe, self.jumlahBayar, self.status, self.uangDiterima, self.kembalian,
                     self.jenis, self.refOtorisasi, datetime.now().isoformat(timespec="seconds")))


class Tunai(Pembayaran):  # [CD: Tunai(uangDiterima, kembalian)] [UC09]
    tipe = "tunai"

    def __init__(self, jumlahBayar, uangDiterima):
        super().__init__(jumlahBayar)
        try:
            self.uangDiterima = int(str(uangDiterima).strip())
        except (TypeError, ValueError):
            self.uangDiterima = None

    def prosesPembayaran(self):
        if self.uangDiterima is None or self.uangDiterima < self.jumlahBayar:
            self.status, self.pesan = "gagal", "Uang diterima kurang dari total bayar."
        else:
            self.status, self.kembalian = "berhasil", self.uangDiterima - self.jumlahBayar
        return self.status == "berhasil"


class Nontunai(Pembayaran):  # [CD: Nontunai(jenis, refOtorisasi)] [UC10-11]
    tipe = "nontunai"

    def __init__(self, jumlahBayar, jenis, refOtorisasi):
        super().__init__(jumlahBayar)
        self.jenis, self.refOtorisasi = (jenis if jenis in ("QRIS", "Debit") else None), (refOtorisasi or "").strip().upper()

    def prosesPembayaran(self):
        if not self.jenis:
            self.status, self.pesan = "gagal", "Pilih jenis nontunai (QRIS/Debit)."
        elif PenyediaPembayaran.otorisasi(self.jenis, self.refOtorisasi, self.jumlahBayar):  # [SD:14-15]
            self.status = "berhasil"
        else:
            self.status, self.pesan = "gagal", "Otorisasi ditolak penyedia pembayaran."
        return self.status == "berhasil"


# --------------------------------------------------------------------------- Struk
class Struk:  # [CD: Struk(noStruk, waktuCetak)] [UC13]
    def __init__(self, row):
        self.noStruk, self.noTransaksi, self.waktuCetak = row["no_struk"], row["no_transaksi"], row["waktu_cetak"]

    @staticmethod
    def buat(con, no_transaksi):
        no_struk = "STR-" + no_transaksi[4:]
        con.execute("INSERT INTO struk VALUES(?,?,?)", (no_struk, no_transaksi, datetime.now().isoformat(timespec="seconds")))
        return Struk.ambil(con, no_transaksi)

    @staticmethod
    def ambil(con, no_transaksi):
        row = con.execute("SELECT * FROM struk WHERE no_transaksi=?", (no_transaksi,)).fetchone()
        return Struk(row) if row else None

    def cetakStruk(self, con):  # [SD:18 cetakStruk] -> teks struk 34 kolom
        t = Transaksi.ambil(con, self.noTransaksi)
        toko = con.execute("SELECT * FROM toko LIMIT 1").fetchone()
        kasir = Pengguna.dariId(con, t.idKasir)
        rp = lambda n: "Rp{:,}".format(n).replace(",", ".")
        w = 34
        L = ["INDOMARET".center(w), toko["nama_cabang"].center(w), "-" * w,
             f"No   : {self.noStruk}", f"Waktu: {self.waktuCetak.replace('T', ' ')}",
             f"Kasir: {kasir.nama} / Kasa {kasir.noKasa}", "-" * w]
        for i in t.items(con):
            L += [i.namaProduk, f"  {i.jumlah} x {rp(i.hargaSatuan)}".ljust(w - 12) + rp(i.subtotal).rjust(12)]
        L += ["-" * w, "Subtotal".ljust(w - 14) + rp(t.totalBelanja).rjust(14)]
        if t.totalDiskon:
            L.append(f"Diskon ({t.namaPromo})"[:w - 14].ljust(w - 14) + ("-" + rp(t.totalDiskon)).rjust(14))
        L.append("TOTAL".ljust(w - 14) + rp(t.totalBayar).rjust(14))
        b = con.execute("SELECT * FROM pembayaran WHERE no_transaksi=? AND status='berhasil'", (t.noTransaksi,)).fetchone()
        if b["tipe"] == "tunai":
            L += ["Tunai".ljust(w - 14) + rp(b["uang_diterima"]).rjust(14), "Kembalian".ljust(w - 14) + rp(b["kembalian"]).rjust(14)]
        else:
            L += [f"{b['jenis']} ref {b['ref_otorisasi']}"]
        if t.noMember:
            L += ["-" * w, f"Member {t.noMember}  +{t.poinDidapat} poin"]
        L += ["-" * w, "Terima kasih, selamat berbelanja".center(w)]
        return "\n".join(L)
