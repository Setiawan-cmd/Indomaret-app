"""Menjalankan server sementara dan mengambil screenshot M1-M6 (butuh: pip install playwright && playwright install chromium)."""
import os, sys, tempfile, threading, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from werkzeug.serving import make_server
from playwright.sync_api import sync_playwright
from app import create_app

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "screenshots")
srv = make_server("127.0.0.1", 5055, create_app(os.path.join(tempfile.mkdtemp(), "s.db")))
threading.Thread(target=srv.serve_forever, daemon=True).start(); time.sleep(0.5)
B = "http://127.0.0.1:5055"
with sync_playwright() as p:
    br = p.chromium.launch(); pg = br.new_page(viewport={"width": 1100, "height": 720})
    snap = lambda n: pg.screenshot(path=f"{OUT}/{n}.png", full_page=True)
    pg.goto(B + "/login"); snap("M1_login")
    pg.fill("[name=username]", "kasir1"); pg.fill("[name=password]", "kasir123"); pg.click("text=Masuk")
    for kode, n in [("8990000000011", 2), ("8990000000028", 4), ("8990000000035", 3)]:
        for _ in range(n):
            pg.fill("input[name=kode] >> nth=0", kode); pg.keyboard.press("Enter")
    pg.fill("[name=no_member]", "M-0001"); pg.click("text=Cek"); snap("M2_transaksi")
    pg.click("text=Bayar →"); pg.fill("[name=uang_diterima]", "50000"); snap("M3_pembayaran_tunai")
    pg.goto(B + "/pembayaran?metode=nontunai"); pg.fill("[name=ref]", "TOLAK123"); pg.click("text=Proses Pembayaran"); snap("M4_nontunai_ditolak")
    pg.goto(B + "/pembayaran?metode=tunai"); pg.fill("[name=uang_diterima]", "50000"); pg.click("text=Proses Pembayaran"); snap("M5_struk")
    pg.click("text=Keluar"); pg.fill("[name=username]", "admin"); pg.fill("[name=password]", "admin123"); pg.click("text=Masuk")
    pg.goto(B + "/admin?tab=stok"); snap("M6_admin_stok")
    pg.goto(B + "/admin?tab=laporan"); snap("M6b_admin_laporan")
    pg.goto(B + "/transaksi"); snap("RBAC_admin_ke_transaksi_403")
    br.close()
srv.shutdown(); print("ok")
