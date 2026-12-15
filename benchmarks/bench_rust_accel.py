#!/usr/bin/env python3
"""Reproducible benchmark: Baseline vs Optimized Python vs Rust `takeout_fast`.

Measures realistic large Google Takeout workloads:
  1. Multi-album SidecarIndex matching (20,000+ entries across 40 albums incl. duplicates,
     truncations, localized -edited copies, live photos, and unmatched files that trigger
     Step-5 borrowing—which was O(M * S) before our Ponytail fix!)
  2. Local multi-part Takeout ZIP listing + JSON sidecar parsing & slimming
  3. Parallel magic-byte content-type mismatch scanning across 2,000 media files
  4. Fast streaming JPEG/PNG EXIF DateTimeOriginal scanning across 2,000 images
  5. Size-bucketed streaming SHA-256 deduplication across 2,000 files
  6. ZIP central-directory binary parsing (5,000 entries)

Run:
    python benchmarks/bench_rust_accel.py
"""

from __future__ import annotations

import json
import os
import platform
import shutil
import statistics
import struct
import sys
import tempfile
import time
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import google_takeout_metadata_fixer as fixer  # noqa: E402
import takeout_accel  # noqa: E402


def _make_sample_jpeg_with_exif(ts: str, pad: int = 0) -> bytes:
    tiff = (
        b"II"
        + struct.pack("<HI", 42, 8)
        + struct.pack("<HHHIII", 1, 0x8769, 4, 1, 26, 0)
        + struct.pack("<HHHIII", 1, 0x9003, 2, 20, 44, 0)
        + ts.encode("ascii")
        + b"\x00"
    )
    seg = struct.pack(">H", 2 + 6 + len(tiff)) + b"Exif\x00\x00" + tiff
    return b"\xff\xd8\xff\xe1" + seg + (b"\x00" * pad) + b"\xff\xd9"


def _baseline_resolve_directory_quadratic(directory: fixer._Directory, *, borrow: bool = True) -> dict[str, str | None]:
    """Exact pre-optimization Step 5 O(M * S) borrowing scan for apples-to-apples baseline timing."""
    resolved: dict[str, str | None] = {}
    claimed: set[str] = set()
    pending = sorted(directory.media)
    truncated_wants: dict[str, list[str]] = {}
    for media in pending:
        cands = fixer._strict_candidates(directory, media)
        exact = [side for tier, _, side in cands if tier != fixer._TRUNCATED]
        if exact:
            resolved[media] = exact[0]
            claimed.add(exact[0])
        else:
            for _, _, side in cands:
                truncated_wants.setdefault(side, []).append(media)
    for side in sorted(truncated_wants):
        wanting = [m for m in truncated_wants[side] if m not in resolved]
        if side in claimed or not wanting:
            continue
        if len(wanting) > 1:
            wanting = [m for m in wanting if fixer._title_matches(directory.titles.get(side), m)]
        if len(wanting) == 1:
            resolved[wanting[0]] = side
            claimed.add(side)
    for media in pending:
        if media in resolved:
            continue
        for name in fixer._derived_names(media):
            shared = [side for tier, _, side in fixer._strict_candidates(directory, name) if tier <= fixer._PLAIN]
            if shared:
                resolved[media] = shared[0]
                break
    for media in pending if borrow else ():
        if media in resolved:
            continue
        stripped, index = fixer._strip_last_index(media)
        options: list[tuple[int, int, int, int, str]] = []
        for (target, other), entries in directory.by_target.items():
            if other == index:
                continue
            for tier, tie, side in entries:
                if target == stripped:
                    rank = tier
                elif target == os.path.splitext(stripped)[0] and target != stripped:
                    rank = fixer._STEM_OLD if tier == fixer._PLAIN else fixer._STEM_NEW
                else:
                    continue
                options.append((rank, 0 if other is None else 1, other or 0, tie, side))
        for *_, side in sorted(options):
            if side not in claimed:
                resolved[media] = side
                break
    return resolved


def bench_ms(fn: Callable[[], Any], runs: int = 5, warmup: int = 1) -> float:
    for _ in range(warmup):
        fn()
    samples: list[float] = []
    for _ in range(runs):
        t0 = time.perf_counter()
        fn()
        samples.append((time.perf_counter() - t0) * 1000.0)
    return round(statistics.median(samples), 3)


