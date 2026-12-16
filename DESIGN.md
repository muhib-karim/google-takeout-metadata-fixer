---
version: alpha
name: Takeout Metadata Fixer Archival Sheet
description: Photo archive integrity specification sheet — warm archival stone paper, restrained forest emerald verification accents, Instrument Sans paired with tabular JetBrains Mono for EXIF/GPS/XMP field proof and Rust acceleration metrics.
---

# Google Takeout Metadata Fixer Design System

## Overview

Google Takeout Metadata Fixer is a 100% local Python CLI toolkit (with optional PyO3/Rayon `takeout_fast` Rust acceleration) that restores capture timestamps, GPS coordinates, descriptions, and people tags from Takeout JSON sidecars via ExifTool without re-encoding media or touching cloud APIs. Its page is an archival contact-sheet integrity ledger.

## Colors

- **Archival Stone (`#f4f2ed`)**: Warm paper background reminiscent of photo contact-sheet sleeves.
- **Contact Card (`#fdfcfa`)**: Clean off-white verification table surface.
- **Stone Inset (`#eae6dd`)**: Header and command tray surface.
- **Hairline (`#ddd8ce`)** and **Hairline Strong (`#c4bdb0`)**: 1 px archival grid lines.
- **Ink (`#181816`)**, **Body (`#4b4943`)**, **Muted (`#69665e`)**: Warm charcoal ink ramp.
- **Forest Emerald (`#146c43` / `#e8f3ec` soft / `#b2d8c2` border)**: Restrained verification accent for restored metadata status (`VERIFIED`, `PRESERVED`, `LOCAL ONLY`).

```yaml
colors:
  primary: "#146c43"
  on-primary: "#ffffff"
  primary-soft: "#e8f3ec"
  primary-border: "#b2d8c2"
  canvas: "#f4f2ed"
  surface: "#fdfcfa"
  surface-inset: "#eae6dd"
  surface-code: "#181816"
  hairline: "#ddd8ce"
  hairline-strong: "#c4bdb0"
  ink: "#181816"
  body: "#4b4943"
  muted: "#69665e"
```

## Typography

**Instrument Sans** (`400`, `500`, `600`) carries headings and narrative labels; **JetBrains Mono** (`400`, `500`) carries ExifTool tag names, CLI flags, sidecar filenames, and tabular timings (`tnum`).

```yaml
typography:
  display-lg:
    fontFamily: "'Instrument Sans', system-ui, sans-serif"
    fontSize: 40px
    fontWeight: 600
    lineHeight: 1.1
    letterSpacing: -0.025em
  heading-md:
    fontFamily: "'Instrument Sans', system-ui, sans-serif"
    fontSize: 20px
    fontWeight: 600
    lineHeight: 1.25
  body-md:
    fontFamily: "'Instrument Sans', system-ui, sans-serif"
    fontSize: 15px
    fontWeight: 400
    lineHeight: 1.55
  mono-tabular:
    fontFamily: "'JetBrains Mono', ui-monospace, monospace"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 1.5
    fontFeature: "tnum"
```

## Layout

- **Max Width**: 1120 px centered archival ledger with 24 px desktop padding, 16 px mobile padding.
- **Verification-First Hero**: Left column states the local-only restoration guarantee; right column displays a real `exiftool` verification inspection output.
- **Integrity Tables**: EXIF/XMP/QuickTime restoration matrix, 6-pattern Takeout sidecar matcher proof, 4-tool CLI pipeline, and `takeout_fast` Rayon benchmarks.

```yaml
spacing:
  xs: 4px
  sm: 8px
  md: 16px
  lg: 24px
  xl: 32px
  section: 52px
```

## Elevation & Depth

Flat archival sheet layering (`#f4f2ed` -> `#fdfcfa` -> `#eae6dd`) with `1px` hairline rules and zero shadows or blurs.

## Shapes

Sharp contact-sheet corners: `4px` verification pills, `6px` panels and CLI blocks.

```yaml
rounded:
  xs: 4px
  sm: 6px
```

## Motion & Micro-interaction

Subtle `130ms cubic-bezier(0.22, 1, 0.36, 1)` hover transitions on CLI mode tabs and buttons; zero looping motion.

```yaml
motion:
  state-change:
    duration: 130ms
    delay: 0ms
    timingFunction: cubic-bezier(0.22, 1, 0.36, 1)
```

## Voice & Content Strategy

- Evidence-led archival clarity (`DateTimeOriginal +00:00`, `Keys:GPSCoordinates`, `240+ pytest tests`).
- Zero beige 3-card clones, zero inline `shields.io` badge bars, zero emojis.

## Components

```yaml
components:
  verify-pill:
    backgroundColor: "{colors.primary-soft}"
    textColor: "{colors.primary}"
    typography: "{typography.mono-tabular}"
    rounded: "{rounded.xs}"
    padding: "2px 8px"
  integrity-table:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    typography: "{typography.body-md}"
    rounded: "{rounded.sm}"
    padding: "{spacing.md}"
```

## Do's and Don'ts

- **Do** display exact ExifTool metadata fields (`DateTimeOriginal`, `GPSLatitude`, `XMP:PersonInImage`, `Keys:GPSCoordinates`).
- **Do** state the local-only, zero-re-encoding guarantee clearly.
- **Don't** include third-party `img.shields.io` badge bars or emoji icons.
