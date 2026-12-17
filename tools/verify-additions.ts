// Checks the kalams the library takes from server/library/additions.pdf
// (tools/build_additions.py), through the app's own renderer and cleaner:
// every verse comes out with the rows it should have, as one stanza, at the
// kalam's one lettering size; a whole kalam's blocks split into its verses.
//   npx tsx tools/verify-additions.ts [folder for contact sheets]
import assert from 'node:assert/strict';
import { mkdir, readFile } from 'node:fs/promises';
import sharp from 'sharp';
import { cleanScreenshot } from '../server/ink';
import { closeLibrary, libraryGeometry, libraryImage, libraryPlan, libraryRows } from '../server/library';

const out = process.argv[2];
if (out) await mkdir(out, { recursive: true });
const lib = libraryGeometry();
if (!lib?.extra) { console.log('The library takes no kalams from a second PDF: nothing to check.'); process.exit(0); }
const additions = JSON.parse(await readFile('server/library/additions.json', 'utf8')) as { kalams: { replace?: number; title?: string; st: unknown[]; rows: number }[] };
const index = JSON.parse(await readFile('public/library/index.json', 'utf8')) as { kalams: { t: string; v: number }[] };
let added = lib.kalams.length - additions.kalams.filter((a) => a.replace === undefined).length;
const clean = async (id: string) => cleanScreenshot(await libraryImage(id, { keepOpen: true }), {}, { ocr: false, marks: false, enhance: false, rows: libraryRows(id) });
try {
  for (const a of additions.kalams) {
    const n = a.replace ?? added++;
    const k = lib.kalams[n], name = index.kalams[n].t;
    assert.equal(k.st.length, a.st.length, `${name}: verses`);
    assert.equal(index.kalams[n].v, a.st.length, `${name}: verses in the index`);
    const rows = a.rows / a.st.length;
    const heights: number[] = [], pitches: number[] = [];
    const tiles: Buffer[] = [];
    for (let v = 0; v < k.st.length; v++) {
      const [id, ...more] = libraryPlan(n, [v]).ids;
      assert.equal(more.length, 0, `${name}, verse ${v + 1}: one image`);
      const r = await clean(id);
      assert.equal(r.regions.length, rows, `${name}, verse ${v + 1}: ${r.regions.length} rows, expected ${rows}`);
      assert(r.regions.every((g) => g.group === 0), `${name}, verse ${v + 1}: must be one stanza`);
      assert.deepEqual(r.warnings, [], `${name}, verse ${v + 1}`);
      heights.push(r.lineHeight);
      pitches.push((r.regions.at(-1)!.center - r.regions[0].center) / (rows - 1));
      if (out) tiles.push(await sharp(r.png).flatten({ background: '#fff' }).resize({ width: 560, height: 420, fit: 'inside' }).extend({ top: 6, bottom: 6, left: 6, right: 6, background: '#fff' }).png().toBuffer());
    }
    const spread = (x: number[]) => `${Math.min(...x).toFixed(0)}-${Math.max(...x).toFixed(0)}`;
    const sorted = [...pitches].sort((p, q) => p - q), mid = sorted[sorted.length >> 1];
    assert(sorted[0] > mid * 0.94 && sorted.at(-1)! < mid * 1.06, `${name}: every verse at one line pitch (${spread(pitches)} px)`);
    // The whole kalam: its blocks hold every verse, a stanza each.
    const all = libraryPlan(n, null).ids;
    let stanzas = 0;
    for (const id of all) {
      const r = await clean(id);
      stanzas += new Set(r.regions.map((g) => g.group)).size;
      assert.equal(r.regions.length % rows, 0, `${name}, ${id}: whole verses`);
    }
    assert.equal(stanzas, k.st.length, `${name}: ${stanzas} stanzas in the whole kalam, expected ${k.st.length}`);
    console.log(`${name}: ${k.st.length} verses of ${rows} rows; row ink ${spread(heights)} px, pitch ${spread(pitches)} px; whole kalam in ${all.length} images`);
    if (out) {
      for (let s = 0; s < tiles.length; s += 12) {
        const part = tiles.slice(s, s + 12);
        const metas = await Promise.all(part.map((t) => sharp(t).metadata()));
        const rowH = [0, 1, 2, 3].map((r) => Math.max(0, ...metas.slice(r * 3, r * 3 + 3).map((m) => m.height ?? 0)));
        const top = (r: number) => rowH.slice(0, r).reduce((x, y) => x + y, 0);
        await sharp({ create: { width: 572 * 3, height: Math.max(1, top(4)), channels: 3, background: '#fff' } })
          .composite(part.map((input, i) => ({ input, left: (i % 3) * 572, top: top(Math.floor(i / 3)) }))).png().toFile(`${out}/${n}-${s / 12}.png`);
      }
    }
  }
} finally {
  await closeLibrary();
}
