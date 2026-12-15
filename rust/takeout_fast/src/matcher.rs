//! O(1) Aho-Corasick + HashMap Google Takeout sidecar-to-media matcher with Rayon parallelism.
//!
//! 100% behavior-identical to `google_takeout_metadata_fixer.SidecarIndex`:
//! - Strict matching (`supplemental-metadata`, truncated cuts, plain, stem-only, UTF-16 46/47 cuts)
//! - Duplicate index matching `photo(2).jpg -> photo.jpg.supplemental-metadata(2).json`
//! - 12 localized `-edited` suffixes via Aho-Corasick automaton + NFC normalization
//! - Live photo pairing (`.mp4`/`.mov` -> still image sidecar)
//! - JSON `title` disambiguation within the same album folder
//! - O(1) HashMap borrowing (eliminating the O(M * S) full-directory scan)

use aho_corasick::AhoCorasick;
use rayon::prelude::*;
use std::collections::{BTreeMap, HashMap, HashSet};
use std::sync::OnceLock;
use unicode_normalization::UnicodeNormalization;

pub const SUPPLEMENTAL: &str = "supplemental-metadata";
pub const TRUNCATED_LENGTHS: [usize; 2] = [46, 47];
pub const STILL_EXTENSIONS: [&str; 8] = [
    ".jpg", ".jpeg", ".heic", ".png", ".JPG", ".JPEG", ".HEIC", ".PNG",
];

const TIER_FULL: u8 = 0;
const TIER_CUT: u8 = 1;
const TIER_PLAIN: u8 = 2;
const TIER_STEM_OLD: u8 = 3;
const TIER_STEM_NEW: u8 = 4;
const TIER_TRUNCATED: u8 = 5;

const EDITED_SUFFIXES: [&str; 14] = [
    "-edited",
    "-bearbeitet",
    "-modifie",
    "-modifié",
    "-editado",
    "-modificato",
    "-bewerkt",
    "-edytowany",
    "-redigerad",
    "-muokattu",
    "-duzenlendi",
    "-düzenlendi",
    "-отредактировано",
    "-編集済み",
];

fn edited_automaton() -> &'static AhoCorasick {
    static AC: OnceLock<AhoCorasick> = OnceLock::new();
    AC.get_or_init(|| {
        AhoCorasick::new(EDITED_SUFFIXES).expect("static edited suffixes automaton must build")
    })
}

#[inline]
pub fn split_entry(entry: &str) -> (&str, &str) {
    match entry.rfind('/') {
        Some(pos) => (&entry[..=pos], &entry[pos + 1..]),
        None => ("", entry),
    }
}

/// Exact equivalent of Python's `posixpath.splitext` on a basename (no '/').
#[inline]
pub fn splitext(name: &str) -> (&str, &str) {
    let bytes = name.as_bytes();
    let Some(dot) = bytes.iter().rposition(|&b| b == b'.') else {
        return (name, "");
    };
    let first_non_dot = bytes.iter().position(|&b| b != b'.').unwrap_or(bytes.len());
    if dot > first_non_dot {
        (&name[..dot], &name[dot..])
    } else {
        (name, "")
    }
}

/// Exact equivalent of Python `Path(name).suffix.lower() in MEDIA_EXTENSIONS`.
#[inline]
pub fn is_media(name: &str) -> bool {
    let (_, base) = split_entry(name);
    let bytes = base.as_bytes();
    let Some(dot) = bytes.iter().rposition(|&b| b == b'.') else {
        return false;
    };
    if dot == 0 || dot + 1 >= bytes.len() {
        return false;
    }
    if !bytes[..dot].iter().any(|&b| b != b'.') {
        return false;
    }
    let ext = &base[dot..];
    matches!(
        ext.to_ascii_lowercase().as_str(),
        ".jpg"
            | ".jpeg"
            | ".png"
            | ".gif"
            | ".bmp"
            | ".tiff"
            | ".tif"
            | ".webp"
            | ".heic"
            | ".heif"
            | ".raw"
            | ".cr2"
            | ".nef"
            | ".arw"
            | ".mp4"
            | ".mov"
            | ".avi"
            | ".mkv"
            | ".3gp"
            | ".m4v"
            | ".webm"
    )
}

