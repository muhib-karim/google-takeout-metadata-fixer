# Changelog

All notable changes to this project are documented in this file. Entries follow the
[GitHub releases](https://github.com/muhib-karim/google-takeout-metadata-fixer/releases) of this repository.

## [Unreleased]

Changes on `main` since v1.0.0: see the [comparison](https://github.com/muhib-karim/google-takeout-metadata-fixer/compare/v1.0.0...main).

### Security

- Hardened `extract_takeout_media.py` and `recover_takeout_zip_metadata.py` against ADB shell injection by quoting remote paths with `sh_quote`, using `parse_adb_devices` to ignore unauthorized/offline devices, replacing a predictable temp script path with `NamedTemporaryFile`, normalizing backslashes against Zip-slip, and writing OAuth tokens atomically (`0o600` temp file + `os.replace`) in `google_photos_downloader.py`.

- Sidecar text is escaped before it is passed to ExifTool. A multi-line description used to be split into several arguments, so its later lines were read as file names and options.
- File paths are passed to ExifTool as absolute paths, so a file name starting with `-` or `#` is no longer read as an option or a comment.

### Fixed

- Eliminated O(M × S) quadratic directory scans in `_resolve_directory` Step 5 borrowing via an O(1) target index (`by_target_any`) and cached `claimed_values` in `SidecarIndex.match` (up to 4.0x faster matching with Rust).
- Eliminated O(N²) `bytes +=` central-directory concatenation in `recover_takeout_zip_metadata.py`, redundant `Path` allocations in `is_media`, repeated `stat()` syscalls in `TargetResolver`, unclosed journal handles in `ProgressStore`, and full-video RAM buffering in `google_photos_downloader.py`.

- Multi-part exports: a sidecar was only looked for in the zip of its media file, but Takeout often puts the two in different parts. On an 8-part export this left three quarters of the files without metadata, and the borrowing rule gave some of Google's numbered duplicates (`image(1).png`, `IMG_1(1).jpg`) the sidecar of a sibling whose file was in another part. The fixer and the extractor now read the sidecars of every zip before matching, with one index for the whole export. While a zip cannot be read, files without a sidecar are left for the next run and no sidecar is borrowed.
- JPEG photos named `.HEIC` or `.png`, common in Takeout exports, got no metadata: ExifTool refuses to write them ("Not a valid HEIC (looks more like a JPEG)"). They are now written through a correctly named copy and keep their name.
- Descriptions were only written to EXIF `ImageDescription`. Photo managers differ in which description field they read, so they now also go to XMP `dc:description` and IPTC `Caption-Abstract`, the other two fields of the Metadata Working Group guidelines (IPTC as UTF-8, with Photoshop's IPTC checksum updated).
- Video locations were only written as XMP, which Apple Photos ignores. Videos now also get the QuickTime `Keys:GPSCoordinates` tag.
- Two shots taken in the same second, which phones name `<name>.jpg` and `<name>_1.jpg`, were taken for one photo listed in two albums when the fixer ran on existing output: the metadata of the shot handled second was written onto the file of the first, and its own file got nothing. One photo in two albums is now recognised only when both zip entries also have the same size.
- GPS: southern and western positions were written as northern and eastern ones on MP4, MOV and GIF; altitudes below sea level were written as above.
- Dates: a photo's local capture time was overwritten with UTC while its old offset tag stayed, shifting the photo by its time zone. Dates before 1970 were replaced by the upload time. One video date tag depended on the time zone of the machine running the tool.
- Sidecar matching: old-format duplicates (`photo(1).jpg` with `photo.jpg(1).json`), truncated names combined with a duplicate index, names cut inside a long media name, edited copies and live videos of duplicates, and a title fallback that crossed album folders. Results no longer depend on the hash seed, and matching a large old-format zip takes under a second instead of minutes.
- Sidecar contents were paired with sidecar names by position; one empty sidecar shifted the metadata of every following file onto its neighbour.
- Two different photos with the same file name in different albums received each other's metadata.
- Resume: failed and timed-out writes, and zips whose listing failed, were recorded as completed. Progress was only saved once per zip. A damaged progress file ended the run with a traceback.
- A sidecar field with an unexpected type or value aborted the whole run.

### Added

- Optional native Rust accelerator crate `rust/takeout_fast/` (PyO3 + maturin + Rayon + Aho-Corasick) wired transparently via `takeout_accel.py` with 100%-parity pure-Python fallback (`TAKEOUT_DISABLE_RUST=1`): parallel O(1) sidecar matcher, single-pass ZIP sidecar reader, zero-copy ZIP/Zip64 central-directory parser, parallel magic-byte content-type and streaming JPEG/PNG EXIF date scanners, and size-bucketed SHA-256 deduplicator.
- Parity tests (`tests/test_rust_accel.py`) and reproducible benchmark (`benchmarks/bench_rust_accel.py`).

- `--overwrite-dates` and `--retry-failed`.
- A photo's embedded capture time is kept when it is consistent with the sidecar.
- Per-file results from ExifTool, a progress journal, and a summary of failed and ambiguous files.

### Changed

- Every zip is listed and its sidecars are read before the first one is processed, including zips finished in an earlier run, since they can hold sidecars for the others. Runs of an earlier version on a multi-part export recorded files whose sidecar was in another zip as having none; delete `fix_metadata_progress.json` to have them looked at again.
- Python 3.10 or newer is required; CI tests 3.10 to 3.15, with mypy, a secret scan and a dependency audit.
- The test suite no longer needs Pillow.

## [1.0.0] - 2026-03-12

Initial public release ([release page](https://github.com/muhib-karim/google-takeout-metadata-fixer/releases/tag/v1.0.0)).

### Added

- Restores EXIF dates, GPS, descriptions, people tags and video timestamps from Google Takeout JSON sidecars.
- Works on local Takeout zips and on Android over ADB.
- Matches supplemental-metadata names, truncated names, duplicates, edited-file variants and live photos.
- Resumable ADB copy helper (`adb_resumable_copy.py`) and a recovery helper for zips with a broken listing (`recover_takeout_zip_metadata.py`).
- Project documentation and branding.
