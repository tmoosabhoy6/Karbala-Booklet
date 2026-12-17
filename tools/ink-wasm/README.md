# ink-wasm: benchmark of `cleanPixels` in Rust/Wasm

A line-for-line Rust port of `cleanPixels` in `src/library/ink.ts` (without its later `rows` option, which the benchmark does not use), the
pixel-by-pixel ink cleaner shared by the server (screenshots) and the browser
worker (library verses). It exists only to measure what a Rust/Wasm cleaner
would gain. Nothing in the app uses it. Not ported: OCR, which is passed in as a
callback, user edits (`crop`, `erase`, `autoClean: false`), and two later
additions to the cleaner that the benchmark's comparison does not read: the
stroke-thickness measure and the stanza badges left out of the row measuring.

```bash
cargo build --release --manifest-path tools/ink-wasm/Cargo.toml
```

```bash
cargo build --release --manifest-path tools/ink-wasm/Cargo.toml --lib --target wasm32-unknown-unknown
```

```bash
npx tsx tools/bench-ink.ts
```

Before timing an input, `tools/bench-ink.ts` checks that TypeScript, Wasm and
native all produce the same output for it: the same lettering image bytes, the
same opening-words image bytes, and the same geometry (bands, regions, opening,
warnings). All 30 inputs match.

## Results (Node 22, one core of this cloud container, median of up to 30 runs)

Wasm timings include copying the pixels into Wasm memory and the results back
out.

| Input | Size | TS ms | Wasm ms | Native ms | Wasm speed-up | Native speed-up |
|---|---|---|---|---|---|---|
| 24 screenshots (references/, tests/fixtures/lettering/) | 0.05–0.74 MP | 3.6–34.4 each | 2.1–20.1 each | 1.8–18.7 each | 1.53–2.15× | 1.57–2.57× |
| e.g. 9.12.21 PM.png | 618×890 (0.55 MP) | 31.1 | 19.3 | 16.8 | 1.61× | 1.85× |
| e.g. refrain-margin-words.png | 1189×625 (0.74 MP) | 34.3 | 20.1 | 13.3 | 1.70× | 2.57× |
| Zikre Husain p40, whole page @2.5x | 1530×1980 (3.0 MP) | 105.6 | 71.7 | 43.9 | 1.47× | 2.41× |
| same, with the margin-mark pass | 3.0 MP | 148.1 | 86.0 | 61.9 | 1.72× | 2.39× |
| Zikre Husain p40, whole page @4x | 2448×3168 (7.8 MP) | 254.0 | 176.1 | 113.9 | 1.44× | 2.23× |
| same, with the margin-mark pass | 7.8 MP | 358.0 | 223.9 | 166.4 | 1.60× | 2.15× |
| **All 30 inputs** | | **1539** | **950** | **704** | **1.62×** | **2.19×** |

A build with Wasm SIMD (`RUSTFLAGS="-C target-feature=+simd128"`) was no
faster (1.60× overall). The compiler finds little to vectorise in these loops.

## Where the time goes

- **Inside `cleanPixels`** (V8 CPU profile, whole page @2.5x): no single hot
  spot. The time is spread over about ten linear passes over the pixels: the
  coverage loop, image copies and their closures (about 47%), `findBands`
  (15%), `components` (12%), `removeRules` (12%), `box` (8%). These are typed-array loops that V8
  already compiles well, which is why Wasm gains only about 1.6×.
- **In a whole request**, cleaning is a small part:
  - Server screenshot (0.55 MP): `cleanScreenshot` takes about 1260 ms with
    OCR, 342 ms without OCR, and 121 ms without OCR or enhancement. Cleaning
    is about 31 ms of that, so Wasm would save about 12 ms: roughly 1% of a
    real upload.
  - Library verse (page @2.5x): mupdf render about 220 ms, cleaning 105–175
    ms, PNG encode 35–50 ms. Wasm would save 35–60 ms: roughly 10–15%.

## Verdict

The port is easy to get exactly right: byte-identical output on the first
attempt. But the gain is small: 1.6× for Wasm and 2.2× for native on a step
that takes 1–15% of a request. That does not pay for adding a Rust toolchain,
a Wasm build step and a second copy of the cleaner that must be kept in step
with `ink.ts`. In this pipeline the time goes to OCR (tesseract), mupdf
rendering and PNG encoding. Those are the places to look first.
