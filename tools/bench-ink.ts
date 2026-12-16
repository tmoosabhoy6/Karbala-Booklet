// Benchmark: src/library/ink.ts cleanPixels in TypeScript against its Rust
// port (tools/ink-wasm) run as WebAssembly and natively.
//   cargo build --release --manifest-path tools/ink-wasm/Cargo.toml
//   cargo build --release --manifest-path tools/ink-wasm/Cargo.toml --lib --target wasm32-unknown-unknown
//   npx tsx tools/bench-ink.ts
// Every input is first checked to come out byte-identical (image, opening
// image, geometry) from TypeScript and from Wasm; only then is it timed.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdir, readdir, readFile, writeFile } from 'node:fs/promises';
import sharp from 'sharp';
import * as mupdf from 'mupdf';
import { cleanPixels, type Pixels } from '../src/library/ink';

const crate = 'tools/ink-wasm/target';
const wasmFile = process.env.WASM ?? `${crate}/wasm32-unknown-unknown/release/ink_wasm.wasm`;
const { instance } = await WebAssembly.instantiate(await readFile(wasmFile));
const w = instance.exports as unknown as {
  memory: WebAssembly.Memory; alloc(n: number): number; dealloc(p: number, n: number): void;
  clean(p: number, w: number, h: number, ch: number, marks: number): number; out(f: number): number;
};

/** Wasm cleanPixels, with the copies in and out that a caller would pay for. */
function cleanWasm(src: Pixels, marks: boolean) {
  const p = w.alloc(src.data.length);
  new Uint8Array(w.memory.buffer, p, src.data.length).set(src.data);
  w.clean(p, src.width, src.height, src.channels, marks ? 1 : 0);
  w.dealloc(p, src.data.length);
  const mem = () => new Uint8Array(w.memory.buffer);
  const geometry = JSON.parse(new TextDecoder().decode(mem().slice(w.out(0), w.out(0) + w.out(1))));
  if (geometry.error) throw new Error(geometry.error);
  return { geometry, image: mem().slice(w.out(2), w.out(2) + w.out(3)), opening: mem().slice(w.out(4), w.out(4) + w.out(5)) };
}

interface Input { name: string; pixels: Pixels; marks: boolean }
const inputs: Input[] = [];
for (const dir of ['references', 'tests/fixtures/lettering']) {
  for (const f of (await readdir(dir)).filter((f) => f.endsWith('.png')).sort()) {
    const { data, info } = await sharp(`${dir}/${f}`).raw().toBuffer({ resolveWithObject: true });
    inputs.push({ name: f.replace('Screenshot 2026-10-27 at ', ''), pixels: { data: new Uint8Array(data), width: info.width, height: info.height, channels: info.channels as 3 | 4 }, marks: true });
  }
}
// Library-scale renders from the PDF the library is built from: a block is a
// strip of a page at zoom 2.5–5 (src/library/geometry.ts zoomOf), so whole
// pages at 2.5 and 4 bound it from above.
const doc = mupdf.Document.openDocument(await readFile('references/Zikre Husain AS 1446.pdf'), 'application/pdf');
for (const [page, zoom] of [[40, 2.5], [40, 4], [200, 2.5]] as const) {
  const pix = doc.loadPage(page).toPixmap(mupdf.Matrix.scale(zoom, zoom), mupdf.ColorSpace.DeviceRGB, false);
  const pixels: Pixels = { data: new Uint8Array(pix.getPixels()), width: pix.getWidth(), height: pix.getHeight(), channels: 3 };
  inputs.push({ name: `PDF p${page} @${zoom}x`, pixels, marks: false });
  inputs.push({ name: `PDF p${page} @${zoom}x +marks`, pixels, marks: true });
}

async function time(run: () => unknown, budget = 1500) {
  for (let i = 0; i < 2; i++) await run();
  const times: number[] = [];
  const start = performance.now();
  while (times.length < 5 || (times.length < 30 && performance.now() - start < budget)) {
    const t = performance.now(); await run(); times.push(performance.now() - t);
  }
  return times.sort((a, b) => a - b)[times.length >> 1];
}

const pick = (g: any) => JSON.stringify({ width: g.width, height: g.height, bands: g.bands, lineHeight: g.lineHeight, regions: g.regions, opening: g.opening, warnings: g.warnings });
await mkdir('tmp', { recursive: true });
const native = `${crate}/release/bench`;
const rows: string[] = [];
let totals = [0, 0, 0];
for (const { name, pixels, marks } of inputs) {
  const ts = await cleanPixels(pixels, {}, { marks });
  const rs = cleanWasm(pixels, marks);
  assert.equal(pick(rs.geometry), pick(ts), `${name}: geometry differs`);
  assert(Buffer.from(rs.image).equals(Buffer.from(ts.image.data)), `${name}: image differs`);
  assert(Buffer.from(rs.opening).equals(Buffer.from(ts.openingImage.data)), `${name}: opening image differs`);
  const tsMs = await time(() => cleanPixels(pixels, {}, { marks }));
  const wasmMs = await time(() => cleanWasm(pixels, marks));
  await writeFile('tmp/bench.raw', pixels.data);
  const out = JSON.parse(execFileSync(native, ['tmp/bench.raw', `${pixels.width}`, `${pixels.height}`, `${pixels.channels}`, marks ? '1' : '0', '15']).toString());
  assert.equal(pick(out.json), pick(ts), `${name}: native geometry differs`);
  totals = [totals[0] + tsMs, totals[1] + wasmMs, totals[2] + out.ms];
  const mp = (pixels.width * pixels.height / 1e6).toFixed(2);
  rows.push(`| ${name} | ${pixels.width}×${pixels.height} (${mp} MP) | ${tsMs.toFixed(1)} | ${wasmMs.toFixed(1)} | ${out.ms.toFixed(1)} | ${(tsMs / wasmMs).toFixed(2)}× | ${(tsMs / out.ms).toFixed(2)}× |`);
  console.error(rows.at(-1));
}
console.log(`Wasm: ${wasmFile}\n`);
console.log('| Input | Size | TS ms | Wasm ms | Native ms | Wasm speed-up | Native speed-up |\n|---|---|---|---|---|---|---|');
console.log(rows.join('\n'));
console.log(`| **All ${inputs.length}** | | ${totals[0].toFixed(0)} | ${totals[1].toFixed(0)} | ${totals[2].toFixed(0)} | ${(totals[0] / totals[1]).toFixed(2)}× | ${(totals[0] / totals[2]).toFixed(2)}× |`);
console.log(`\nAll ${inputs.length} inputs identical (image, opening image, geometry) in TypeScript, Wasm and native.`);