#[inline]
pub fn is_live_video_ext(ext: &str) -> bool {
    ext.eq_ignore_ascii_case(".mp4") || ext.eq_ignore_ascii_case(".mov")
}

/// Remove the last `(N)` from `name`, matching Python's `r"\((\d+)\)"`.
pub fn strip_last_index(name: &str) -> (String, Option<i64>) {
    if !name.contains('(') {
        return (name.to_string(), None);
    }
    let bytes = name.as_bytes();
    let mut i = bytes.len();
    while i > 0 {
        i -= 1;
        if bytes[i] == b')' {
            let close_pos = i;
            let mut j = close_pos;
            while j > 0 && bytes[j - 1].is_ascii_digit() {
                j -= 1;
            }
            if j < close_pos && j > 0 && bytes[j - 1] == b'(' {
                let open_pos = j - 1;
                if let Ok(num) = name[j..close_pos].parse::<i64>() {
                    let mut out = String::with_capacity(name.len() - (close_pos + 1 - open_pos));
                    out.push_str(&name[..open_pos]);
                    out.push_str(&name[close_pos + 1..]);
                    return (out, Some(num));
                }
            }
        }
    }
    (name.to_string(), None)
}

#[inline]
pub fn utf16_len(text: &str) -> usize {
    text.chars().map(char::len_utf16).sum()
}

pub fn utf16_cut(text: &str, units: usize) -> &str {
    let mut used = 0usize;
    for (byte_idx, ch) in text.char_indices() {
        used += ch.len_utf16();
        if used > units {
            return &text[..byte_idx];
        }
    }
    text
}

fn with_index(name: &str, index: Option<i64>) -> String {
    match index {
        None => name.to_string(),
        Some(idx) => {
            let (stem, ext) = splitext(name);
            format!("{stem}({idx}){ext}")
        }
    }
}

/// Check if `stem` ends with one of the 12 localized `-edited` suffixes (case-insensitive)
/// with a non-empty prefix, returning the byte length of the prefix in `stem`.
fn strip_edited_suffix(stem: &str) -> Option<&str> {
    let lower = stem.to_lowercase();
    let ac = edited_automaton();
    // Only need matches that terminate at the very end of `lower`.
    let mut matched_suffix_len: Option<usize> = None;
    for m in ac.find_overlapping_iter(&lower) {
        if m.end() == lower.len() && m.start() > 0 {
            matched_suffix_len = Some(m.end() - m.start());
            break;
        }
    }
    let suffix_lower_len = matched_suffix_len?;
    // Map character count back to original `stem` safely (handles Unicode case folds).
    let suffix_chars = lower[lower.len() - suffix_lower_len..].chars().count();
    let total_chars = stem.chars().count();
    if suffix_chars >= total_chars {
        return None;
    }
    let keep_chars = total_chars - suffix_chars;
    let cut_byte = stem
        .char_indices()
        .nth(keep_chars)
        .map(|(idx, _)| idx)
        .unwrap_or(0);
    if cut_byte == 0 {
        None
    } else {
        Some(&stem[..cut_byte])
    }
}

fn derived_names(basename: &str) -> Vec<String> {
    let mut names = Vec::new();
    let normalized: String = basename.nfc().collect();
    let (stripped, index) = strip_last_index(&normalized);
    let (stem, ext) = splitext(&stripped);
    if !ext.is_empty() {
        if let Some(orig_stem) = strip_edited_suffix(stem) {
            names.push(with_index(&format!("{orig_stem}{ext}"), index));
        }
    }
    if is_live_video_ext(ext) {
        for still in STILL_EXTENSIONS {
            names.push(with_index(&format!("{stem}{still}"), index));
        }
    }
    names
}

