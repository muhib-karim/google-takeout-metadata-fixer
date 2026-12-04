"""Multi-part exports: a media file and its sidecar in different zips of the same export.

Takeout splits a large export into several zips and does not keep a photo and its sidecar
together. On a real 8-part export most sidecars were in another zip from their photo, so
matching within one zip found nothing for those files, and the borrowing rule gave some of
Google's numbered duplicates the sidecar of a sibling whose file was in another part.
"""

from __future__ import annotations

import json
import shutil
import sys

import pytest

import extract_takeout_media as extractor
import google_takeout_metadata_fixer as fixer
from tests.conftest import read_tags
from tests.fake_adb import FakeAdb
from tests.takeout_fixtures import make_jpeg_bytes, make_png_bytes, sidecar, write_zip

ALBUM = "Takeout/Google Photos/Album/"
SIDE = ".supplemental-metadata"

# media file -> (zip part holding the media, zip part holding its sidecar, sidecar name, timestamp)
LAYOUT = {
    "IMG_1.jpg": (1, 2, f"IMG_1.jpg{SIDE}.json", 1_500_000_000),
    "IMG_2.jpg": (2, 1, f"IMG_2.jpg{SIDE}.json", 1_510_000_000),
    # Google duplicates whose own sidecars sit in the other part: per zip, each one
    # "borrowed" the sidecar of the other, whose file was not in its zip.
    "image(1).png": (2, 1, f"image.png{SIDE}(1).json", 1_520_000_000),
    "image(2).png": (1, 2, f"image.png{SIDE}(2).json", 1_530_000_000),
    "IMG_3.jpg": (2, 1, f"IMG_3.jpg{SIDE}.json", 1_540_000_000),
    "IMG_3(1).jpg": (1, 2, f"IMG_3.jpg{SIDE}(1).json", 1_550_000_000),
    "IMG_4.jpg": (1, 1, f"IMG_4.jpg{SIDE}.json", 1_560_000_000),
}
NO_SIDECAR = "lonely.jpg"  # in part 1, with no sidecar anywhere


def _content(name):
    return make_png_bytes() if name.endswith(".png") else make_jpeg_bytes(name.encode())


def _expected_date(name):
    return fixer._timestamp_to_exif(LAYOUT[name][3])


def _export(tmp_path, *, with_output=True):
    """Two zip parts in tmp_path/zips and, optionally, the extracted files in tmp_path/out."""
    parts: dict[int, dict[str, object]] = {1: {ALBUM + NO_SIDECAR: _content(NO_SIDECAR)}, 2: {}}
    for name, (media_part, sidecar_part, sidecar_name, ts) in LAYOUT.items():
        parts[media_part][ALBUM + name] = _content(name)
        parts[sidecar_part][ALBUM + sidecar_name] = sidecar(timestamp=ts, title=name.replace("(1)", "").replace("(2)", ""))
    zips = tmp_path / "zips"
    zips.mkdir()
    for number, members in parts.items():
        write_zip(zips / f"takeout-20240101T000000Z-00{number}.zip", members)
    out = tmp_path / "out"
    out.mkdir()
    if with_output:
        for name in [*LAYOUT, NO_SIDECAR]:
            (out / name).write_bytes(_content(name))
    return zips, out


def _png_safe_dates(out):
    """Capture times read back, wherever ExifTool put them for the file type."""
    found = {}
    for name in [*LAYOUT, NO_SIDECAR]:
        tags = read_tags(out / name, "-DateTimeOriginal")
        found[name] = next((v for k, v in tags.items() if k.endswith(":DateTimeOriginal")), None)
    return found


EXPECTED = {**{name: _expected_date(name) for name in LAYOUT}, NO_SIDECAR: None}


# --- matching ----------------------------------------------------------------------------


def test_every_file_gets_its_own_sidecar_from_any_part(tmp_path, capsys):
    zips, _ = _export(tmp_path, with_output=False)
    export = fixer.read_export([(p.name, str(p)) for p in sorted(zips.iterdir())], local=True)
    assert export.complete
    for name, (_, _, sidecar_name, _) in LAYOUT.items():
        assert export.index.match(ALBUM + name) == ALBUM + sidecar_name, name
    assert export.index.match(ALBUM + NO_SIDECAR) is None


def test_nothing_is_borrowed_while_a_part_is_missing(tmp_path, capsys):
    # The owner of a borrowable sidecar may be in the zip that could not be read
    zips, _ = _export(tmp_path, with_output=False)
    part1, part2 = sorted(zips.iterdir())
    part2.write_bytes(b"an interrupted download")
    export = fixer.read_export([(p.name, str(p)) for p in (part1, part2)], local=True)
    assert export.unreadable == [part2.name] and not export.complete
    assert [export.index.match(ALBUM + n) for n in ("image(2).png", "IMG_3(1).jpg")] == [None, None]
    assert export.index.match(ALBUM + "IMG_4.jpg") == ALBUM + LAYOUT["IMG_4.jpg"][2]


