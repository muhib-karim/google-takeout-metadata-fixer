"""Files whose extension does not match their content, such as a JPEG named .HEIC.

Takeout exports contain such files: on one real export, 12% of the photos were JPEGs named
.HEIC or .png. ExifTool refuses to write them under that name, so they are written through
a correctly named copy and keep their own name.
"""

from __future__ import annotations

import sys

import pytest

import extract_takeout_media as extractor
import google_takeout_metadata_fixer as fixer
from tests.conftest import read_tags
from tests.takeout_fixtures import make_jpeg_bytes, make_mp4_bytes, make_png_bytes, sidecar, write_zip

DATE = "2020:09:13 12:26:40"
HEIC_HEAD = b"\x00\x00\x00\x18ftypheic\x00\x00\x00\x00mif1heic"


@pytest.mark.parametrize(
    ("name", "content", "expected"),
    [
        ("IMG_1.HEIC", make_jpeg_bytes(), ".jpg"),
        ("IMG_1.heif", make_jpeg_bytes(), ".jpg"),
        ("shot.png", make_jpeg_bytes(), ".jpg"),
        ("shot.jpg", make_png_bytes(), ".png"),
        ("IMG_1.jpg", HEIC_HEAD, ".heic"),
        ("anim.jpg", b"GIF89a" + b"\x00" * 10, ".gif"),
        ("pic.png", b"RIFF\x00\x00\x00\x00WEBPVP8 ", ".webp"),
        # the name fits the content
        ("IMG_1.jpg", make_jpeg_bytes(), None),
        ("IMG_1.JPEG", make_jpeg_bytes(), None),
        ("IMG_1.HEIC", HEIC_HEAD, None),
        ("shot.png", make_png_bytes(), None),
        # not a still image this check knows, or content it does not recognise
        ("clip.mp4", make_jpeg_bytes(), None),
        ("clip.mov", make_mp4_bytes(), None),
        ("IMG_1.heic", b"\x00\x00\x00\x18ftypavif", None),
        ("IMG_1.jpg", b"not an image", None),
        ("IMG_1.jpg", b"", None),
    ],
)
def test_content_suffix(tmp_path, name, content, expected):
    path = tmp_path / name
    path.write_bytes(content)
    assert fixer.content_suffix(path) == expected


def test_missing_file_has_no_content_suffix(tmp_path):
    assert fixer.content_suffix(tmp_path / "gone.HEIC") is None


@pytest.mark.exiftool
@pytest.mark.parametrize(("name", "content"), [("IMG_1.HEIC", make_jpeg_bytes()), ("shot.png", make_jpeg_bytes()),
                                               ("shot.jpg", make_png_bytes())])
def test_mislabelled_image_is_written_and_keeps_its_name(tmp_path, name, content):
    # Regression: ExifTool answered "Not a valid HEIC (looks more like a JPEG)" and nothing was written
    target = tmp_path / name
    target.write_bytes(content)
    metadata = {"datetime": DATE, "latitude": -12.5, "longitude": -34.25, "description": "Café 写真"}

    [result] = fixer.apply_metadata_batch([(target, metadata)])

    assert result.status == "written", result.message
    assert sorted(p.name for p in tmp_path.iterdir()) == [name]  # no copy or work folder left behind
    assert fixer.image_kind(target.read_bytes()[:16]) == fixer.image_kind(content[:16])
    tags = read_tags(target, "-DateTimeOriginal", "-Composite:GPSPosition", "-XMP-dc:Description")
    assert next(v for k, v in tags.items() if k.endswith(":DateTimeOriginal")) == DATE
    assert [float(v) for v in tags["Composite:GPSPosition"].split()] == pytest.approx([-12.5, -34.25])
    assert tags["XMP-dc:Description"] == "Café 写真"


@pytest.mark.exiftool
def test_mislabelled_image_exiftool_cannot_write_is_left_unchanged(tmp_path):
    target = tmp_path / "IMG_1.HEIC"
    broken = b"\xff\xd8\xff\xe0 a JPEG start and nothing else"
    target.write_bytes(broken)
    [result] = fixer.apply_metadata_batch([(target, {"datetime": DATE})])
    assert result.status == "failed" and result.message
    assert target.read_bytes() == broken
    assert sorted(p.name for p in tmp_path.iterdir()) == ["IMG_1.HEIC"]


@pytest.mark.exiftool
def test_mislabelled_and_ordinary_files_in_one_batch(tmp_path, jpeg_bytes):
    files = {"a.jpg": jpeg_bytes, "b.HEIC": jpeg_bytes, "c.png": make_png_bytes(), "d.png": jpeg_bytes}
    for name, content in files.items():
        (tmp_path / name).write_bytes(content)
    results = fixer.apply_metadata_batch([(tmp_path / n, {"datetime": DATE}) for n in files])
    assert [r.status for r in results] == ["written"] * 4
    for name in files:
        tags = read_tags(tmp_path / name, "-DateTimeOriginal")
        assert next(v for k, v in tags.items() if k.endswith(":DateTimeOriginal")) == DATE, name


@pytest.mark.exiftool
def test_extractor_writes_a_jpeg_named_heic(tmp_path, monkeypatch, capsys, jpeg_bytes):
    album = "Takeout/Google Photos/Album/"
    (tmp_path / "zips").mkdir()
    write_zip(tmp_path / "zips" / "takeout-001.zip", {
        album + "IMG_0001.HEIC": jpeg_bytes,
        album + "IMG_0001.HEIC.supplemental-metadata.json": sidecar(timestamp=1600000000),
    })
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["prog", str(tmp_path / "zips"), "--output", str(tmp_path / "out")])
    extractor.main()
    assert "1 fixed, 0 no-metadata, 0 errors" in capsys.readouterr().out
    assert sorted(p.name for p in (tmp_path / "out").iterdir()) == ["IMG_0001.HEIC"]
    assert read_tags(tmp_path / "out" / "IMG_0001.HEIC", "-ExifIFD:DateTimeOriginal")["ExifIFD:DateTimeOriginal"] == DATE


@pytest.mark.exiftool
def test_fixer_removes_work_folders_left_by_a_killed_run(tmp_path, monkeypatch, capsys, jpeg_bytes):
    out, zips = tmp_path / "out", tmp_path / "zips"
    out.mkdir()
    zips.mkdir()
    write_zip(zips / "takeout-001.zip", {"Takeout/Google Photos/A/a.jpg": jpeg_bytes})
    (out / "a.jpg").write_bytes(jpeg_bytes)
    stale = out / (fixer.WRITE_PREFIX + "abc123")
    stale.mkdir()
    (stale / "a.jpg").write_bytes(jpeg_bytes)
    monkeypatch.chdir(tmp_path)

    monkeypatch.setattr(sys, "argv", ["prog", "--output", str(out), "--local-zips", str(zips), "--dry-run"])
    fixer.main()
    assert stale.exists()  # a dry run changes nothing

    monkeypatch.setattr(sys, "argv", ["prog", "--output", str(out), "--local-zips", str(zips)])
    fixer.main()
    assert not stale.exists()