fn title_matches(title: Option<&str>, basename: &str) -> bool {
    let Some(t) = title else {
        return false;
    };
    if t == basename {
        return true;
    }
    let (stripped, _) = strip_last_index(basename);
    t == stripped
}

type TargetKey = (String, Option<i64>);
type TargetEntry = (u8, i32, String);
type BorrowEntry = (Option<i64>, u8, i32, String);

#[derive(Default)]
pub struct DirectoryData {
    pub media: HashSet<String>,
    pub titles: HashMap<String, String>,
    /// (target, duplicate_index) -> [(tier, tie, sidecar_basename)]
    pub by_target: HashMap<TargetKey, Vec<TargetEntry>>,
    /// O(1) borrowing index: target -> [(other_index, tier, tie, sidecar_basename)]
    pub by_target_any: HashMap<String, Vec<BorrowEntry>>,
}

impl DirectoryData {
    pub fn add_sidecar(&mut self, basename: &str) {
        let Some(base) = basename.strip_suffix(".json") else {
            return;
        };
        let mut readings: Vec<(String, Option<i64>)> = vec![(base.to_string(), None)];
        let (stripped, index) = strip_last_index(base);
        if index.is_some() {
            readings.push((stripped, index));
        }
        for (name, idx) in readings {
            self.insert(&name, idx, TIER_PLAIN, 0, basename);
            if let Some((head, tail)) = name.rsplit_once('.') {
                if tail == SUPPLEMENTAL {
                    self.insert(head, idx, TIER_FULL, 0, basename);
                } else if SUPPLEMENTAL.starts_with(tail) {
                    self.insert(head, idx, TIER_CUT, -(tail.len() as i32), basename);
                }
            }
        }
    }

    fn insert(&mut self, target: &str, index: Option<i64>, tier: u8, tie: i32, basename: &str) {
        self.by_target
            .entry((target.to_string(), index))
            .or_default()
            .push((tier, tie, basename.to_string()));
        self.by_target_any
            .entry(target.to_string())
            .or_default()
            .push((index, tier, tie, basename.to_string()));
    }

    fn candidates(&self, name: &str, index: Option<i64>) -> Vec<(u8, i32, String)> {
        let mut found: Vec<(u8, i32, String)> = self
            .by_target
            .get(&(name.to_string(), index))
            .cloned()
            .unwrap_or_default();
        let (stem, _) = splitext(name);
        if stem != name {
            if let Some(entries) = self.by_target.get(&(stem.to_string(), index)) {
                for (tier, tie, base) in entries {
                    let mapped_tier = if *tier == TIER_PLAIN {
                        TIER_STEM_OLD
                    } else {
                        TIER_STEM_NEW
                    };
                    found.push((mapped_tier, *tie, base.clone()));
                }
            }
        }
        let length = utf16_len(name);
        for units in TRUNCATED_LENGTHS {
            if length > units {
                let cut = utf16_cut(name, units);
                if let Some(entries) = self.by_target.get(&(cut.to_string(), index)) {
                    for (tier, _, base) in entries {
                        if *tier == TIER_PLAIN {
                            found.push((TIER_TRUNCATED, units as i32, base.clone()));
                        }
                    }
                }
            }
        }
        found.sort();
        found
    }

    fn strict_candidates(&self, basename: &str) -> Vec<(u8, i32, String)> {
        let mut found: Vec<(u8, u8, i32, String)> = self
            .candidates(basename, None)
            .into_iter()
            .map(|(tier, tie, side)| (tier, 0u8, tie, side))
            .collect();
        let (stripped, index) = strip_last_index(basename);
        if index.is_some() {
            for (tier, tie, side) in self.candidates(&stripped, index) {
                found.push((tier, 1u8, tie, side));
            }
        }
        found.sort();
        found
            .into_iter()
            .map(|(tier, _, tie, side)| (tier, tie, side))
            .collect()
    }

