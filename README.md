# Agentbrowser

Browser riset berbasis Firefox untuk AI agent: membuka dan membaca halaman yang menolak
`fetch` biasa (misalnya portal lowongan yang memberi 403), lewat Playwright.

Lisensi: MPL-2.0, lihat `LICENSE`.

## Pasang

Butuh Python 3.11+ dan Git.

```bash
pip install "agentbrowser[geoip] @ git+https://github.com/DataGeekMaster/agentbrowser.git#subdirectory=python"
agentbrowser fetch
```

`agentbrowser fetch` mengunduh build browser dari halaman Releases repo ini. Build yang tersedia
saat ini: **Windows x86_64**.

Bundel font sidik jari tidak ikut dirilis karena sebagian font berlisensi proprietary. Browser
memakai font sistem, dan untuk membaca halaman hal itu tidak berpengaruh.

## Pakai: alat baca halaman (CLI)

Unduh `alat/buka_halaman.py` (atau clone repo), lalu:

```bash
python alat/buka_halaman.py "https://example.com"
python alat/buka_halaman.py URL1 URL2 --links --scroll 2 --wait 4
python alat/buka_halaman.py URL --selector "main" --max-chars 20000
python alat/buka_halaman.py URL --headed --wait-verify 60   # pengguna login/verifikasi sendiri
```

Opsi penting: `--wait DETIK`, `--scroll N`, `--selector CSS`, `--links`, `--max-links N`,
`--screenshot PATH`, `--block-images`, `--locale id-ID`, `--fresh` (tanpa cookie tersimpan),
`--profile-dir PATH`, `--max-chars N`, `--timeout MS`. Lihat `--help`.

Profil persisten (cookie login) disimpan di folder data pengguna (`platformdirs`), bukan di
folder proyek, supaya tidak ikut ter-commit atau terunggah.

## Pakai: Python (Playwright penuh)

```python
from agentbrowser.sync_api import Agentbrowser

with Agentbrowser(headless=True) as browser:
    page = browser.new_page()
    page.goto("https://example.com", wait_until="domcontentloaded")
    print(page.inner_text("body")[:2000])
```

Lihat `python/README.md` untuk opsi peluncuran.

## Aturan pakai

Alat ini untuk **membaca**. Jangan dipakai untuk mengisi formulir atau mendaftar atas nama orang
lain, mengetik kata sandi, atau melewati CAPTCHA/pemeriksaan bot. Login dan verifikasi dilakukan
pengguna sendiri lewat `--headed --wait-verify`. Hormati `robots.txt` dan batas akses situs.
