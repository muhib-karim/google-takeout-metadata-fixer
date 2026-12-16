<p align="center">
  <img src="docs/assets/brand/banner.png" alt="Google Takeout Metadata Fixer" width="100%">
</p>

<!-- vet-brand-kit:start -->
<p align="center">
  <img src="docs/assets/brand/logo.svg" alt="Takeout Metadata Fixer logo" width="60" height="60">
</p>

<p align="center">
  <a href="https://muhib-karim.github.io/google-takeout-metadata-fixer/"><img src="docs/assets/brand/btn-site.svg" alt="Live Homepage"></a>
  <a href="#quick-start"><img src="docs/assets/brand/btn-quickstart.svg" alt="Quickstart"></a>
  <a href="#1-fix-metadata-on-already-extracted-media"><img src="docs/assets/brand/btn-features.svg" alt="How It Works"></a>
  <a href="SECURITY.md"><img src="docs/assets/brand/btn-security.svg" alt="Security"></a>
</p>
<!-- vet-brand-kit:end -->


<p align="center"><b>Restore dates, GPS, descriptions and people tags from Google Takeout JSON sidecars.</b></p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/github/license/muhib-karim/google-takeout-metadata-fixer" alt="License: MIT"></a>
  <a href="https://github.com/muhib-karim/google-takeout-metadata-fixer/actions/workflows/ci.yml"><img src="https://github.com/muhib-karim/google-takeout-metadata-fixer/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <img src="https://img.shields.io/badge/python-3.10%20%E2%80%93%203.15-blue" alt="Python 3.10 to 3.15">
  <a href="https://github.com/muhib-karim/google-takeout-metadata-fixer/releases/latest"><img src="https://img.shields.io/github/v/release/muhib-karim/google-takeout-metadata-fixer?style=for-the-badge&color=F6B13E&label=Release" alt="Latest Release"></a>
  <a href="https://github.com/muhib-karim/google-takeout-metadata-fixer/releases"><img src="https://img.shields.io/github/downloads/muhib-karim/google-takeout-metadata-fixer/total?style=for-the-badge&color=22C55E&label=Total%20Downloads" alt="Total Downloads"></a>
  <a href="https://github.com/muhib-karim/google-takeout-metadata-fixer/stargazers"><img src="https://img.shields.io/github/stars/muhib-karim/google-takeout-metadata-fixer?style=for-the-badge&color=FBBF24&label=Stars" alt="GitHub Stars"></a>
  <a href="https://github.com/muhib-karim/google-takeout-metadata-fixer/network/members"><img src="https://img.shields.io/github/forks/muhib-karim/google-takeout-metadata-fixer?style=for-the-badge&color=38BDF8&label=Forks" alt="GitHub Forks"></a>
  <a href="https://buymeacoffee.com/muhib.karim"><img src="https://img.shields.io/badge/Buy%20Me%20a%20Coffee-Support-FFDD00?style=for-the-badge&logo=buymeacoffee&logoColor=071222&labelColor=0B192E" alt="Buy Me a Coffee"></a>
</p>

---


<!-- vet-poster:start -->
<p align="center">
  <img src="docs/assets/brand/poster.png" alt="Takeout Metadata Fixer architecture overview" width="100%">
</p>
<!-- vet-poster:end -->

## What it is

When you export your library with Google Takeout, Google Photos puts each photo's metadata (capture time, location, description, people) in a separate JSON "sidecar" file. The photo files themselves often lose it. Import them into Apple Photos, Immich, Lightroom, PhotoPrism or a plain file browser and your timeline falls apart.

