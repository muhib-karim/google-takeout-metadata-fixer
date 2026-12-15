"""Optional native Rust accelerator (`takeout_fast`) with 100%-parity pure-Python fallback.

Set `TAKEOUT_DISABLE_RUST=1` (or `GTMF_DISABLE_RUST=1`) to force the pure-Python engine.
"""

from __future__ import annotations

import hashlib
import importlib
import json
import os
import struct
import zipfile
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

_RUST_MOD: Any | None = None
try:
    _RUST_MOD = importlib.import_module("takeout_fast")
except ImportError:  # pragma: no cover
    _RUST_MOD = None

_IMAGE_KIND_BY_SUFFIX = {
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".png": "png",
    ".gif": "gif",
    ".webp": "webp",
    ".heic": "heif",
    ".heif": "heif",
}
_SUFFIX_BY_IMAGE_KIND = {
    "jpeg": ".jpg",
    "png": ".png",
    "gif": ".gif",
    "webp": ".webp",
    "heif": ".heic",
}
_HEIF_BRANDS = (b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1")
_MEDIA_EXTENSIONS = frozenset(
    (
        ".jpg",
        ".jpeg",
        ".png",
        ".gif",
        ".bmp",
        ".tiff",
        ".tif",
        ".webp",
        ".heic",
        ".heif",
        ".raw",
        ".cr2",
        ".nef",
        ".arw",
        ".mp4",
        ".mov",
        ".avi",
        ".mkv",
        ".3gp",
        ".m4v",
        ".webm",
    )
)


def rust_disabled() -> bool:
    for var in ("TAKEOUT_DISABLE_RUST", "GTMF_DISABLE_RUST"):
        if os.environ.get(var, "").strip().lower() in ("1", "true", "yes", "on"):
            return True
    return False


def using_rust() -> bool:
    return _RUST_MOD is not None and not rust_disabled()


def is_media_fast(name: str) -> bool:
    """Fast string-only check matching `Path(name).suffix.lower() in MEDIA_EXTENSIONS`."""
    slash = name.rfind("/")
    base = name[slash + 1 :] if slash >= 0 else name
    dot = base.rfind(".")
    if dot <= 0 or dot + 1 >= len(base):
        return False
    # Reject leading-dot-only names like ".jpg" or "..jpg"
    if not any(ch != "." for ch in base[:dot]):
        return False
    return base[dot:].lower() in _MEDIA_EXTENSIONS


def image_kind_bytes(head: bytes) -> str | None:
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith((b"GIF87a", b"GIF89a")):
        return "gif"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    if head[4:8] == b"ftyp" and head[8:12] in _HEIF_BRANDS:
        return "heif"
    return None


def resolve_all_sidecars(
    entries: Sequence[str], titles: Mapping[str, str], *, borrow: bool = True
) -> dict[str, str] | None:
    """Resolve all directories in parallel in Rust; returns None when Rust is disabled."""
    if not using_rust():
        return None
    assert _RUST_MOD is not None
    clean_titles = {k: v for k, v in titles.items() if isinstance(v, str)}
    res: dict[str, str] = _RUST_MOD.resolve_all_sidecars(list(entries), clean_titles, borrow)
    return res


def resolve_directory_sidecars(
    media: Sequence[str],
    sidecars: Sequence[str],
    titles: Mapping[str, str],
    *,
    borrow: bool = True,
) -> dict[str, str] | None:
    """Resolve one album directory in Rust; returns None when Rust is disabled."""
    if not using_rust():
        return None
    assert _RUST_MOD is not None
    clean_titles = {k: v for k, v in titles.items() if isinstance(v, str)}
    res: dict[str, str] = _RUST_MOD.resolve_directory_sidecars(
        list(media), list(sidecars), clean_titles, borrow
    )
    return res


def walk_media_dir(root: str | os.PathLike[str], *, recursive: bool = False) -> list[tuple[str, str, int]]:
    """List media files in `root` as sorted `(name, full_path, size)` tuples."""
    root_str = os.fspath(root)
    if using_rust():
        assert _RUST_MOD is not None
        res: list[tuple[str, str, int]] = _RUST_MOD.walk_media_dir(root_str, recursive)
        return res

    if not os.path.isdir(root_str):
        raise OSError(f"not a directory: {root_str}")
    out: list[tuple[str, str, int]] = []
    stack: list[tuple[str, int]] = [(root_str, 0)]
    while stack:
        cur, depth = stack.pop()
        try:
            with os.scandir(cur) as it:
                entries = list(it)
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.is_symlink():
                    continue
                if entry.is_dir(follow_symlinks=False):
                    if recursive and not entry.name.startswith(".gtmf-"):
                        stack.append((entry.path, depth + 1))
                elif entry.is_file(follow_symlinks=False) and is_media_fast(entry.name):
                    out.append((entry.name, entry.path, entry.stat(follow_symlinks=False).st_size))
            except OSError:
                continue
    out.sort(key=lambda item: (item[0], item[1]))
    return out


def scan_content_suffixes(paths: Sequence[str | os.PathLike[str]]) -> list[str | None]:
    """Detect mislabelled still images (e.g. JPEG named .HEIC) in parallel (Rust) or Python."""
    str_paths = [os.fspath(p) for p in paths]
    if using_rust():
        assert _RUST_MOD is not None
        res: list[str | None] = _RUST_MOD.scan_content_suffixes(str_paths)
        return res

    out: list[str | None] = []
    for p in str_paths:
        named = _IMAGE_KIND_BY_SUFFIX.get(Path(p).suffix.lower())
        if named is None:
            out.append(None)
            continue
        try:
            with open(p, "rb") as fh:
                actual = image_kind_bytes(fh.read(16))
        except OSError:
            out.append(None)
            continue
        out.append(None if (actual is None or actual == named) else _SUFFIX_BY_IMAGE_KIND[actual])
    return out


def parse_central_directory_fast(cd_data: bytes) -> list[dict[str, Any]]:
    """Parse ZIP / Zip64 central directory via Rust zero-copy parser or pure-Python fallback."""
    if using_rust():
        assert _RUST_MOD is not None
        res: list[dict[str, Any]] = _RUST_MOD.parse_central_directory(cd_data)
        return res

    entries: list[dict[str, Any]] = []
    pos = 0
    total = len(cd_data)
    while pos + 46 <= total:
        sig = struct.unpack_from("<I", cd_data, pos)[0]
        if sig != 0x02014B50:
            break
        method = struct.unpack_from("<H", cd_data, pos + 10)[0]
        comp_size = struct.unpack_from("<I", cd_data, pos + 20)[0]
        uncomp_size = struct.unpack_from("<I", cd_data, pos + 24)[0]
        name_len = struct.unpack_from("<H", cd_data, pos + 28)[0]
        extra_len = struct.unpack_from("<H", cd_data, pos + 30)[0]
        comment_len = struct.unpack_from("<H", cd_data, pos + 32)[0]
        local_offset = struct.unpack_from("<I", cd_data, pos + 42)[0]
        name = cd_data[pos + 46 : pos + 46 + name_len].decode("utf-8", errors="replace")
        if comp_size == 0xFFFFFFFF or uncomp_size == 0xFFFFFFFF or local_offset == 0xFFFFFFFF:
            extra_data = cd_data[pos + 46 + name_len : pos + 46 + name_len + extra_len]
            epos = 0
            while epos + 4 <= len(extra_data):
                eid = struct.unpack_from("<H", extra_data, epos)[0]
                esize = struct.unpack_from("<H", extra_data, epos + 2)[0]
                if eid == 0x0001:
                    field_offset = epos + 4
                    limit = epos + 4 + esize
                    if uncomp_size == 0xFFFFFFFF and field_offset + 8 <= limit:
                        uncomp_size = struct.unpack_from("<Q", extra_data, field_offset)[0]
                        field_offset += 8
                    if comp_size == 0xFFFFFFFF and field_offset + 8 <= limit:
                        comp_size = struct.unpack_from("<Q", extra_data, field_offset)[0]
                        field_offset += 8
                    if local_offset == 0xFFFFFFFF and field_offset + 8 <= limit:
                        local_offset = struct.unpack_from("<Q", extra_data, field_offset)[0]
                    break
                epos += 4 + esize
        entries.append(
            {
                "name": name,
                "local_offset": local_offset,
                "comp_size": comp_size,
                "uncomp_size": uncomp_size,
                "method": method,
                "name_len": name_len,
            }
        )
        pos += 46 + name_len + extra_len + comment_len
    return entries


def _slim_py(data: dict[str, Any]) -> dict[str, Any]:
    slim: dict[str, Any] = {}
    for key in ("photoTakenTime", "creationTime"):
        block = data.get(key)
        if isinstance(block, dict) and "timestamp" in block:
            slim[key] = {"timestamp": block["timestamp"]}
    for key in ("geoData", "geoDataExif"):
        block = data.get(key)
        if isinstance(block, dict):
            slim[key] = {k: block[k] for k in ("latitude", "longitude", "altitude") if k in block}
    for key in ("description", "people", "favorited", "title"):
        if key in data:
            slim[key] = data[key]
    return slim


def read_local_zip_sidecars(
    zip_path: str | os.PathLike[str],
) -> tuple[list[tuple[int, str]], dict[str, dict[str, Any]]]:
    """List a local zip and read+slim all JSON sidecars in one pass."""
    path_str = os.fspath(zip_path)
    if using_rust():
        assert _RUST_MOD is not None
        entries, parsed = _RUST_MOD.read_local_zip_sidecars(path_str)
        return list(entries), dict(parsed)

    entries_out: list[tuple[int, str]] = []
    parsed_out: dict[str, dict[str, Any]] = {}
    with zipfile.ZipFile(path_str, "r") as zf:
        for info in zf.infolist():
            if info.is_dir():
                continue
            entries_out.append((info.file_size, info.filename))
            if info.filename.endswith(".json"):
                try:
                    raw = zf.read(info.filename)
                    val = json.loads(raw.decode("utf-8", errors="replace"))
                except (KeyError, OSError, zipfile.BadZipFile, RuntimeError, ValueError):
                    continue
                if isinstance(val, dict):
                    parsed_out[info.filename] = _slim_py(val)
    return entries_out, parsed_out


def _parse_tiff_dto_py(tiff: bytes) -> str | None:
    if len(tiff) < 8:
        return None
    endian = "<" if tiff[:2] == b"II" else (">" if tiff[:2] == b"MM" else "")
    if not endian or struct.unpack_from(endian + "H", tiff, 2)[0] != 42:
        return None
    ifd0 = struct.unpack_from(endian + "I", tiff, 4)[0]
    if ifd0 + 2 > len(tiff):
        return None
    cnt0 = struct.unpack_from(endian + "H", tiff, ifd0)[0]
    exif_off: int | None = None
    for i in range(cnt0):
        e = ifd0 + 2 + i * 12
        if e + 12 > len(tiff):
            break
        if struct.unpack_from(endian + "H", tiff, e)[0] == 0x8769:
            exif_off = struct.unpack_from(endian + "I", tiff, e + 8)[0]
            break
    if exif_off is None or exif_off + 2 > len(tiff):
        return None
    cnt_e = struct.unpack_from(endian + "H", tiff, exif_off)[0]
    for i in range(cnt_e):
        e = exif_off + 2 + i * 12
        if e + 12 > len(tiff):
            break
        if struct.unpack_from(endian + "H", tiff, e)[0] == 0x9003:
            cnt = struct.unpack_from(endian + "I", tiff, e + 4)[0]
            voff = struct.unpack_from(endian + "I", tiff, e + 8)[0]
            raw = tiff[voff : voff + cnt].split(b"\x00", 1)[0]
            text = raw.decode("ascii", errors="ignore").strip()
            if len(text) >= 19:
                return text
    return None


def _scan_one_exif_date_py(path: str) -> str | None:
    try:
        with open(path, "rb") as fh:
            hdr = fh.read(8)
            if len(hdr) < 8:
                return None
            if hdr[:2] == b"\xff\xd8":
                buf = hdr + fh.read(256 * 1024)
                pos = 2
                n = len(buf)
                while pos + 4 <= n:
                    if buf[pos] != 0xFF:
                        break
                    while pos < n and buf[pos] == 0xFF:
                        pos += 1
                    if pos >= n:
                        break
                    marker = buf[pos]
                    pos += 1
                    if marker in (0xDA, 0xD9) or pos + 2 > n:
                        break
                    seg_len = struct.unpack_from(">H", buf, pos)[0]
                    if seg_len < 2 or pos + seg_len > n:
                        break
                    payload = buf[pos + 2 : pos + seg_len]
                    if marker == 0xE1 and payload.startswith(b"Exif\x00\x00"):
                        dt = _parse_tiff_dto_py(payload[6:])
                        if dt:
                            return dt
                    pos += seg_len
            elif hdr == b"\x89PNG\r\n\x1a\n":
                while True:
                    ch = fh.read(8)
                    if len(ch) < 8:
                        break
                    clen = struct.unpack_from(">I", ch, 0)[0]
                    ctype = ch[4:8]
                    if ctype == b"eXIf" and clen <= 256 * 1024:
                        payload = fh.read(clen)
                        fh.read(4)
                        dt = _parse_tiff_dto_py(payload)
                        if dt:
                            return dt
                    elif ctype == b"IEND":
                        break
                    else:
                        fh.seek(clen + 4, os.SEEK_CUR)
    except OSError:
        return None
    return None


def scan_jpeg_png_exif_dates(paths: Sequence[str | os.PathLike[str]]) -> list[tuple[str, str | None]]:
    """Fast streaming EXIF DateTimeOriginal reader for JPEG/PNG files."""
    str_paths = [os.fspath(p) for p in paths]
    if using_rust():
        assert _RUST_MOD is not None
        res: list[tuple[str, str | None]] = _RUST_MOD.scan_jpeg_png_exif_dates(str_paths)
        return res
    return [(p, _scan_one_exif_date_py(p)) for p in str_paths]


def deduplicate_sha256(paths: Iterable[str | os.PathLike[str]]) -> list[list[str]]:
    """Size-bucketed streaming SHA-256 content deduplicator. Returns sorted duplicate path groups."""
    str_paths = [os.fspath(p) for p in paths]
    if using_rust():
        assert _RUST_MOD is not None
        res: list[list[str]] = _RUST_MOD.deduplicate_sha256(str_paths)
        return res

    by_size: defaultdict[int, list[str]] = defaultdict(list)
    for p in str_paths:
        try:
            st = os.stat(p)
            if os.path.isfile(p):
                by_size[st.st_size].append(p)
        except OSError:
            continue

    by_hash: defaultdict[str, list[str]] = defaultdict(list)
    for group in by_size.values():
        if len(group) < 2:
            continue
        for p in group:
            h = hashlib.sha256()
            try:
                with open(p, "rb") as fh:
                    while chunk := fh.read(65536):
                        h.update(chunk)
            except OSError:
                continue
            by_hash[h.hexdigest()].append(p)

    groups = [sorted(g) for g in by_hash.values() if len(g) >= 2]
    groups.sort()
    return groups