def test_a_sidecar_is_read_from_the_part_that_holds_it(tmp_path, capsys):
    zips, _ = _export(tmp_path, with_output=False)
    part1, part2 = sorted(p.name for p in zips.iterdir())
    export = fixer.read_export([(p.name, str(p)) for p in sorted(zips.iterdir())], local=True)
    entry = ALBUM + LAYOUT["IMG_1.jpg"][2]  # stored in part 2
    assert export.parsed_for(part1)[entry]["photoTakenTime"]["timestamp"] == str(LAYOUT["IMG_1.jpg"][3])
    assert json.loads(export.read_sidecar(part1, entry))["photoTakenTime"]["timestamp"] == str(LAYOUT["IMG_1.jpg"][3])
    assert export.read_sidecar(part2, ALBUM + "missing.json") == b""


def test_only_the_fields_that_are_used_are_kept_in_memory():
    full = sidecar(timestamp=1_600_000_000, lat=-33.86, lng=151.21, alt=5, description="d", people=["A"], title="t.jpg")
    full["geoDataExif"] = {"latitude": 1.5, "longitude": 2.5, "altitude": 3, "latitudeSpan": 0, "longitudeSpan": 0}
    full.update(favorited=True, url="https://photos.example.invalid/x", imageViews="12",
                googlePhotosOrigin={"mobileUpload": {"deviceType": "ANDROID_PHONE"}},
                creationTime={"timestamp": "1700000000", "formatted": "14 Nov 2023"})
    full["photoTakenTime"]["formatted"] = "13 Sep 2020"
    slim = fixer.slim_sidecar(full)
    assert fixer.parse_takeout_json(slim) == fixer.parse_takeout_json(full)
    assert "url" not in slim and "formatted" not in slim["photoTakenTime"]
    no_taken_time = {"creationTime": {"timestamp": "1700000000"}}
    assert fixer.parse_takeout_json(fixer.slim_sidecar(no_taken_time)) == fixer.parse_takeout_json(no_taken_time)


# --- the fixer ---------------------------------------------------------------------------


def _fix(monkeypatch, capsys, tmp_path, argv):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["prog", "--output", str(tmp_path / "out"), *argv])
    fixer.main()
    return capsys.readouterr().out


@pytest.mark.exiftool
def test_fixer_finds_sidecars_in_other_parts_of_a_local_export(tmp_path, monkeypatch, capsys):
    # Regression: only 1 file of 7 got metadata, and image(1).png and IMG_3(1).jpg got a sibling's
    zips, out = _export(tmp_path)
    output = _fix(monkeypatch, capsys, tmp_path, ["--local-zips", str(zips)])
    assert "fixed=4 no_json=1" in output and "fixed=3 no_json=0" in output
    assert _png_safe_dates(out) == EXPECTED


@pytest.mark.exiftool
def test_fixer_dry_run_counts_the_sidecars_of_other_parts(tmp_path, monkeypatch, capsys):
    zips, out = _export(tmp_path)
    output = _fix(monkeypatch, capsys, tmp_path, ["--local-zips", str(zips), "--dry-run"])
    assert "fixed=4 no_json=1" in output and "fixed=3 no_json=0" in output
    assert not (tmp_path / fixer.PROGRESS_FILE).exists()


@pytest.mark.exiftool
def test_fixer_finds_sidecars_in_other_parts_over_adb(tmp_path, monkeypatch, capsys):
    zips, out = _export(tmp_path)
    FakeAdb({f"/sdcard/Download/{p.name}": p for p in zips.iterdir()}).install(monkeypatch)
    output = _fix(monkeypatch, capsys, tmp_path, ["--phone-dir", "/sdcard/Download"])
    assert "fixed=4 no_json=1" in output and "fixed=3 no_json=0" in output
    assert _png_safe_dates(out) == EXPECTED


@pytest.mark.exiftool
def test_files_whose_sidecar_may_be_in_an_unreadable_part_are_left_for_the_next_run(tmp_path, monkeypatch, capsys):
    zips, out = _export(tmp_path)
    part1, part2 = sorted(zips.iterdir())
    good = part2.read_bytes()
    part2.write_bytes(b"an interrupted download")

    output = _fix(monkeypatch, capsys, tmp_path, ["--local-zips", str(zips)])
    assert "FAILED" in output and "2 zip(s) were not finished" in output
    assert "fixed=1 no_json=0" in output and "no_result=4" in output
    progress = json.loads((tmp_path / fixer.PROGRESS_FILE).read_text())
    assert progress["completed_zips"] == []
    # Of part 1 only IMG_4.jpg, whose sidecar is in part 1 too, was written. Nothing was
    # recorded for the others: their sidecar may be in part 2. Part 2 itself was not read.
    assert [k.rsplit("/", 1)[1] for k in progress["processed_entries"]] == ["IMG_4.jpg"]
    assert _png_safe_dates(out) == {**dict.fromkeys(EXPECTED), "IMG_4.jpg": EXPECTED["IMG_4.jpg"]}

    part2.write_bytes(good)
    output = _fix(monkeypatch, capsys, tmp_path, ["--local-zips", str(zips)])
    assert "fixed=3 no_json=1 no_match=0 skip=1" in output and "fixed=3 no_json=0" in output
    assert json.loads((tmp_path / fixer.PROGRESS_FILE).read_text())["completed_zips"] == [part1.name, part2.name]
    assert _png_safe_dates(out) == EXPECTED