    /// Resolve every media file in this directory to its sidecar basename (if any).
    pub fn resolve(&self, borrow: bool) -> HashMap<String, String> {
        let mut resolved: HashMap<String, String> = HashMap::with_capacity(self.media.len());
        let mut claimed: HashSet<String> = HashSet::with_capacity(self.media.len());
        let mut pending: Vec<&String> = self.media.iter().collect();
        pending.sort();

        // 1. Strict matches on the file's own name.
        let mut truncated_wants: BTreeMap<String, Vec<String>> = BTreeMap::new();
        for &media in &pending {
            let cands = self.strict_candidates(media);
            if let Some((_, _, side)) = cands.iter().find(|(tier, _, _)| *tier != TIER_TRUNCATED) {
                resolved.insert(media.clone(), side.clone());
                claimed.insert(side.clone());
            } else {
                for (_, _, side) in cands {
                    truncated_wants
                        .entry(side)
                        .or_default()
                        .push(media.clone());
                }
            }
        }

        // 2. Truncated names: unique wanting media, or settled by sidecar title.
        for (side, wanted) in truncated_wants {
            if claimed.contains(&side) {
                continue;
            }
            let mut wanting: Vec<String> = wanted
                .into_iter()
                .filter(|m| !resolved.contains_key(m))
                .collect();
            if wanting.is_empty() {
                continue;
            }
            if wanting.len() > 1 {
                let side_title = self.titles.get(&side).map(String::as_str);
                wanting.retain(|m| title_matches(side_title, m));
            }
            if wanting.len() == 1 {
                resolved.insert(wanting.remove(0), side.clone());
                claimed.insert(side);
            }
        }

        // 3. Edited copies and live-photo videos share the sidecar of the derived original.
        for &media in &pending {
            if resolved.contains_key(media) {
                continue;
            }
            for name in derived_names(media) {
                if let Some((_, _, side)) = self
                    .strict_candidates(&name)
                    .into_iter()
                    .find(|(tier, _, _)| *tier <= TIER_PLAIN)
                {
                    resolved.insert(media.clone(), side);
                    break;
                }
            }
        }

        // 4. Titles: an unclaimed sidecar whose JSON title matches this file.
        if !self.titles.is_empty() {
            let mut by_title: HashMap<&str, Vec<(i64, &str)>> = HashMap::new();
            for (side, title) in &self.titles {
                let stem = side.strip_suffix(".json").unwrap_or(side);
                let (_, side_idx) = strip_last_index(stem);
                by_title
                    .entry(title.as_str())
                    .or_default()
                    .push((side_idx.unwrap_or(-1), side.as_str()));
            }
            for list in by_title.values_mut() {
                list.sort();
            }
            for &media in &pending {
                if resolved.contains_key(media) {
                    continue;
                }
                let (stripped, index) = strip_last_index(media);
                let mut chosen: Option<&str> = None;
                if let Some(list) = by_title.get(media.as_str()) {
                    chosen = list
                        .iter()
                        .map(|&(_, s)| s)
                        .find(|&s| !claimed.contains(s));
                }
                if chosen.is_none() {
                    if let Some(idx) = index {
                        if let Some(list) = by_title.get(stripped.as_str()) {
                            chosen = list
                                .iter()
                                .filter(|&&(si, s)| si == idx && !claimed.contains(s))
                                .map(|&(_, s)| s)
                                .next();
                        }
                    }
                }
                if let Some(side) = chosen {
                    resolved.insert(media.clone(), side.to_string());
                    claimed.insert(side.to_string());
                }
            }
        }

        // 5. O(1) HashMap borrowing (replaces O(M * S) full-directory scan).
        if borrow {
            for &media in &pending {
                if resolved.contains_key(media) {
                    continue;
                }
                let (stripped, index) = strip_last_index(media);
                let (stem, _) = splitext(&stripped);
                let mut options: Vec<(u8, u8, i64, i32, &str)> = Vec::new();
                if let Some(entries) = self.by_target_any.get(&stripped) {
                    for (other, tier, tie, side) in entries {
                        if *other == index {
                            continue;
                        }
                        options.push((
                            *tier,
                            if other.is_none() { 0 } else { 1 },
                            other.unwrap_or(0),
                            *tie,
                            side.as_str(),
                        ));
                    }
                }
                if stem != stripped {
                    if let Some(entries) = self.by_target_any.get(stem) {
                        for (other, tier, tie, side) in entries {
                            if *other == index {
                                continue;
                            }
                            let rank = if *tier == TIER_PLAIN {
                                TIER_STEM_OLD
                            } else {
                                TIER_STEM_NEW
                            };
                            options.push((
                                rank,
                                if other.is_none() { 0 } else { 1 },
                                other.unwrap_or(0),
                                *tie,
                                side.as_str(),
                            ));
                        }
                    }
                }
                options.sort();
                for (_, _, _, _, side) in options {
                    if !claimed.contains(side) {
                        resolved.insert(media.clone(), side.to_string());
                        break;
                    }
                }
            }
        }

        resolved
    }
}

