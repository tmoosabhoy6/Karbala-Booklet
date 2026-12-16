// One lettering size per kalam when each verse is its own screenshot
// (src/booklet/paginate.ts kalamImageScales). A screenshot is cut into its
// stanzas, each cleaned as a separate upload (each gets its own HD
// enlargement); they must print at exactly one scale. With every other crop
// enlarged first, as if taken at another zoom, they must still match closely.
//   npx tsx tools/verify-sizes.ts
import assert from 'node:assert/strict';
import { readdir, readFile } from 'node:fs/promises';
import sharp from 'sharp';
import { cleanScreenshot } from '../server/ink';
import { imageBlockFrom, type ImageBlock, type Kalam, type MediaMeta } from '../src/booklet/model';
import { kalamImageScales } from '../src/booklet/paginate';

const dir = 'tests/fixtures/lettering';
let checked = 0;
for (const f of (await readdir(dir)).filter((x) => x.endsWith('.png')).sort()) {
  const input = await readFile(`${dir}/${f}`);
  const { width, height } = await sharp(input).metadata();
  const whole = await cleanScreenshot(input, {}, { ocr: false, enhance: false });
  // The cleaned image is the original trimmed to its ink: where it starts.
  const top = (await sharp(input).flatten({ background: '#fff' }).trim({ threshold: 40 }).toBuffer({ resolveWithObject: true })).info.trimOffsetTop ?? 0;
  const stanzas: [number, number][] = [];
  let group = -1;
  for (const r of whole.regions) {
    if (r.group !== group) stanzas.push([r.top, r.bottom]); else stanzas.at(-1)![1] = r.bottom;
    group = r.group;
  }
  if (stanzas.length < 2) continue;
  for (const zoom of [1, 1.3, 0.75]) {
    const blocks: ImageBlock[] = [];
    const zooms: number[] = [];
    for (const [i, [a, b]] of stanzas.entries()) {
      const from = Math.max(0, (i ? Math.round((stanzas[i - 1][1] + a) / 2) : a - 6) - top - 3);
      const to = Math.min(height!, (i + 1 < stanzas.length ? Math.round((b + stanzas[i + 1][0]) / 2) : b + 6) - top + 3);
      let crop = await sharp(input).extract({ left: 0, top: from, width: width!, height: to - from }).png().toBuffer();
      const z = i % 2 ? zoom : 1;
      if (z !== 1) crop = await sharp(crop).resize({ width: Math.round(width! * z), kernel: 'lanczos3' }).png().toBuffer();
      const { png: _png, openingPng: _opening, ...geometry } = await cleanScreenshot(crop, {}, { ocr: false });
      blocks.push(imageBlockFrom({ id: `m${i}`, rev: 1, ...geometry } as unknown as MediaMeta));
      zooms.push(z);
    }
    assert(blocks.every((b) => b.stroke && b.hd), 'every cleaned screenshot knows its stroke thickness and its enlargement');
    const scales = kalamImageScales({ id: 'k', name: '', blocks } as Kalam);
    // Points per pixel of the uncut screenshot.
    const size = blocks.map((b, i) => scales.get(b.id)! * b.hd! * zooms[i]);
    const spread = Math.max(...size) / Math.min(...size) - 1;
    if (zoom === 1) assert(spread < 0.001, `${f}: verses taken at one zoom print ${(spread * 100).toFixed(1)}% apart in size`);
    else assert(spread < 0.11, `${f}: verses taken at zooms 1 and ${zoom} print ${(spread * 100).toFixed(1)}% apart in size`);
    checked++;
  }
}
assert(checked >= 15, 'enough screenshots with several stanzas were checked');
console.log(`verify-sizes: ${checked} kalams of separately uploaded verses print at one lettering size`);