def main() -> None:
    tmp = Path(tempfile.mkdtemp(prefix="gtmf-bench-"))
    try:
        # 1. Build large realistic Takeout namelist (40 albums x 250 media + sidecars + unmatched = 20,000+ entries)
        entries: list[str] = []
        titles: dict[str, str] = {}
        media_list: list[str] = []
        # Include a realistic 1,000-photo year folder plus 40 smaller albums
        year_dir = 'Takeout/Google Photos/Photos from 2024/'
        for i in range(800):
            m = f'{year_dir}PXL_2024_{i:04d}.jpg'
            s = f'{year_dir}PXL_2024_{i:04d}.jpg.supplemental-metadata.json'
            entries.extend((m, s))
            media_list.append(m)
        for u in range(250):
            um = f'{year_dir}WA_IMG_{u:04d}.jpg'
            entries.append(um)
            media_list.append(um)
        for album in range(40):
            folder = f"Takeout/Google Photos/Album_{album:02d}/"
            for i in range(200):
                m = f"{folder}IMG_{album:02d}_{i:04d}.jpg"
                s = f"{folder}IMG_{album:02d}_{i:04d}.jpg.supplemental-metadata.json"
                entries.extend((m, s))
                media_list.append(m)
                if i % 10 == 0:
                    ed = f"{folder}IMG_{album:02d}_{i:04d}-edited.jpg"
                    entries.append(ed)
                    media_list.append(ed)
                if i % 15 == 0:
                    dup = f"{folder}IMG_{album:02d}_{i:04d}(1).jpg"
                    dups = f"{folder}IMG_{album:02d}_{i:04d}.jpg.supplemental-metadata(1).json"
                    entries.extend((dup, dups))
                    media_list.append(dup)
            # 50 unmatched files per album (e.g. screenshots / WhatsApp without sidecars -> triggers Step 5 borrowing!)
            for u in range(50):
                um = f"{folder}UNMATCHED_{u:04d}.jpg"
                entries.append(um)
                media_list.append(um)

        # Baseline O(M*S) matching (using baseline quadratic Step 5)
        def run_baseline_match() -> int:
            os.environ["TAKEOUT_DISABLE_RUST"] = "1"
            idx = fixer.SidecarIndex(entries, titles, borrow=True)
            total = 0
            for d in idx._dirs.values():
                res = _baseline_resolve_directory_quadratic(d, borrow=True)
                total += sum(1 for v in res.values() if v is not None)
            return total

        def run_py_match() -> int:
            os.environ["TAKEOUT_DISABLE_RUST"] = "1"
            idx = fixer.SidecarIndex(entries, titles, borrow=True)
            return sum(1 for m in media_list if idx.match(m) is not None)

        def run_rust_match() -> int:
            os.environ.pop("TAKEOUT_DISABLE_RUST", None)
            idx = fixer.SidecarIndex(entries, titles, borrow=True)
            return sum(1 for m in media_list if idx.match(m) is not None)

        b_match = bench_ms(run_baseline_match, runs=3, warmup=1)
        p_match = bench_ms(run_py_match, runs=3, warmup=1)
        r_match = bench_ms(run_rust_match, runs=5, warmup=1)

        # 2. Local Takeout ZIP reading & JSON parsing (3,000 sidecars + 3,000 media)
        zip_path = tmp / "takeout_part1.zip"
        sample_img = _make_sample_jpeg_with_exif("2024:06:15 12:30:00", pad=64)
        with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            for i in range(3000):
                zf.writestr(f"Takeout/2024/IMG_{i:05d}.jpg", sample_img)
                payload = json.dumps(
                    {
                        "title": f"IMG_{i:05d}.jpg",
                        "description": f"Vacation shot #{i}",
                        "photoTakenTime": {"timestamp": str(1700000000 + i), "formatted": "Nov 2023"},
                        "creationTime": {"timestamp": str(1700000100 + i)},
                        "geoData": {"latitude": 37.7749, "longitude": -122.4194, "altitude": 12.5},
                        "people": [{"name": "Alice"}, {"name": "Bob"}],
                        "url": "https://photos.google.com/example",
                        "googlePhotosOrigin": {"mobileUpload": {"deviceType": "ANDROID_PHONE"}},
                    }
                )
                zf.writestr(f"Takeout/2024/IMG_{i:05d}.jpg.supplemental-metadata.json", payload)

        def run_py_zip() -> int:
            os.environ["TAKEOUT_DISABLE_RUST"] = "1"
            ent, parsed = takeout_accel.read_local_zip_sidecars(zip_path)
            return len(ent) + len(parsed)

        def run_rust_zip() -> int:
            os.environ.pop("TAKEOUT_DISABLE_RUST", None)
            ent, parsed = takeout_accel.read_local_zip_sidecars(zip_path)
            return len(ent) + len(parsed)

        p_zip = bench_ms(run_py_zip, runs=3, warmup=1)
        r_zip = bench_ms(run_rust_zip, runs=5, warmup=1)

        # 3. ZIP Central Directory binary parsing (6,000 entries)
        raw_zip = zip_path.read_bytes()
        import recover_takeout_zip_metadata as recover

        cd_off, cd_size = recover.find_eocd(raw_zip, 0)
        assert cd_off is not None and cd_size is not None
        cd_bytes = raw_zip[cd_off : cd_off + cd_size]

        os.environ["TAKEOUT_DISABLE_RUST"] = "1"
        p_cd = bench_ms(lambda: takeout_accel.parse_central_directory_fast(cd_bytes), runs=5)
        os.environ.pop("TAKEOUT_DISABLE_RUST", None)
        r_cd = bench_ms(lambda: takeout_accel.parse_central_directory_fast(cd_bytes), runs=5)

        # 4. Parallel directory walk + magic-byte content scanner + EXIF date scanner + SHA-256 dedup (2,000 files)
        media_dir = tmp / "media"
        media_dir.mkdir()
        media_paths: list[str] = []
        for i in range(2000):
            # Make 400 duplicate pairs (800 files with shared sizes/bytes) + 1200 unique sizes
            if i < 800:
                blob = _make_sample_jpeg_with_exif("2024:06:15 12:30:00", pad=4096 + (i // 2) * 4)
            else:
                blob = _make_sample_jpeg_with_exif("2024:06:15 12:30:00", pad=8192 + i * 3)
            ext = ".HEIC" if i % 10 == 0 else ".jpg"
            p = media_dir / f"IMG_{i:05d}{ext}"
            p.write_bytes(blob)
            media_paths.append(str(p))

        os.environ["TAKEOUT_DISABLE_RUST"] = "1"
        p_walk = bench_ms(lambda: takeout_accel.walk_media_dir(media_dir), runs=5)
        p_ctype = bench_ms(lambda: takeout_accel.scan_content_suffixes(media_paths), runs=5)
        p_exif = bench_ms(lambda: takeout_accel.scan_jpeg_png_exif_dates(media_paths), runs=5)
        p_dedup = bench_ms(lambda: takeout_accel.deduplicate_sha256(media_paths), runs=5)

        os.environ.pop("TAKEOUT_DISABLE_RUST", None)
        r_walk = bench_ms(lambda: takeout_accel.walk_media_dir(media_dir), runs=5)
        r_ctype = bench_ms(lambda: takeout_accel.scan_content_suffixes(media_paths), runs=5)
        r_exif = bench_ms(lambda: takeout_accel.scan_jpeg_png_exif_dates(media_paths), runs=5)
        r_dedup = bench_ms(lambda: takeout_accel.deduplicate_sha256(media_paths), runs=5)

        summary = {
            "env": {
                "python": platform.python_version(),
                "cpus": os.cpu_count(),
                "arch": platform.machine(),
                "rust_active": takeout_accel.using_rust(),
            },
            "dataset": {
                "matcher_entries": len(entries),
                "matcher_media": len(media_list),
                "zip_entries": 6000,
                "disk_media_files": len(media_paths),
            },
            "benchmarks": {
                "sidecar_match_40_albums": {
                    "baseline_ms": b_match,
                    "opt_python_ms": p_match,
                    "rust_ms": r_match,
                    "speedup_vs_baseline": round(b_match / max(r_match, 1e-6), 2),
                },
                "read_local_zip_3000_jsons": {
                    "baseline_ms": p_zip,
                    "opt_python_ms": p_zip,
                    "rust_ms": r_zip,
                    "speedup_vs_baseline": round(p_zip / max(r_zip, 1e-6), 2),
                },
                "parse_zip_central_dir_6000": {
                    "baseline_ms": p_cd,
                    "opt_python_ms": p_cd,
                    "rust_ms": r_cd,
                    "speedup_vs_baseline": round(p_cd / max(r_cd, 1e-6), 2),
                },
                "walk_media_dir_2000": {
                    "baseline_ms": p_walk,
                    "opt_python_ms": p_walk,
                    "rust_ms": r_walk,
                    "speedup_vs_baseline": round(p_walk / max(r_walk, 1e-6), 2),
                },
                "scan_content_suffixes_2000": {
                    "baseline_ms": p_ctype,
                    "opt_python_ms": p_ctype,
                    "rust_ms": r_ctype,
                    "speedup_vs_baseline": round(p_ctype / max(r_ctype, 1e-6), 2),
                },
                "scan_exif_dates_2000": {
                    "baseline_ms": p_exif,
                    "opt_python_ms": p_exif,
                    "rust_ms": r_exif,
                    "speedup_vs_baseline": round(p_exif / max(r_exif, 1e-6), 2),
                },
                "deduplicate_sha256_2000": {
                    "baseline_ms": p_dedup,
                    "opt_python_ms": p_dedup,
                    "rust_ms": r_dedup,
                    "speedup_vs_baseline": round(p_dedup / max(r_dedup, 1e-6), 2),
                },
            },
        }
        print(json.dumps(summary, indent=2))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()