/// Resolve all media -> sidecar pairs across all directories in parallel using Rayon.
pub fn resolve_all(
    entries: &[String],
    titles: &HashMap<String, String>,
    borrow: bool,
) -> HashMap<String, String> {
    let mut dirs: HashMap<String, DirectoryData> = HashMap::new();
    for entry in entries {
        let (parent, base) = split_entry(entry);
        if base.is_empty() {
            continue;
        }
        let dir = dirs.entry(parent.to_string()).or_default();
        if base.ends_with(".json") {
            dir.add_sidecar(base);
        } else if is_media(base) {
            dir.media.insert(base.to_string());
        }
    }
    for (entry, title) in titles {
        let (parent, base) = split_entry(entry);
        if let Some(dir) = dirs.get_mut(parent) {
            dir.titles.insert(base.to_string(), title.clone());
        }
    }

    let dir_vec: Vec<(String, DirectoryData)> = dirs.into_iter().collect();
    let per_dir: Vec<(String, HashMap<String, String>)> = dir_vec
        .into_par_iter()
        .map(|(parent, dir)| {
            let res = dir.resolve(borrow);
            (parent, res)
        })
        .collect();

    let total: usize = per_dir.iter().map(|(_, m)| m.len()).sum();
    let mut out = HashMap::with_capacity(total);
    for (parent, map) in per_dir {
        for (media, side) in map {
            out.insert(format!("{parent}{media}"), format!("{parent}{side}"));
        }
    }
    out
}