@pytest.mark.exiftool
def test_finished_parts_are_still_read_for_their_sidecars(tmp_path, monkeypatch, capsys):
    zips, out = _export(tmp_path)
    part1, part2 = sorted(p.name for p in zips.iterdir())
    (tmp_path / fixer.PROGRESS_FILE).write_text(json.dumps({"completed_zips": [part1], "processed_entries": []}))
    output = _fix(monkeypatch, capsys, tmp_path, ["--local-zips", str(zips)])
    assert f"SKIP (already done): {part1}" in output and "fixed=3 no_json=0" in output
    dates = _png_safe_dates(out)
    assert {n: dates[n] for n in LAYOUT if LAYOUT[n][0] == 2} == {n: EXPECTED[n] for n in LAYOUT if LAYOUT[n][0] == 2}


@pytest.mark.exiftool
def test_nothing_is_read_when_every_zip_is_done(tmp_path, monkeypatch, capsys):
    zips, _ = _export(tmp_path)
    names = sorted(p.name for p in zips.iterdir())
    (tmp_path / fixer.PROGRESS_FILE).write_text(json.dumps({"completed_zips": names, "processed_entries": []}))
    monkeypatch.setattr(fixer, "read_export", lambda *a, **k: pytest.fail("the zips were read"))
    output = _fix(monkeypatch, capsys, tmp_path, ["--local-zips", str(zips)])
    assert output.count("SKIP (already done)") == 2


# --- the extractor -----------------------------------------------------------------------


def _extract(monkeypatch, capsys, tmp_path, *argv):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(sys, "argv", ["prog", *argv, "--output", str(tmp_path / "out")])
    extractor.main()
    return capsys.readouterr().out


@pytest.mark.exiftool
def test_extractor_finds_sidecars_in_other_parts(tmp_path, monkeypatch, capsys):
    zips, out = _export(tmp_path, with_output=False)
    output = _extract(monkeypatch, capsys, tmp_path, str(zips))
    assert "4 fixed, 1 no-metadata, 0 errors" in output and "3 fixed, 0 no-metadata, 0 errors" in output
    assert _png_safe_dates(out) == EXPECTED


@pytest.mark.exiftool
def test_extractor_in_adb_mode_reads_sidecars_on_the_phone_first(tmp_path, monkeypatch, capsys):
    zips, out = _export(tmp_path, with_output=False)
    remote = {f"/sdcard/Takeout/{p.name}": p for p in zips.iterdir()}
    adb = FakeAdb(remote).install(monkeypatch)
    monkeypatch.setattr(extractor, "adb_pull", lambda source, target: bool(shutil.copyfile(remote[source], target)))
    output = _extract(monkeypatch, capsys, tmp_path, "--adb", "/sdcard/Takeout")
    assert "4 fixed, 1 no-metadata, 0 errors" in output and "3 fixed, 0 no-metadata, 0 errors" in output
    assert _png_safe_dates(out) == EXPECTED
    assert any("unzip -l" in c for c in adb.shell_commands)


@pytest.mark.exiftool
def test_extractor_in_adb_mode_falls_back_to_the_pulled_copy(tmp_path, monkeypatch, capsys):
    # A phone whose unzip cannot list the zips: each zip's own sidecars still come from its local copy
    zips, out = _export(tmp_path, with_output=False)
    remote = {f"/sdcard/Takeout/{p.name}": p for p in zips.iterdir()}
    adb = FakeAdb(remote).install(monkeypatch)
    adb.fail.add("list")
    monkeypatch.setattr(extractor, "adb_pull", lambda source, target: bool(shutil.copyfile(remote[source], target)))
    output = _extract(monkeypatch, capsys, tmp_path, "--adb", "/sdcard/Takeout")
    assert "FAILED" in output and "0 errors" in output
    assert sorted(p.name for p in out.iterdir()) == sorted([*LAYOUT, NO_SIDECAR])
    # Part 1 is extracted first, while part 2 is still unknown: only IMG_4.jpg, whose sidecar
    # is in part 1 itself, gets metadata, and nothing is borrowed. Part 2 then finds all of its sidecars.
    dates = _png_safe_dates(out)
    assert {n: dates[n] for n in LAYOUT if LAYOUT[n][0] == 1} == {**{n: None for n in LAYOUT if LAYOUT[n][0] == 1}, "IMG_4.jpg": EXPECTED["IMG_4.jpg"]}
    assert {n: dates[n] for n in LAYOUT if LAYOUT[n][0] == 2} == {n: EXPECTED[n] for n in LAYOUT if LAYOUT[n][0] == 2}
