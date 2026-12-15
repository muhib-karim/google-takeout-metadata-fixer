//! Rayon parallel Takeout walker, streaming JPEG/PNG/GIF/WebP/HEIF & ZIP scanner,
//! and size-bucketed SHA-256 content deduplicator.

use crate::matcher::is_media;
use rayon::prelude::*;
use serde_json::{Map, Value};
use sha2::{Digest, Sha256};
use std::collections::HashMap;
use std::fs::{self, File};
use std::io::{BufReader, Read};
use std::path::Path;
use walkdir::WalkDir;
use zip::ZipArchive;

const HEIF_BRANDS: [&[u8; 4]; 8] = [
    b"heic", b"heix", b"heim", b"heis", b"hevc", b"hevx", b"mif1", b"msf1",
];

#[inline]
pub fn image_kind(head: &[u8]) -> Option<&'static str> {
    if head.len() >= 3 && &head[..3] == b"\xff\xd8\xff" {
        return Some("jpeg");
    }
    if head.len() >= 8 && &head[..8] == b"\x89PNG\r\n\x1a\n" {
        return Some("png");
    }
    if head.len() >= 6 && (&head[..6] == b"GIF87a" || &head[..6] == b"GIF89a") {
        return Some("gif");
    }
    if head.len() >= 12 && &head[..4] == b"RIFF" && &head[8..12] == b"WEBP" {
        return Some("webp");
    }
    if head.len() >= 12 && &head[4..8] == b"ftyp" {
        let brand: &[u8] = &head[8..12];
        if HEIF_BRANDS.iter().any(|b| b.as_slice() == brand) {
            return Some("heif");
        }
    }
    None
}

fn named_kind(path: &Path) -> Option<&'static str> {
    let ext = path.extension()?.to_string_lossy().to_ascii_lowercase();
    match ext.as_str() {
        "jpg" | "jpeg" => Some("jpeg"),
        "png" => Some("png"),
        "gif" => Some("gif"),
        "webp" => Some("webp"),
        "heic" | "heif" => Some("heif"),
        _ => None,
    }
}

fn suffix_for_kind(kind: &str) -> &'static str {
    match kind {
        "jpeg" => ".jpg",
        "png" => ".png",
        "gif" => ".gif",
        "webp" => ".webp",
        "heif" => ".heic",
        _ => "",
    }
}

/// Check if a file's magic bytes disagree with its extension.
pub fn content_suffix_one(path: &Path) -> Option<&'static str> {
    let named = named_kind(path)?;
    let mut f = File::open(path).ok()?;
    let mut buf = [0u8; 16];
    let n = f.read(&mut buf).ok()?;
    let actual = image_kind(&buf[..n])?;
    if actual == named {
        None
    } else {
        Some(suffix_for_kind(actual))
    }
}

/// Parallel magic-byte content-type mismatch detection across many media paths.
pub fn scan_content_suffixes(paths: &[String]) -> Vec<Option<&'static str>> {
    paths
        .par_iter()
        .map(|p| content_suffix_one(Path::new(p)))
        .collect()
}