/// Resolve a single directory given its basenames, titles, and borrow setting.
pub fn resolve_single_dir(
    media: &[String],
    sidecars: &[String],
    titles: &HashMap<String, String>,
    borrow: bool,
) -> HashMap<String, String> {
    let mut dir = DirectoryData::default();
    for m in media {
        dir.media.insert(m.clone());
    }
    for s in sidecars {
        dir.add_sidecar(s);
    }
    for (k, v) in titles {
        dir.titles.insert(k.clone(), v.clone());
    }
    dir.resolve(borrow)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_strip_last_index_and_utf16() {
        assert_eq!(strip_last_index("photo(2).jpg"), ("photo.jpg".into(), Some(2)));
        assert_eq!(strip_last_index("a(1)(3).jpg"), ("a(1).jpg".into(), Some(3)));
        assert_eq!(strip_last_index("a(1) (note).jpg"), ("a (note).jpg".into(), Some(1)));
        assert_eq!(strip_last_index("plain.jpg"), ("plain.jpg".into(), None));
        // Emoji takes 2 UTF-16 code units
        assert_eq!(utf16_len("a😀b"), 4);
        assert_eq!(utf16_cut("a😀b", 2), "a");
        assert_eq!(utf16_cut("a😀b", 3), "a😀");
    }

    #[test]
    fn test_resolve_all_rules() {
        let entries: Vec<String> = vec![
            "A/photo.jpg",
            "A/photo.jpg.supplemental-metadata.json",
            "A/photo(1).jpg",
            "A/photo.jpg.supplemental-metadata(1).json",
            "A/photo-edited.jpg",
            "A/photo-modifié.jpg",
            "A/photo-編集済み.jpg",
            "A/live.heic",
            "A/live.mp4",
            "A/live.heic.supple.json",
            "A/a_very_long_filename_exceeding_forty_six_characters_001.jpg",
            "A/a_very_long_filename_exceeding_forty_six_chara.json",
            "A/dup(2).jpg",
            "A/dup.jpg.supplemental-metadata.json",
        ]
        .into_iter()
        .map(String::from)
        .collect();
        let res = resolve_all(&entries, &HashMap::new(), true);
        assert_eq!(res.get("A/photo.jpg").map(String::as_str), Some("A/photo.jpg.supplemental-metadata.json"));
        assert_eq!(res.get("A/photo(1).jpg").map(String::as_str), Some("A/photo.jpg.supplemental-metadata(1).json"));
        assert_eq!(res.get("A/photo-edited.jpg").map(String::as_str), Some("A/photo.jpg.supplemental-metadata.json"));
        assert_eq!(res.get("A/photo-modifié.jpg").map(String::as_str), Some("A/photo.jpg.supplemental-metadata.json"));
        assert_eq!(res.get("A/photo-編集済み.jpg").map(String::as_str), Some("A/photo.jpg.supplemental-metadata.json"));
        assert_eq!(res.get("A/live.mp4").map(String::as_str), Some("A/live.heic.supple.json"));
        assert_eq!(
            res.get("A/a_very_long_filename_exceeding_forty_six_characters_001.jpg").map(String::as_str),
            Some("A/a_very_long_filename_exceeding_forty_six_chara.json")
        );
        // Borrowing unclaimed dup.jpg sidecar for dup(2).jpg when borrow=true
        assert_eq!(res.get("A/dup(2).jpg").map(String::as_str), Some("A/dup.jpg.supplemental-metadata.json"));
        // And NOT borrowed when borrow=false
        let res_no_borrow = resolve_all(&entries, &HashMap::new(), false);
        assert!(!res_no_borrow.contains_key("A/dup(2).jpg"));
    }

    #[test]
    fn test_truncated_disambiguation_with_title() {
        let m1 = "a_very_long_filename_that_exceeds_forty_six_characters_alpha.jpg";
        let m2 = "a_very_long_filename_that_exceeds_forty_six_characters_beta.jpg";
        let side = "a_very_long_filename_that_exceeds_forty_six_ch.json";
        let entries = vec![
            format!("Album/{m1}"),
            format!("Album/{m2}"),
            format!("Album/{side}"),
        ];
        // Without title: ambiguous, neither matches
        let res_ambig = resolve_all(&entries, &HashMap::new(), true);
        assert!(res_ambig.is_empty());
        // With title matching m2: only m2 gets it
        let mut titles = HashMap::new();
        titles.insert(format!("Album/{side}"), m2.to_string());
        let res = resolve_all(&entries, &titles, true);
        assert_eq!(res.get(&format!("Album/{m2}")).map(String::as_str), Some(format!("Album/{side}").as_str()));
        assert!(!res.contains_key(&format!("Album/{m1}")));
    }

    #[test]
    fn test_is_media_and_splitext_edge_cases() {
        assert!(is_media("dir/photo.JPG"));
        assert!(is_media("dir/.hidden.jpg"));
        assert!(!is_media(".jpg"));
        assert!(!is_media("..jpg"));
        assert!(!is_media("photo.jpg."));
        assert_eq!(splitext(".jpg"), (".jpg", ""));
        assert_eq!(splitext("a.b.jpg"), ("a.b", ".jpg"));
    }
}