This project is a set of Python command-line tools. They read the sidecars straight from the Takeout zip archives, either on your computer or on an Android phone over ADB, work out which sidecar belongs to which photo or video, and use [ExifTool](https://exiftool.org) to write the metadata into the media files.

## Key features

- **Multi-part exports:** Takeout often puts a photo and its sidecar in different zips of the same export. Every zip is listed and its sidecars are read before anything is matched (`ExportSidecars`), so a sidecar is found in whichever part holds it. While a part cannot be read, files without a sidecar are left for the next run and no sidecar is borrowed.
- **Sidecar matching per album folder** (`SidecarIndex`) for the naming patterns Takeout produces:
  - the newer `photo.jpg.supplemental-metadata.json` format
  - sidecar names cut short at any point (`.supplemental-metad.json`, `.s.json`, `photo.jpg..json`), including cuts inside a long media name
  - Google duplicates, where the index must agree: `photo(2).jpg` → `photo.jpg.supplemental-metadata(2).json`, or `photo.jpg(2).json` in older exports
  - older formats: `photo.jpg.json`, `photo.json`
  - edited copies: 12 localized suffixes (`-edited`, `-bearbeitet`, `-modifié`, `-editado`, `-modificato`, `-bewerkt`, `-edytowany`, `-redigerad`, `-muokattu`, `-düzenlendi`, `-отредактировано`, `-編集済み`), also combined with a duplicate index
  - live photos: `IMG.mp4` / `IMG.mov` use the still image's sidecar
  - the sidecar's JSON `title` field, within the same folder, when names alone cannot decide
- **Embedded metadata, not just file timestamps:** `DateTimeOriginal`, `CreateDate`, `ModifyDate` with an explicit UTC offset, GPS latitude/longitude/altitude, the description in all three fields the Metadata Working Group defines (EXIF `ImageDescription`, IPTC `Caption-Abstract`, XMP `dc:description`) and `XMP:PersonInImage`. Videos also get `TrackCreateDate`, `TrackModifyDate`, `MediaCreateDate` and `MediaModifyDate`, and their location in the QuickTime `Keys:GPSCoordinates` tag, which is where Apple Photos reads it.
- **Mislabelled files:** a JPEG named `.HEIC` or `.png`, which ExifTool refuses to write under that name, is written through a correctly named copy. The file keeps its name.
- **Keeps what the camera recorded:** if a photo already holds a capture time that is the sidecar's instant in another time zone, it is left alone. `--overwrite-dates` forces the sidecar date.
- **Two sources:** local zip files, or zips left on an Android phone and streamed over ADB (only the JSON sidecars are read, so no local copy of the archives is needed).
- **Batched ExifTool calls:** 50 files per invocation, with a result for each file.
- **Resumable and honest about it:** every finished file is journaled as it happens, so an interrupted run continues where it stopped. A file ExifTool could not write is listed and retried with `--retry-failed`; a zip is only marked done when every entry has an outcome. `--dry-run` previews the work without touching files or progress.
- **Careful with untrusted input:** sidecar text is escaped before it reaches ExifTool, so a caption cannot be read as a command-line option.
- **Recovery path** (`recover_takeout_zip_metadata.py`): for zips whose on-device `unzip` listing is broken, it parses the zip central directory (including Zip64) from raw bytes read over `adb exec-out` + `dd`.

## Demo

A run of the fixer on a small synthetic Takeout zip (3 tiny JPEGs: a normal sidecar, a Google `(1)` duplicate and an `-edited` copy with a truncated sidecar), followed by an ExifTool check. The capture is from version 1.0; the current version prints a few more summary lines.

<p align="center">
  <img src="docs/demo.svg" alt="Terminal output of google_takeout_metadata_fixer.py fixing 3 files and exiftool showing the restored date, GPS and person tag" width="760">
</p>

## Quick start

```bash
git clone https://github.com/muhib-karim/google-takeout-metadata-fixer.git
cd google-takeout-metadata-fixer
python google_takeout_metadata_fixer.py --output ./Output --local-zips ./takeout-zips --dry-run
```

Drop `--dry-run` to write the metadata. Nothing needs to be installed with pip: the fixer, extractor, copy helper and recovery helper use only the Python standard library.

### Requirements

- Python 3.10 or newer (CI tests 3.10 to 3.15)
- [ExifTool](https://exiftool.org/install.html) on your `PATH` (`sudo apt install libimage-exiftool-perl`, `brew install exiftool`, or the Windows executable)
- [ADB](https://developer.android.com/tools/releases/platform-tools) on your `PATH`, only for the phone modes
- `pip install -r requirements.txt`, only for the optional `google_photos_downloader.py`

### Privacy

Your photos and their metadata stay on your machine. The fixer, extractor, copy helper and recovery helper make no network connections: they read local files, run ExifTool locally, and talk to a phone you attached over USB through ADB. There is no telemetry.

The one exception is the optional `google_photos_downloader.py`, which by design contacts Google's Photos API with an OAuth client you create yourself.

## Usage

### 1. Fix metadata on already-extracted media

`--output` is the folder containing your extracted photos and videos. Files are matched by filename against the media entries in each zip.

```bash
# Zips on your computer
python google_takeout_metadata_fixer.py --output ./Output --local-zips ./takeout-zips

# Zips on an Android phone (USB debugging enabled)
python google_takeout_metadata_fixer.py --output ./Output --phone-dir /sdcard/Download

# Preview without modifying files or saving progress
python google_takeout_metadata_fixer.py --output ./Output --local-zips ./takeout-zips --dry-run
```

| Option | Effect |
|---|---|
| `--dry-run` | Show what would be done; no file and no progress is written |
| `--overwrite-dates` | Always write the sidecar date, even over a consistent camera time |
| `--retry-failed` | Try again the files ExifTool reported an error for in an earlier run |

Progress is kept in `fix_metadata_progress.json` in the directory you run the command from, so run it from the same place to resume. Delete that file to start over.

### 2. Extract media and apply metadata in one pass

`extract_takeout_media.py` extracts media one file at a time into a single flat folder, renaming clashes to `name_1.jpg`, and writes dates, GPS, descriptions and people tags as it goes. A photo whose sidecar is missing or unreadable is still extracted, and an interrupted run continues without duplicating files.

```bash
python extract_takeout_media.py ./takeout-zips --output ./Output       # zips in a local folder / mounted drive
python extract_takeout_media.py --adb /sdcard/Download --output ./Output  # pulls one zip at a time over ADB
```

### 3. Copy the result back to the phone (resumable)

```bash
python adb_resumable_copy.py --source-dir ./Output --dest-dir /sdcard/Download/Output
```

Files already on the device with a matching size are skipped, so you can re-run the command after a disconnect.

### 4. Recover metadata from a zip with a broken listing

```bash
python recover_takeout_zip_metadata.py --remote-zip /sdcard/Download/takeout-XXXX.zip --output ./Output
```

### Verify the result

```bash
exiftool -DateTimeOriginal -CreateDate -GPSLatitude -GPSLongitude -XMP:PersonInImage "Output/IMG_0001.jpg"
```

## Architecture

```mermaid
flowchart LR
    subgraph Sources
        L[Local Takeout zips]
        P[Zips on Android phone]
    end
    L -- "zipfile, by entry name" --> LS[Listing and<br/>JSON sidecars]
    P -- "adb shell unzip -l / unzip -p<br/>stream cut at listed sizes" --> LS
    P -- "adb exec-out dd<br/>(recover_takeout_zip_metadata.py)" --> CD[Raw central-directory<br/>parser, Zip64 aware]
    CD --> LS
    LS --> M[ExportSidecars + SidecarIndex<br/>match per folder,<br/>across all zips]
    M --> PT[parse_takeout_json<br/>validates every field]
    PT --> T[TargetResolver<br/>which output file?]
    O[("Extracted media<br/>--output folder")] --> T
    T --> A[apply_metadata_batch<br/>keep or write dates,<br/>escaped ExifTool argfile]
    A --> O
    A --> PR[("ProgressStore<br/>journal + progress file")]
```

- **`google_takeout_metadata_fixer.py`** is the core. It holds sidecar matching (`SidecarIndex`, and `ExportSidecars` for the whole export), sidecar parsing, the date rule and ExifTool batching (`apply_metadata_batch`), target resolution (`TargetResolver`), resume state (`ProgressStore`), the ADB and local zip readers, and the main loop. The recovery helper imports these.
- **`extract_takeout_media.py`** extracts and fixes in one pass. It uses the same matcher, parser and writer as the fixer, stages each file inside the output folder and renames it into place when it is complete.
- **`adb_resumable_copy.py`** pushes files to the device, skipping ones whose size already matches.
- **`recover_takeout_zip_metadata.py`** handles zips the phone's `unzip` can't list reliably. It pushes one shell script that reads every JSON's local header and data in a single ADB call, then decompresses with `zlib` on the host.
- **`google_photos_downloader.py`** is an optional downloader that uses the Google Photos Library API with your own OAuth client.

## Optional native Rust accelerator (`takeout_fast`)

All core tools remain zero-dependency pure Python using only the standard library. For very large Takeout archives (tens of thousands of photos across multi-part zips), an optional PyO3/maturin Rust accelerator crate is provided in [`rust/takeout_fast/`](rust/takeout_fast/) and loaded transparently via [`takeout_accel.py`](takeout_accel.py) (disable at any time with `TAKEOUT_DISABLE_RUST=1`).

Accelerated operations:
- **Parallel O(1) Aho-Corasick + HashMap sidecar matcher** (`resolve_all_sidecars`, `resolve_directory_sidecars`) running across album folders in parallel with Rayon, matching all supplemental-metadata, UTF-16 truncation, numbered-duplicate, 12 localized `-edited`, live-photo, title, and borrowing rules with 100% parity to Python.
- **Single-pass Rust ZIP listing + parallel JSON sidecar parser & slimmer** (`read_local_zip_sidecars`) and **zero-copy ZIP/Zip64 central-directory parser** (`parse_central_directory`).
- **Rayon parallel Takeout media walker, magic-byte content-type mismatch scanner, streaming JPEG/PNG EXIF `DateTimeOriginal` scanner, and size-bucketed streaming SHA-256 deduplicator** (`walk_media_dir`, `scan_content_suffixes`, `scan_jpeg_png_exif_dates`, `deduplicate_sha256`).

Build from source (requires Rust toolchain and `maturin`):

```bash
maturin build --release -m rust/takeout_fast/Cargo.toml
pip install rust/takeout_fast/target/wheels/takeout_fast-*.whl
```

Reproducible benchmark (`python benchmarks/bench_rust_accel.py` on Linux x86_64, 8 vCPUs, Python 3.13.18):

| Workload | Baseline | Optimized Python (`TAKEOUT_DISABLE_RUST=1`) | Rust `takeout_fast` | Speedup vs Baseline |
|---|---:|---:|---:|---:|
| Sidecar matching (21,770 entries, 41 albums) | 240.12 ms | 131.72 ms | 59.78 ms | **4.02x** |
| Local ZIP read + slim (3,000 JSONs / 6,000 entries) | 137.01 ms | 137.01 ms | 81.72 ms | **1.68x** |
| ZIP central-directory binary parse (6,000 entries) | 12.61 ms | 12.61 ms | 2.77 ms | **4.55x** |
| Magic-byte content-type scan (2,000 files) | 30.80 ms | 30.80 ms | 2.88 ms | **10.71x** |
| Streaming JPEG/PNG EXIF date scan (2,000 files) | 36.49 ms | 36.49 ms | 4.33 ms | **8.42x** |
| Size-bucketed SHA-256 deduplicator (2,000 files) | 33.01 ms | 33.01 ms | 11.89 ms | **2.78x** |
| Directory media walk (2,000 files) | 9.28 ms | 9.28 ms | 5.25 ms | **1.77x** |

## Testing

The test suite builds every fixture itself (an embedded 8×8 JPEG, generated PNG and MP4 files, synthetic Takeout zips in a temp directory), so no real photos, locations or names are stored in the repo, and no imaging library is needed. It has more than 240 tests:

- unit tests for sidecar matching, sidecar parsing, ExifTool argument generation and sidecar pairing
- round-trips through the real ExifTool that read the written tags back: dates and time zones, GPS in all four hemispheres on JPEG, PNG and MP4, multi-line and hostile captions
- resume behaviour: interrupted runs, failed batches, damaged progress files, same-named photos from different albums
- the phone mode, driven end to end against a stand-in for `adb` ([`tests/fake_adb.py`](tests/fake_adb.py))
- zip central-directory parsing checked against Python's `zipfile`, and `--help` smoke tests for every CLI

```bash
pip install -r requirements-dev.txt
sudo apt-get install -y libimage-exiftool-perl   # tests marked "exiftool" are skipped if it is missing
ruff check .
mypy
python -m pytest -v
```

GitHub Actions ([`ci.yml`](.github/workflows/ci.yml)) runs ruff and mypy, the test suite on Python 3.10 to 3.15, a gitleaks scan of the full history and `pip-audit`, for every push and pull request and once a week. Dependabot proposes updates for the pinned tools and actions.

## Project structure

```text
.
├── google_takeout_metadata_fixer.py   # main fixer: matching, parsing, ExifTool batching, resume
├── extract_takeout_media.py           # extract media from zips (local or ADB) and apply metadata
├── recover_takeout_zip_metadata.py    # raw zip central-directory recovery over ADB
├── adb_resumable_copy.py              # resumable copy back to an Android device
├── google_photos_downloader.py        # optional Google Photos API downloader
├── tests/                             # pytest suite with generated fixtures and a stand-in adb
├── docs/                              # banner and demo images
├── assets/icon.svg                    # project icon
├── pyproject.toml                     # project metadata, ruff, mypy and pytest configuration
├── requirements.txt                   # downloader dependencies
├── requirements-dev.txt               # pinned test, lint and audit tools
├── CHANGELOG.md
└── .github/
    ├── workflows/ci.yml               # lint, type check, tests, secret scan, dependency audit
    └── dependabot.yml                 # weekly updates for pip and GitHub Actions
```

## Limitations and roadmap

- The fixer only indexes files at the top level of `--output`, not subfolders. This matches the flat layout produced by `extract_takeout_media.py`.
- Put every zip of an export in the folder given to `--local-zips` (or `--phone-dir`, or the extractor's source folder): a sidecar is looked for in all the zips there. Versions before this one only looked in the zip of the media file. If you ran one of them on a multi-part export, files whose sidecar was in another zip were recorded as having none: delete `fix_metadata_progress.json` and run the fixer again, on the extractor's output folder too.
- A JPEG named `.HEIC` or `.png` keeps that name; only its metadata is written.
- Takeout sidecars store the capture instant in UTC, not the local time. When a date has to be written to a photo it is written as UTC with an explicit `+00:00` offset; a photo that already has a consistent camera time keeps it. Videos always get UTC, which is what their date fields are defined to hold.
- In a flat output folder, two different photos with the same file name can only be told apart by file size or by a capture time already in the file. If neither identifies them, they are reported as ambiguous and left untouched.
- ExifTool cannot write AVI, MKV, WebM or BMP files. They are listed as errors once and then skipped.
- Favourite status is parsed but not written to files.
- ADB mode is exercised only through manual use. The automated tests cover local-zip mode and the pure logic.
- Google restricted the Photos Library API's `photoslibrary.readonly` scope in 2025, so `google_photos_downloader.py` may no longer be able to list a full library. Takeout is the reliable export path.

Related projects that tackle the same problem: [GooglePhotosTakeoutHelper](https://github.com/TheLastGimbus/GooglePhotosTakeoutHelper), [google-photos-migrate](https://github.com/garzj/google-photos-migrate).

## Contributing

Issues and pull requests are welcome, especially new Takeout naming edge cases (please include anonymized file names), more edited-suffix languages, and matching heuristics with a test case.

## Support

<p align="center">
  If <strong>Google Takeout Metadata Fixer</strong> saves you time, consider supporting ongoing development:
</p>
<p align="center">
  <a href="https://buymeacoffee.com/muhib.karim" target="_blank" rel="noopener noreferrer">
    <img src="https://cdn.buymeacoffee.com/buttons/v2/default-yellow.png" alt="Buy Me a Coffee" height="48">
  </a>
</p>

[![ZAI Community](https://img.shields.io/badge/Part%20of-ZAI%20Start--up%20Community-8b5cf6?style=flat-square)](https://startup.z.ai/)

## License

[MIT](LICENSE)
