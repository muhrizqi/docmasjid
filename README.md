# TTD Digital — Takmir Masjid Jogokariyan

Aplikasi web untuk menandatangani **surat** dan menerbitkan **sertifikat** (mis. lomba) secara elektronik, lengkap dengan **QR code verifikasi** yang bisa dipindai siapa saja untuk memastikan dokumen itu asli.

## Fitur

- **Tanda tangan surat** — unggah PDF, klik/geser posisi tanda tangan di pratinjau, lalu tandatangani. Bisa pratinjau dulu sebelum disimpan.
- **Sertifikat massal** — satu acara/lomba, ratusan sertifikat sekaligus dari daftar nama (ketik langsung, atau Excel/CSV). Nomor sertifikat otomatis (`001/SERT/TMJ/XII/2026`, dst).
  - Desain bawaan siap pakai (bingkai hijau-emas), **atau** template sendiri dari Canva/CorelDraw (PDF/PNG A4).
  - Unduh: ZIP per orang, PDF gabungan untuk dicetak, rekap CSV (bisa dibuka di Excel).
- **QR code + ID dokumen** di setiap dokumen → halaman verifikasi publik: *SAH*, *TIDAK BERLAKU* (dicabut), atau *TIDAK DITEMUKAN*.
- **Cek keaslian file** — pemegang dokumen bisa mengunggah PDF di halaman verifikasi; aplikasi membandingkan sidik jari SHA-256 untuk mendeteksi suntingan.
- **Cabut dokumen** jika ada salah ketik; status QR-nya langsung berubah.
- Tanda tangan bisa dari **foto di kertas** (latar putih dihapus otomatis) atau **digambar langsung** di HP/laptop. Stempel lembaga opsional.

## Deploy di Coolify

1. **Unggah ke GitHub** (repo boleh *private*):
   ```bash
   git remote add origin https://github.com/USERNAME/ttd-digital.git
   git push -u origin main
   ```
2. Di Coolify: **Projects → (pilih project) → + New → Private Repository (with GitHub App)** (atau *Public Repository* jika repo publik). Pilih repo dan branch `main`.
3. **Build Pack:** pilih **Dockerfile**. **Ports Exposes:** `8000`.
4. **Environment Variables** — tambahkan:
   | Nama | Isi |
   |---|---|
   | `ADMIN_USERNAME` | nama pengguna untuk masuk, mis. `ketua` |
   | `ADMIN_PASSWORD` | kata sandi yang kuat |
   | `SECRET_KEY` | teks acak panjang (bisa dibuat dengan `openssl rand -hex 32`) |
   | `BASE_URL` | alamat publik aplikasi, mis. `https://dokumenmasjid.lewat.web.id` |
5. **Persistent Storage** — **wajib**, supaya data tidak hilang setiap deploy ulang:
   *Storages → + Add → Volume Mount*, **Destination Path:** `/data`.
6. **Domains:** isi domain/subdomain (`https://dokumenmasjid.lewat.web.id`) dan buat A record `dokumenmasjid` di DNS domain `lewat.web.id` yang mengarah ke IP server. Coolify akan memasang HTTPS otomatis.
7. Klik **Deploy**. Setelah selesai, buka domain tersebut dan masuk.

> **Penting:** `BASE_URL` menentukan isi QR code. Tentukan domainnya **sebelum** menerbitkan dokumen pertama — QR yang sudah tercetak tidak bisa diubah.
>
> Aplikasi berjalan di HTTPS (cookie login diatur *secure*). Kalau sementara mencoba lewat `http://` tanpa domain, tambahkan `COOKIE_SECURE=0`.

## Jika memakai Cloudflare → Zoraxy → Coolify

Jalur: pengunjung → Cloudflare → Zoraxy (HTTPS) → Coolify → aplikasi.