/// Walk a Takeout directory tree (skipping symlinks and `.gtmf-*` staging folders),
/// returning sorted `(filename, full_path, size)` for media files.
pub fn walk_media_dir(root: &Path, recursive: bool) -> Result<Vec<(String, String, u64)>, String> {
    if !root.is_dir() {
        return Err(format!("not a directory: {}", root.display()));
    }
    let max_depth = if recursive { usize::MAX } else { 1 };
    let mut out = Vec::new();
    let walker = WalkDir::new(root)
        .max_depth(max_depth)
        .follow_links(false)
        .into_iter()
        .filter_entry(|e| {
            if e.depth() == 0 {
                return true;
            }
            if e.file_type().is_symlink() {
                return false;
            }
            if e.file_type().is_dir() {
                let name = e.file_name().to_string_lossy();
                if name.starts_with(".gtmf-") {
                    return false;
                }
            }
            true
        });

    for entry in walker.flatten() {
        if entry.depth() == 0 || !entry.file_type().is_file() || entry.file_type().is_symlink() {
            continue;
        }
        let name = entry.file_name().to_string_lossy().to_string();
        if !is_media(&name) {
            continue;
        }
        let sz = entry.metadata().map(|m| m.len()).unwrap_or(0);
        out.push((name, entry.path().to_string_lossy().to_string(), sz));
    }
    out.sort_by(|a, b| a.0.cmp(&b.0).then_with(|| a.1.cmp(&b.1)));
    Ok(out)
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct ZipCdEntry {
    pub name: String,
    pub local_offset: u64,
    pub comp_size: u64,
    pub uncomp_size: u64,
    pub method: u16,
    pub name_len: u16,
}

/// Zero-copy ZIP / Zip64 central directory parser matching `recover_takeout_zip_metadata.parse_central_directory`.
pub fn parse_central_directory(cd: &[u8]) -> Vec<ZipCdEntry> {
    let mut entries = Vec::new();
    let mut pos = 0usize;
    while pos + 46 <= cd.len() {
        let sig = u32::from_le_bytes(cd[pos..pos + 4].try_into().unwrap());
        if sig != 0x0201_4b50 {
            break;
        }
        let method = u16::from_le_bytes(cd[pos + 10..pos + 12].try_into().unwrap());
        let mut comp_size = u32::from_le_bytes(cd[pos + 20..pos + 24].try_into().unwrap()) as u64;
        let mut uncomp_size =
            u32::from_le_bytes(cd[pos + 24..pos + 28].try_into().unwrap()) as u64;
        let name_len = u16::from_le_bytes(cd[pos + 28..pos + 30].try_into().unwrap());
        let extra_len = u16::from_le_bytes(cd[pos + 30..pos + 32].try_into().unwrap());
        let comment_len = u16::from_le_bytes(cd[pos + 32..pos + 34].try_into().unwrap());
        let mut local_offset =
            u32::from_le_bytes(cd[pos + 42..pos + 46].try_into().unwrap()) as u64;

        let name_start = pos + 46;
        let name_end = (name_start + name_len as usize).min(cd.len());
        let name = String::from_utf8_lossy(&cd[name_start..name_end]).into_owned();

        if comp_size == 0xFFFF_FFFF || uncomp_size == 0xFFFF_FFFF || local_offset == 0xFFFF_FFFF {
            let extra_start = name_end;
            let extra_end = (extra_start + extra_len as usize).min(cd.len());
            let extra = &cd[extra_start..extra_end];
            let mut epos = 0usize;
            while epos + 4 <= extra.len() {
                let eid = u16::from_le_bytes(extra[epos..epos + 2].try_into().unwrap());
                let esize = u16::from_le_bytes(extra[epos + 2..epos + 4].try_into().unwrap()) as usize;
                if eid == 0x0001 {
                    let block_end = (epos + 4 + esize).min(extra.len());
                    let mut foff = epos + 4;
                    if uncomp_size == 0xFFFF_FFFF && foff + 8 <= block_end {
                        uncomp_size = u64::from_le_bytes(extra[foff..foff + 8].try_into().unwrap());
                        foff += 8;
                    }
                    if comp_size == 0xFFFF_FFFF && foff + 8 <= block_end {
                        comp_size = u64::from_le_bytes(extra[foff..foff + 8].try_into().unwrap());
                        foff += 8;
                    }
                    if local_offset == 0xFFFF_FFFF && foff + 8 <= block_end {
                        local_offset = u64::from_le_bytes(extra[foff..foff + 8].try_into().unwrap());
                    }
                    break;
                }
                epos += 4 + esize;
            }
        }

        entries.push(ZipCdEntry {
            name,
            local_offset,
            comp_size,
            uncomp_size,
            method,
            name_len,
        });
        pos += 46 + name_len as usize + extra_len as usize + comment_len as usize;
    }
    entries
}

/// Slim a parsed Takeout JSON object to the exact fields consumed by `parse_takeout_json`.
pub fn slim_json_value(val: &Value) -> Option<Value> {
    let obj = val.as_object()?;
    let mut slim = Map::new();
    for key in ["photoTakenTime", "creationTime"] {
        if let Some(Value::Object(block)) = obj.get(key) {
            if let Some(ts) = block.get("timestamp") {
                let mut inner = Map::new();
                inner.insert("timestamp".to_string(), ts.clone());
                slim.insert(key.to_string(), Value::Object(inner));
            }
        }
    }
    for key in ["geoData", "geoDataExif"] {
        if let Some(Value::Object(block)) = obj.get(key) {
            let mut inner = Map::new();
            for field in ["latitude", "longitude", "altitude"] {
                if let Some(v) = block.get(field) {
                    inner.insert(field.to_string(), v.clone());
                }
            }
            slim.insert(key.to_string(), Value::Object(inner));
        }
    }
    for key in ["description", "people", "favorited", "title"] {
        if let Some(v) = obj.get(key) {
            slim.insert(key.to_string(), v.clone());
        }
    }
    Some(Value::Object(slim))
}

/// Read a local Takeout zip: return `(entries: [(size, name)], sidecars: [(name, slim_value)])`.
/// Decompression runs sequentially per zip handle, while JSON parsing & slimming run in parallel via Rayon.
pub type ZipSidecarScan = (Vec<(u64, String)>, Vec<(String, Value)>);

pub fn read_local_zip_listing_and_sidecars(
    zip_path: &Path,
) -> Result<ZipSidecarScan, String> {
    let file = File::open(zip_path).map_err(|e| format!("{e}"))?;
    let mut archive = ZipArchive::new(BufReader::new(file)).map_err(|e| format!("{e}"))?;
    let len = archive.len();
    let mut entries: Vec<(u64, String)> = Vec::with_capacity(len);
    let mut raw_jsons: Vec<(String, Vec<u8>)> = Vec::new();

    for i in 0..len {
        let mut entry = match archive.by_index(i) {
            Ok(e) => e,
            Err(_) => continue,
        };
        if entry.is_dir() {
            continue;
        }
        let name = entry.name().to_string();
        let size = entry.size();
        entries.push((size, name.clone()));
        if name.ends_with(".json") {
            let mut buf = Vec::with_capacity((size as usize).min(65536));
            if entry.read_to_end(&mut buf).is_ok() {
                raw_jsons.push((name, buf));
            }
        }
    }

    let parsed: Vec<(String, Value)> = raw_jsons
        .into_par_iter()
        .filter_map(|(name, buf)| {
            let v: Value = match serde_json::from_slice(&buf) {
                Ok(v) => v,
                Err(_) => {
                    let s = String::from_utf8_lossy(&buf);
                    serde_json::from_str(&s).ok()?
                }
            };
            let slim = slim_json_value(&v)?;
            Some((name, slim))
        })
        .collect();

    Ok((entries, parsed))
}

/// Fast streaming EXIF DateTimeOriginal (`0x9003`) parser from a TIFF payload (used by JPEG APP1 & PNG eXIf).
fn parse_tiff_datetime_original(tiff: &[u8]) -> Option<String> {
    if tiff.len() < 8 {
        return None;
    }
    let le = match &tiff[0..2] {
        b"II" => true,
        b"MM" => false,
        _ => return None,
    };
    let read_u16 = |off: usize| -> Option<u16> {
        let s: [u8; 2] = tiff.get(off..off + 2)?.try_into().ok()?;
        Some(if le { u16::from_le_bytes(s) } else { u16::from_be_bytes(s) })
    };
    let read_u32 = |off: usize| -> Option<u32> {
        let s: [u8; 4] = tiff.get(off..off + 4)?.try_into().ok()?;
        Some(if le { u32::from_le_bytes(s) } else { u32::from_be_bytes(s) })
    };
    if read_u16(2)? != 42 {
        return None;
    }
    let ifd0_off = read_u32(4)? as usize;
    let count0 = read_u16(ifd0_off)? as usize;
    let mut exif_ifd_off: Option<usize> = None;
    for i in 0..count0 {
        let e = ifd0_off + 2 + i * 12;
        let tag = read_u16(e)?;
        if tag == 0x8769 {
            exif_ifd_off = Some(read_u32(e + 8)? as usize);
            break;
        }
    }
    let exif_off = exif_ifd_off?;
    let count_e = read_u16(exif_off)? as usize;
    for i in 0..count_e {
        let e = exif_off + 2 + i * 12;
        let tag = read_u16(e)?;
        if tag == 0x9003 {
            let cnt = read_u32(e + 4)? as usize;
            let val_off = read_u32(e + 8)? as usize;
            let raw = tiff.get(val_off..val_off + cnt)?;
            let trimmed = raw.split(|&b| b == 0).next().unwrap_or(raw);
            let s = std::str::from_utf8(trimmed).ok()?.trim().to_string();
            if s.len() >= 19 {
                return Some(s);
            }
        }
    }
    None
}

/// Fast streaming EXIF `DateTimeOriginal` reader for JPEG (APP1) and PNG (`eXIf` chunk).
pub fn read_jpeg_png_exif_date(path: &Path) -> Option<String> {
    let mut f = File::open(path).ok()?;
    let mut header = [0u8; 8];
    f.read_exact(&mut header).ok()?;
    if &header[..2] == b"\xff\xd8" {
        // JPEG: read up to first 256 KiB of metadata segments
        let mut buf = Vec::with_capacity(65536);
        buf.extend_from_slice(&header);
        f.take(256 * 1024).read_to_end(&mut buf).ok()?;
        let mut pos = 2usize;
        while pos + 4 <= buf.len() {
            if buf[pos] != 0xFF {
                break;
            }
            while pos < buf.len() && buf[pos] == 0xFF {
                pos += 1;
            }
            if pos >= buf.len() {
                break;
            }
            let marker = buf[pos];
            pos += 1;
            if marker == 0xDA || marker == 0xD9 {
                break; // SOS or EOI
            }
            if pos + 2 > buf.len() {
                break;
            }
            let seg_len = u16::from_be_bytes([buf[pos], buf[pos + 1]]) as usize;
            if seg_len < 2 || pos + seg_len > buf.len() {
                break;
            }
            let payload = &buf[pos + 2..pos + seg_len];
            if marker == 0xE1 && payload.len() > 6 && &payload[..6] == b"Exif\0\0" {
                if let Some(dt) = parse_tiff_datetime_original(&payload[6..]) {
                    return Some(dt);
                }
            }
            pos += seg_len;
        }
    } else if &header == b"\x89PNG\r\n\x1a\n" {
        // PNG chunks: stream chunk headers without reading full IDAT pixel stream
        let mut chunk_hdr = [0u8; 8];
        while f.read_exact(&mut chunk_hdr).is_ok() {
            let len = u32::from_be_bytes(chunk_hdr[0..4].try_into().unwrap()) as usize;
            let ctype = &chunk_hdr[4..8];
            if ctype == b"eXIf" && len <= 256 * 1024 {
                let mut payload = vec![0u8; len];
                if f.read_exact(&mut payload).is_ok() {
                    if let Some(dt) = parse_tiff_datetime_original(&payload) {
                        return Some(dt);
                    }
                }
                let mut crc = [0u8; 4];
                let _ = f.read_exact(&mut crc);
            } else if ctype == b"IEND" {
                break;
            } else {
                // Skip chunk body + 4-byte CRC
                let skip = (len as u64) + 4;
                if std::io::copy(&mut f.by_ref().take(skip), &mut std::io::sink()).is_err() {
                    break;
                }
            }
        }
    }
    None
}

pub fn scan_jpeg_png_exif_dates(paths: &[String]) -> Vec<(String, Option<String>)> {
    paths
        .par_iter()
        .map(|p| (p.clone(), read_jpeg_png_exif_date(Path::new(p))))
        .collect()
}

fn stream_sha256_hex(path: &Path) -> Option<String> {
    let mut f = File::open(path).ok()?;
    let mut hasher = Sha256::new();
    let mut buf = [0u8; 65536];
    loop {
        let n = f.read(&mut buf).ok()?;
        if n == 0 {
            break;
        }
        hasher.update(&buf[..n]);
    }
    let digest = hasher.finalize();
    const HEX: &[u8; 16] = b"0123456789abcdef";
    let mut hex = String::with_capacity(64);
    for &b in digest.as_slice() {
        hex.push(HEX[(b >> 4) as usize] as char);
        hex.push(HEX[(b & 0x0f) as usize] as char);
    }
    Some(hex)
}

/// Size-bucketed parallel streaming SHA-256 deduplicator.
/// Files with unique sizes are never hashed. Returns sorted groups of duplicate paths (len >= 2).
pub fn deduplicate_sha256(paths: &[String]) -> Vec<Vec<String>> {
    let mut by_size: HashMap<u64, Vec<String>> = HashMap::new();
    for p in paths {
        if let Ok(meta) = fs::metadata(p) {
            if meta.is_file() {
                by_size.entry(meta.len()).or_default().push(p.clone());
            }
        }
    }
    let candidates: Vec<String> = by_size
        .into_values()
        .filter(|g| g.len() >= 2)
        .flatten()
        .collect();

    let hashed: Vec<(String, String)> = candidates
        .into_par_iter()
        .filter_map(|p| {
            let h = stream_sha256_hex(Path::new(&p))?;
            Some((h, p))
        })
        .collect();

    let mut by_hash: HashMap<String, Vec<String>> = HashMap::new();
    for (h, p) in hashed {
        by_hash.entry(h).or_default().push(p);
    }
    let mut groups: Vec<Vec<String>> = by_hash
        .into_values()
        .filter(|g| g.len() >= 2)
        .map(|mut g| {
            g.sort();
            g
        })
        .collect();
    groups.sort();
    groups
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Write;
    use std::time::{SystemTime, UNIX_EPOCH};

    fn temp_dir(tag: &str) -> std::path::PathBuf {
        let n = SystemTime::now().duration_since(UNIX_EPOCH).unwrap().as_nanos();
        let d = std::env::temp_dir().join(format!("takeout_fast_{tag}_{n}"));
        fs::create_dir_all(&d).unwrap();
        d
    }

    #[test]
    fn test_image_kind_and_content_suffix() {
        let dir = temp_dir("magic");
        let mislabelled = dir.join("IMG_1.HEIC");
        fs::write(&mislabelled, b"\xff\xd8\xff\xe0rest_of_jpeg").unwrap();
        let normal = dir.join("IMG_2.jpg");
        fs::write(&normal, b"\xff\xd8\xff\xe0rest_of_jpeg").unwrap();
        let png = dir.join("pic.jpg");
        fs::write(&png, b"\x89PNG\r\n\x1a\nrest").unwrap();

        let res = scan_content_suffixes(&[
            mislabelled.to_string_lossy().into_owned(),
            normal.to_string_lossy().into_owned(),
            png.to_string_lossy().into_owned(),
        ]);
        assert_eq!(res, vec![Some(".jpg"), None, Some(".png")]);
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn test_zip_read_and_dedup_sha256() {
        let dir = temp_dir("zip_dedup");
        let zp = dir.join("takeout.zip");
        {
            let f = File::create(&zp).unwrap();
            let mut zw = zip::ZipWriter::new(f);
            let opts = zip::write::SimpleFileOptions::default();
            zw.start_file("Takeout/a.jpg", opts).unwrap();
            zw.write_all(b"\xff\xd8\xff\xd9").unwrap();
            zw.start_file("Takeout/a.jpg.supplemental-metadata.json", opts).unwrap();
            zw.write_all(
                br#"{"title":"a.jpg","photoTakenTime":{"timestamp":"1700000000","formatted":"ignored"},"url":"http://ignored"}"#,
            )
            .unwrap();
            zw.finish().unwrap();
        }
        let (entries, sidecars) = read_local_zip_listing_and_sidecars(&zp).unwrap();
        assert_eq!(entries.len(), 2);
        assert_eq!(sidecars.len(), 1);
        assert_eq!(sidecars[0].0, "Takeout/a.jpg.supplemental-metadata.json");
        assert!(sidecars[0].1.get("url").is_none());
        assert_eq!(
            sidecars[0].1["photoTakenTime"]["timestamp"].as_str(),
            Some("1700000000")
        );

        // Deduplicator test
        let f1 = dir.join("dup1.jpg");
        let f2 = dir.join("dup2.jpg");
        let f3 = dir.join("uniq.jpg");
        fs::write(&f1, b"identical-photo-bytes").unwrap();
        fs::write(&f2, b"identical-photo-bytes").unwrap();
        fs::write(&f3, b"unique").unwrap();
        let groups = deduplicate_sha256(&[
            f1.to_string_lossy().into_owned(),
            f2.to_string_lossy().into_owned(),
            f3.to_string_lossy().into_owned(),
        ]);
        assert_eq!(groups.len(), 1);
        assert_eq!(groups[0].len(), 2);

        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn test_jpeg_exif_date_scanner() {
        // Minimal valid JPEG containing APP1 Exif TIFF with DateTimeOriginal = "2024:05:06 07:08:09"
        let mut tiff = Vec::new();
        tiff.extend_from_slice(b"II"); // little-endian
        tiff.extend_from_slice(&42u16.to_le_bytes());
        tiff.extend_from_slice(&8u32.to_le_bytes()); // IFD0 offset = 8
        // IFD0 at 8: 1 entry (0x8769 ExifIFD pointer) -> next IFD = 0 (total 2+12+4 = 18 bytes -> ends at 26)
        tiff.extend_from_slice(&1u16.to_le_bytes());
        tiff.extend_from_slice(&0x8769u16.to_le_bytes());
        tiff.extend_from_slice(&4u16.to_le_bytes()); // LONG
        tiff.extend_from_slice(&1u32.to_le_bytes());
        tiff.extend_from_slice(&26u32.to_le_bytes()); // ExifIFD offset = 26
        tiff.extend_from_slice(&0u32.to_le_bytes());
        // ExifIFD at 26: 1 entry (0x9003 DateTimeOriginal) -> ends at 44
        tiff.extend_from_slice(&1u16.to_le_bytes());
        tiff.extend_from_slice(&0x9003u16.to_le_bytes());
        tiff.extend_from_slice(&2u16.to_le_bytes()); // ASCII
        tiff.extend_from_slice(&20u32.to_le_bytes());
        tiff.extend_from_slice(&44u32.to_le_bytes()); // string offset = 44
        tiff.extend_from_slice(&0u32.to_le_bytes());
        tiff.extend_from_slice(b"2024:05:06 07:08:09\0");

        let mut jpg = Vec::new();
        jpg.extend_from_slice(b"\xff\xd8\xff\xe1");
        let seg_len = (2 + 6 + tiff.len()) as u16;
        jpg.extend_from_slice(&seg_len.to_be_bytes());
        jpg.extend_from_slice(b"Exif\0\0");
        jpg.extend_from_slice(&tiff);
        jpg.extend_from_slice(b"\xff\xd9");

        let dir = temp_dir("exif");
        let p = dir.join("sample.jpg");
        fs::write(&p, &jpg).unwrap();
        assert_eq!(
            read_jpeg_png_exif_date(&p).as_deref(),
            Some("2024:05:06 07:08:09")
        );
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn test_walk_media_dir_and_central_dir_zip64() {
        let dir = temp_dir("walk_cd");
        fs::write(dir.join("a.jpg"), b"\xff\xd8\xff\xd9").unwrap();
        fs::write(dir.join("notes.txt"), b"ignore").unwrap();
        let staging = dir.join(".gtmf-write-123");
        fs::create_dir_all(&staging).unwrap();
        fs::write(staging.join("tmp.jpg"), b"ignore").unwrap();
        let found = walk_media_dir(&dir, true).unwrap();
        assert_eq!(found.len(), 1);
        assert_eq!(found[0].0, "a.jpg");

        // Build synthetic Zip64 central directory entry
        let name = b"Takeout/huge.mp4";
        let mut extra = Vec::new();
        extra.extend_from_slice(&0x0001u16.to_le_bytes()); // Zip64 ID
        extra.extend_from_slice(&24u16.to_le_bytes()); // 3 x u64
        extra.extend_from_slice(&5_000_000_000u64.to_le_bytes()); // uncomp
        extra.extend_from_slice(&4_500_000_000u64.to_le_bytes()); // comp
        extra.extend_from_slice(&4_300_000_000u64.to_le_bytes()); // local_offset
        let mut cd = Vec::new();
        cd.extend_from_slice(&0x0201_4b50u32.to_le_bytes());
        cd.extend_from_slice(&[0u8; 6]);
        cd.extend_from_slice(&8u16.to_le_bytes()); // method = deflate
        cd.extend_from_slice(&[0u8; 8]);
        cd.extend_from_slice(&0xFFFF_FFFFu32.to_le_bytes()); // comp
        cd.extend_from_slice(&0xFFFF_FFFFu32.to_le_bytes()); // uncomp
        cd.extend_from_slice(&(name.len() as u16).to_le_bytes());
        cd.extend_from_slice(&(extra.len() as u16).to_le_bytes());
        cd.extend_from_slice(&0u16.to_le_bytes()); // comment len
        cd.extend_from_slice(&[0u8; 8]);
        cd.extend_from_slice(&0xFFFF_FFFFu32.to_le_bytes()); // local_offset
        cd.extend_from_slice(name);
        cd.extend_from_slice(&extra);

        let parsed = parse_central_directory(&cd);
        assert_eq!(parsed.len(), 1);
        assert_eq!(parsed[0].name, "Takeout/huge.mp4");
        assert_eq!(parsed[0].uncomp_size, 5_000_000_000);
        assert_eq!(parsed[0].comp_size, 4_500_000_000);
        assert_eq!(parsed[0].local_offset, 4_300_000_000);
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn test_png_exif_chunk_scanner() {
        let mut tiff = Vec::new();
        tiff.extend_from_slice(b"MM"); // big-endian
        tiff.extend_from_slice(&42u16.to_be_bytes());
        tiff.extend_from_slice(&8u32.to_be_bytes());
        tiff.extend_from_slice(&1u16.to_be_bytes());
        tiff.extend_from_slice(&0x8769u16.to_be_bytes());
        tiff.extend_from_slice(&4u16.to_be_bytes());
        tiff.extend_from_slice(&1u32.to_be_bytes());
        tiff.extend_from_slice(&26u32.to_be_bytes());
        tiff.extend_from_slice(&0u32.to_be_bytes());
        tiff.extend_from_slice(&1u16.to_be_bytes());
        tiff.extend_from_slice(&0x9003u16.to_be_bytes());
        tiff.extend_from_slice(&2u16.to_be_bytes());
        tiff.extend_from_slice(&20u32.to_be_bytes());
        tiff.extend_from_slice(&44u32.to_be_bytes());
        tiff.extend_from_slice(&0u32.to_be_bytes());
        tiff.extend_from_slice(b"2023:11:12 13:14:15\0");

        let mut png = Vec::new();
        png.extend_from_slice(b"\x89PNG\r\n\x1a\n");
        png.extend_from_slice(&(tiff.len() as u32).to_be_bytes());
        png.extend_from_slice(b"eXIf");
        png.extend_from_slice(&tiff);
        png.extend_from_slice(&0u32.to_be_bytes()); // dummy CRC
        png.extend_from_slice(&0u32.to_be_bytes());
        png.extend_from_slice(b"IEND");
        png.extend_from_slice(&0u32.to_be_bytes());

        let dir = temp_dir("png_exif");
        let p = dir.join("pic.png");
        fs::write(&p, &png).unwrap();
        assert_eq!(
            read_jpeg_png_exif_date(&p).as_deref(),
            Some("2023:11:12 13:14:15")
        );
        let _ = fs::remove_dir_all(&dir);
    }
}
