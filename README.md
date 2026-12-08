# Sistem POS Indomaret (Tugas 4 RPL – Kelompok 1)

Implementasi Python (Flask + SQLite) dari UML dan UI pada laporan Tugas 3.

## Menjalankan
```bash
pip install -r requirements.txt
python app.py                           # http://127.0.0.1:5000  (database pos.db dibuat + diisi data contoh otomatis)
python -m unittest discover -s tests -v # 20 uji end-to-end + hak akses
python tests/ambil_screenshot.py        # opsional: menghasilkan screenshot ke folder screenshots/
```
Akun contoh: `admin / admin123` (Admin), `kasir1 / kasir123`, `kasir2 / kasir123` (Kasir).
Barcode contoh: `8990000000011` Air Mineral, `...028` Mi Goreng, `...035` Susu UHT, `...042` Roti Tawar (stok 6), `...066` Permen (stok 0).
Member contoh: `M-0001`. Nontunai (simulasi penyedia): referensi `QR123456` = berhasil, `TOLAK123` = ditolak.

## Struktur
| Berkas | Isi | Asal desain |
|---|---|---|
| `models.py` | kelas domain + SQLite | Class Diagram |
| `app.py` | route, hak akses, CSRF | Use Case / Activity / Sequence, W1–W5 |
| `templates/*.html`, `static/style.css` | layar | Wireframe W1–W5, Mockup M1–M6, gaya visual 4.1 |
| `tests/test_e2e.py` | uji, ditandai ke UC/SD/revisi | Evaluasi bab 5 |

## Matriks Hak Akses (RBAC)
| Route | Layar | UC | Kasir | Admin | Anonim |
|---|---|---|:-:|:-:|:-:|
| `/login`, `/logout` | W1/M1 | UC01 | ✓ | ✓ | ✓ |
| `/transaksi*`, `/pembayaran` | W2, W3 | UC02–UC11 | ✓ | 403 | → login |
| `/struk/<no>` | W4/M5 | UC12–13 | ✓ (milik sendiri) | ✓ (baca) | → login |
| `/admin?tab=produk/stok/promo/member` | W5/M6 | UC14–15 | 403 | ✓ | → login |
| `/admin?tab=laporan` | M6 | Lihat Laporan Penjualan | 403 | ✓ | → login |

## Matriks Keterlacakan (Desain → Kode → Uji)
| Desain | Kode | Uji |
|---|---|---|
| UC01 Login | `Pengguna.login`, route `login` | `test_login_salah`, `TestAkses.*` |
| UC02–03 Pindai/Cari | route `scan`, `Produk.cari`, `Transaksi.tambahItem` (SD 2–5) | `test_alur_tunai_end_to_end` |
| UC04 Kode manual (extend) | route `scan` (`manual=1`) | `test_barcode_tidak_valid_lalu_kode_manual` |
| UC05 Member | `Transaksi.inputMember`, `Member.cek` (SD 6–8) | `test_alur_tunai_end_to_end` |
| UC06–07 Promo + Total | `Promo.berlaku`, `Transaksi.hitungTotal` (SD 9–10) | `test_tanpa_member…`, `test_promo_kedaluwarsa…` |
| UC08–09 Tunai | `Pembayaran.bayar`, `Tunai.prosesPembayaran` (SD 12–13) | `test_uang_kurang…` |
| UC10–11 Nontunai + otorisasi | `Nontunai`, `PenyediaPembayaran.otorisasi` (SD 14–15) | `test_nontunai_ditolak_lalu_ulangi_berhasil` |
| UC12 Simpan + stok | `Transaksi.simpanTransaksi`, `Produk.kurangiStok` (SD 16–17) | `test_penyimpanan_atomik…`, `test_stok_direbut…` |
| UC13 Struk | `Struk.buat`, `Struk.cetakStruk` (SD 18) | `test_alur_tunai_end_to_end` |
| UC14 Produk & stok | `Admin.kelolaProduk`, `Produk.simpan/hapus` | `TestAdmin.*` |
| UC15 Promo & member | `Admin.kelolaPromo/kelolaMember` | `TestAdmin.*` |
| Revisi 2 Stok cukup? | `Produk.cekStok` di `tambahItem` | `test_stok_habis_dan_melebihi_stok` |
| Revisi 3 Atomik | `atomik()` + `simpanTransaksi` | `test_penyimpanan_atomik_bila_gagal` |
| Revisi 5 Bayar gagal → ulang | `Pembayaran.catat` status gagal, kembali ke W3 | `test_nontunai_ditolak…` |
| Revisi 7 Laporan, Toko/Cabang | `Admin.lihatLaporanPenjualan`, `Toko` | `test_laporan_memuat_transaksi_kasir` |
| Revisi 8 Hapus/ubah item | `hapusItem`, `ubahJumlah` | `test_ubah_dan_hapus_item` |

## Batasan
Penyedia pembayaran hanya simulasi; tidak ada cetak ke printer fisik (tombol Cetak ulang memakai dialog cetak browser);
poin hanya bertambah (belum ada penukaran poin); promo tidak ditumpuk (dipilih diskon terbesar); mode offline, void/refund,
dan pembayaran terpisah (bab 3 laporan) belum diimplementasikan.