**Cara paling sederhana — Zoraxy langsung ke container (tanpa Traefik Coolify):**
1. Di Coolify, kosongkan kolom **Domains**, lalu isi **Ports Mappings** mis. `8010:8000`.
2. Di Zoraxy, buat *proxy rule* host `dokumenmasjid.lewat.web.id` → `IP-SERVER:8010` (tanpa TLS ke upstream), dan aktifkan sertifikat ACME untuk domain itu.
3. Tutup port 8010 dari luar (firewall/security group), supaya aplikasi hanya bisa diakses lewat Zoraxy. Catatan: aturan Docker bisa melewati UFW; pastikan dengan mencoba `http://IP-SERVER:8010` dari luar jaringan.

**Atau — jika aplikasi lain di Coolify sudah diarahkan Zoraxy ke Traefik Coolify:** isi Domains di Coolify dengan **`http://`dokumenmasjid.lewat.web.id** (pakai `http`, bukan `https`). HTTPS sudah ditangani Zoraxy; kalau diisi `https`, Traefik ikut mengurus sertifikat dan bisa terjadi *redirect loop*.

**Cloudflare:**
- A record `dokumenmasjid` → IP server.
- SSL/TLS mode: **Full (strict)** setelah Zoraxy punya sertifikat (jangan *Flexible* — menyebabkan redirect loop).
- Jika Zoraxy gagal mendapatkan sertifikat saat awan oranye aktif, matikan sementara (*DNS only*) sampai sertifikat terbit, atau pakai tantangan DNS-01 di Zoraxy dengan API token Cloudflare.

Aplikasi tidak bergantung pada header proxy untuk QR code karena `BASE_URL` sudah diisi, dan IP asli pengunjung dibaca dari header `CF-Connecting-IP`. Cloudflare memutus permintaan yang lebih dari 100 detik, sehingga penerbitan sertifikat dibatasi 300 per sekali proses (ubah dengan `MAX_BATCH`).

## Langkah pertama setelah masuk

1. **Pengaturan** → isi nama lengkap & jabatan, unggah foto tanda tangan (tinta gelap di kertas putih, difoto lurus dan terang) atau gambar langsung. Stempel opsional.
2. **Sertifikat → + Acara baru** → isi nama lomba, kalimat acara, tanggal → Simpan.
3. Di halaman acara, ketik/unggah daftar pemenang → **Pratinjau** → **Tandatangani & terbitkan** → unduh PDF gabungan untuk dicetak.

## Cadangan data

Semua data (database, PDF hasil, gambar tanda tangan) ada di volume `/data`. Cadangkan berkala, mis. dengan fitur *Backups* Coolify atau menyalin isi volume. Jika volume hilang, QR pada dokumen lama akan menampilkan "TIDAK DITEMUKAN".

## Keamanan

- Hanya admin (satu akun, dari environment variable) yang bisa menandatangani. Gunakan kata sandi yang kuat dan jangan dibagikan; siapa pun yang tahu kata sandi bisa membubuhkan tanda tangan Bapak.
- Halaman `/v/<ID>` dan `/verifikasi` bersifat publik (hanya menampilkan data ringkas dokumen).
- Login dibatasi 8 kali gagal per 15 menit per alamat IP.

## Catatan hukum singkat

Aplikasi ini menghasilkan **tanda tangan elektronik tidak tersertifikasi** (dibuat sendiri, diverifikasi lewat server takmir). Untuk surat internal, undangan, dan sertifikat lomba ini lazim dan memadai. Untuk dokumen yang menuntut kekuatan hukum lebih tinggi (mis. perjanjian/akta dengan pihak luar), gunakan tanda tangan elektronik **tersertifikasi** dari Penyelenggara Sertifikasi Elektronik (PSrE) yang diakui Kominfo/Komdigi.

## Menjalankan di komputer sendiri (opsional)

```bash
pip install -r requirements.txt
ADMIN_PASSWORD=coba COOKIE_SECURE=0 python app.py
# buka http://localhost:8000
```

## Struktur

```
app.py          aplikasi web (Flask)
pdfsign.py      pembuat blok tanda tangan, QR, dan sertifikat
templates/      halaman HTML
static/         CSS & JavaScript (pratinjau PDF memakai pdf.js dari cdnjs)
fonts/          font DejaVu untuk nama dengan huruf non-Latin
Dockerfile      untuk Coolify
```
