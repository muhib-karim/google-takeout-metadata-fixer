"""Parity, corner-case, and resilience tests for `takeout_fast` and Ponytail fixes."""

from __future__ import annotations

import struct
import zipfile
from pathlib import Path

import pytest

import google_takeout_metadata_fixer as fixer
import recover_takeout_zip_metadata as recover
import takeout_accel
from tests.takeout_fixtures import make_jpeg_bytes, make_png_bytes, sidecar, write_zip


def test_sidecar_matcher_rust_vs_python_parity(monkeypatch: pytest.MonkeyPatch) -> None:
    entries = [
        "Takeout/2023/photo.jpg",
        "Takeout/2023/photo.jpg.supplemental-metadata.json",
        "Takeout/2023/photo(1).jpg",
        "Takeout/2023/photo.jpg.supplemental-metadata(1).json",
        "Takeout/2023/photo-edited.jpg",
        "Takeout/2023/photo-modifié.jpg",
        "Takeout/2023/photo-編集済み.jpg",
        "Takeout/2023/live.heic",
        "Takeout/2023/live.mp4",
        "Takeout/2023/live.heic.supple.json",
        "Takeout/2023/a_very_long_filename_exceeding_forty_six_characters_alpha.jpg",
        "Takeout/2023/a_very_long_filename_exceeding_forty_six_characters_beta.jpg",
        "Takeout/2023/a_very_long_filename_exceeding_forty_six_chara.json",
        "Takeout/2023/orphan(2).jpg",
        "Takeout/2023/orphan.jpg.supplemental-metadata.json",
        "Takeout/2024/old.jpg",
        "Takeout/2024/old.json",
        "Takeout/2024/dup(1).png",
        "Takeout/2024/dup.png(1).json",
        "Takeout/2024/missing.jpg",
    ]
    # Pad beyond 256 entries so bulk Rayon path is also exercised
    for i in range(140):
        entries.append(f"Takeout/Bulk/IMG_{i:04d}.jpg")
        entries.append(f"Takeout/Bulk/IMG_{i:04d}.jpg.supplemental-metadata.json")
    titles = {
        "Takeout/2023/a_very_long_filename_exceeding_forty_six_chara.json": (
            "a_very_long_filename_exceeding_forty_six_characters_beta.jpg"
        )
    }
    media = [e for e in entries if fixer.is_media(e)]

    for borrow in (True, False):
        monkeypatch.delenv("TAKEOUT_DISABLE_RUST", raising=False)
        idx_rust = fixer.SidecarIndex(entries, titles, borrow=borrow)
        rust_map = {m: idx_rust.match(m) for m in media}

        monkeypatch.setenv("TAKEOUT_DISABLE_RUST", "1")
        idx_py = fixer.SidecarIndex(entries, titles, borrow=borrow)
        py_map = {m: idx_py.match(m) for m in media}

        assert rust_map == py_map
        if borrow:
            assert rust_map["Takeout/2023/orphan(2).jpg"] == "Takeout/2023/orphan.jpg.supplemental-metadata.json"
        else:
            assert rust_map["Takeout/2023/orphan(2).jpg"] is None


def test_zip_sidecar_reader_and_central_dir_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    zp = tmp_path / "takeout.zip"
    write_zip(
        zp,
        {
            "Takeout/a.jpg": make_jpeg_bytes(),
            "Takeout/a.jpg.supplemental-metadata.json": sidecar(1700000000, title="a.jpg", lat=37.77, lng=-122.42),
            "Takeout/b.png": make_png_bytes(),
            "Takeout/b.png.json": sidecar(1700000100, title="b.png", description="hello"),
            "Takeout/bad.json": b"not valid json",
        },
    )

    monkeypatch.delenv("TAKEOUT_DISABLE_RUST", raising=False)
    r_entries, r_parsed = takeout_accel.read_local_zip_sidecars(zp)

    monkeypatch.setenv("TAKEOUT_DISABLE_RUST", "1")
    p_entries, p_parsed = takeout_accel.read_local_zip_sidecars(zp)

    assert r_entries == p_entries
    assert r_parsed == p_parsed
    assert "Takeout/bad.json" not in r_parsed

    # Central directory parser parity
    raw_zip = zp.read_bytes()
    with zipfile.ZipFile(zp, "r") as zf:
        expected_names = [i.filename for i in zf.infolist()]
    cd_off, cd_size = recover.find_eocd(raw_zip, 0)
    assert cd_off is not None and cd_size is not None
    cd_bytes = raw_zip[cd_off : cd_off + cd_size]

    monkeypatch.delenv("TAKEOUT_DISABLE_RUST", raising=False)
    r_cd = recover.parse_central_directory(cd_bytes)
    monkeypatch.setenv("TAKEOUT_DISABLE_RUST", "1")
    p_cd = recover.parse_central_directory(cd_bytes)
    assert r_cd == p_cd
    assert [e["name"] for e in r_cd] == expected_names


def test_scanner_content_types_exif_and_dedup_parity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Build minimal JPEG with APP1 Exif DateTimeOriginal
    tiff = (
        b"II"
        + struct.pack("<HI", 42, 8)
        + struct.pack("<HHHIII", 1, 0x8769, 4, 1, 26, 0)
        + struct.pack("<HHHIII", 1, 0x9003, 2, 20, 44, 0)
        + b"2024:05:06 07:08:09\x00"
    )
    seg = struct.pack(">H", 2 + 6 + len(tiff)) + b"Exif\x00\x00" + tiff
    jpg_with_exif = b"\xff\xd8\xff\xe1" + seg + b"\xff\xd9"

    p1 = tmp_path / "photo1.jpg"
    p2 = tmp_path / "photo2.jpg"
    p3 = tmp_path / "mislabelled.HEIC"
    p4 = tmp_path / "plain.png"
    p1.write_bytes(jpg_with_exif)
    p2.write_bytes(jpg_with_exif)
    p3.write_bytes(make_jpeg_bytes())
    p4.write_bytes(make_png_bytes())
    paths = [p1, p2, p3, p4]

    monkeypatch.delenv("TAKEOUT_DISABLE_RUST", raising=False)
    r_walk = takeout_accel.walk_media_dir(tmp_path)
    r_suf = takeout_accel.scan_content_suffixes(paths)
    r_exif = takeout_accel.scan_jpeg_png_exif_dates(paths)
    r_dup = takeout_accel.deduplicate_sha256(paths)

    monkeypatch.setenv("TAKEOUT_DISABLE_RUST", "1")
    p_walk = takeout_accel.walk_media_dir(tmp_path)
    p_suf = takeout_accel.scan_content_suffixes(paths)
    p_exif = takeout_accel.scan_jpeg_png_exif_dates(paths)
    p_dup = takeout_accel.deduplicate_sha256(paths)

    assert r_walk == p_walk
    assert r_suf == p_suf == [None, None, ".jpg", None]
    assert r_exif == p_exif
    assert r_exif[0][1] == "2024:05:06 07:08:09"
    assert r_dup == p_dup == [[str(p1), str(p2)]]


def test_strip_last_index_corner_cases() -> None:
    assert fixer._strip_last_index("photo.jpg") == ("photo.jpg", None)
    assert fixer._strip_last_index("photo(2).jpg") == ("photo.jpg", 2)
    assert fixer._strip_last_index("a(1)(3).jpg") == ("a(1).jpg", 3)
    assert fixer._strip_last_index("a(1) (note).jpg") == ("a (note).jpg", 1)
    assert fixer._strip_last_index("a(note).jpg") == ("a(note).jpg", None)
