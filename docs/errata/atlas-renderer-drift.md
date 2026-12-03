# Errata — klaim "environment difference" pada atlas P5

**Koreksi aditif.** Berkas ini tidak mengubah, menggantikan, atau membatalkan
laporan P5; ia mengoreksi satu kalimat penjelasan di dalamnya dan mencatat apa
yang sebenarnya ditemukan P7. Catatan historis M7/M8 tidak disentuh.

- **Diterbitkan:** 2026-12-03, saat P7.
- **Mengoreksi:** `P5_PROVENANCE_ARCHIVE_COMPLETION_REPORT.md` §8 (batasan
  reproduksibilitas) — laporan tersebut disimpan di luar repo, di
  `/opt/data/cache/scratch/phase1/P5_PROVENANCE_ARCHIVE_COMPLETION_REPORT.md`,
  dan sengaja **tidak diedit** (D-5). Berkas ini adalah rujukan resminya.
- **Terkait:** [`CHANGELOG.md`](../../CHANGELOG.md) entri P7.

## 1. Klaim lama

Selisih hash antara atlas HTML yang di-render lokal (`89e4b65a…`) dan yang
ter-commit (`5e429982…`) disebut sebagai **perbedaan interpreter** (Python 3.14.9
lokal vs 3.12 di CI) dan karenanya benign — CI akan menghasilkan byte yang sama.

## 2. Mengapa penjelasan itu tidak didukung

Selisihnya **struktural**, bukan level format string. Render pada baseline P7
(`6fb1dab`) lalu diff terhadap artefak yang saat itu ter-commit menghasilkan tiga
hunk:

- `<html>`: artefak lama tanpa `data-palette` (0 kemunculan) dan `data-theme`
  (0); render segar membawa `data-palette="<palette>" data-theme="light"`
  (`data-palette`: 3, `data-theme`: 23).
- Blok CSS inline: tidak ada di artefak lama; ada di render segar — **389 baris /
  12.503 B**.
- Markup slide: 249.041 B vs 269.028 B, dengan jumlah `<div>` (1.055) dan
  `style="` (1.075) identik — struktur sama, payload generated berbeda.

Perubahan minor version Python tidak menambah atau menghapus atribut HTML, dan
tidak menambah atau menghapus blok CSS 389 baris. Keduanya mengikuti **jalur
emisi renderer**. Artefak ter-pin dibuat renderer lama lalu tidak pernah
diregenerasi, dan tidak ada yang membandingkan render segar terhadapnya.

Bukti pendukung: setelah P4 meregenerasi empat `examples/*.html` lain, keempatnya
membawa `data-palette` (3 kemunculan masing-masing). Hanya dua berkas atlas yang
tidak — pola staleness per-artefak, bukan per-environment.

## 3. Klasifikasi yang benar

**Renderer drift**, bukan isu kompatibilitas versi Python yang terbukti. Artefak
ter-pin stale terhadap renderer saat ini.

Yang **tidak** diklaim: bahwa Python 3.12 dan 3.14 menghasilkan byte identik.
Itu tidak pernah diuji dan tetap belum teruji (§5).

## 4. Hash sebelum dan sesudah P7

Render segar dibuat dari `git archive` bersih `6fb1dab`, dua kali, hasil identik.

| Artefak | Sebelum P7 | Render segar `6fb1dab` | Sesudah P7 (commit = segar) |
|---|---|---|---|
| `examples/preview-atlas-professional.html` | `5e429982…` 249.648 B | `89e4b65a0b3f54ddefdccb5007fcc117e714956efc78bb35bbec60e166857fe0` 282.185 B | sama dengan render segar |
| `examples/preview-atlas-adventurous.html` | `8141d51c…` 249.627 B | `07fa207c880cc070499d8988be35b0d029e4985ec559ec5ffb053697983bb6ea` 282.161 B | sama dengan render segar |

Delta +32.537 B (professional) dan +32.534 B (adventurous), +389 baris
masing-masing. `dist/` tidak tersentuh (16 berkas / 180.801 B saat itu).

Dua pin golden di `build/test_palette_identity.py` diperbarui, dan tes
`test_T18_committed_atlas_html_matches_current_renderer` kini merender kedua
palet lalu membandingkan byte dengan artefak ter-commit, sehingga drift kelas ini
gagal di tes alih-alih bertahan sebagai konstanta stale.

## 5. Batasan yang tersisa

**Ekuivalensi Python 3.12 belum terverifikasi.** Tidak ada interpreter 3.12 di
environment ini; perbandingan P7 seluruhnya di bawah Python 3.14.9 dengan
`python-pptx` 1.0.2. Perbandingan render di sisi CI (3.12) adalah satu-satunya
cara membuktikan identitas byte lintas interpreter, dan job seperti itu belum ada
(CI hanya menjalankan sha256 guard atas `docs/archive/atlas_v0.py`, tidak
merender atlas).

Kesimpulan: P7 membuktikan artefak ter-commit cocok dengan **renderer ini** di
bawah **interpreter ini**. Ia tidak membuktikan render 3.12 menghasilkan byte
yang sama. Bila identitas lintas interpreter suatu saat penting, itu butuh job
render-and-compare eksplisit di CI — keputusan terpisah.
