//! A line-for-line Rust port of `cleanPixels` in src/library/ink.ts (without
//! OCR and without user edits), used only to benchmark it against the
//! TypeScript as WebAssembly and natively. tools/bench-ink.ts checks that
//! both produce the same bytes before timing them.
//!
//! JavaScript numbers are f64, so every fractional value here is f64 too and
//! every rounding goes through `js_round` (Math.round: halves go up).

pub type Band = (i64, i64);

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Rect { pub x: i64, pub y: i64, pub w: i64, pub h: i64 }

#[derive(Clone, Debug)]
pub struct Region { pub r: Rect, pub line_height: f64, pub group: i64, pub top: i64, pub bottom: i64, pub center: f64 }

pub struct Pixels { pub data: Vec<u8>, pub width: usize, pub height: usize }

pub struct Cleaned {
    pub width: i64, pub height: i64, pub bands: Vec<Band>, pub line_height: i64,
    pub regions: Vec<Region>, pub opening: Rect, pub warnings: Vec<&'static str>,
    pub image: Pixels, pub opening_image: Pixels,
}

const NAVY: [u8; 3] = [58, 69, 106];

#[inline]
fn js_round(x: f64) -> f64 { let f = x.floor(); if x - f >= 0.5 { f + 1.0 } else { f } }
#[inline]
fn clamp(v: f64) -> u8 { let r = js_round(v); if r >= 255.0 { 255 } else if r > 0.0 { r as u8 } else { 0 } }

fn median<T: Copy + PartialOrd>(a: &[T], one: T) -> T {
    if a.is_empty() { return one; }
    let mut s = a.to_vec(); s.sort_by(|p, q| p.partial_cmp(q).unwrap()); s[s.len() >> 1]
}
fn lower_median<T: Copy + PartialOrd>(a: &[T], one: T) -> T {
    if a.is_empty() { return one; }
    let mut s = a.to_vec(); s.sort_by(|p, q| p.partial_cmp(q).unwrap()); s[(s.len() - 1) >> 1]
}
fn heights(b: &[Band]) -> Vec<i64> { b.iter().map(|&(a, b)| b - a).collect() }

fn clamp_rect(x: i64, y: i64, w: i64, h: i64, cw: i64, ch: i64) -> Rect {
    let x = (cw - 1).min(x.max(0));
    let y = (ch - 1).min(y.max(0));
    Rect { x, y, w: 1.max((cw - x).min(w)), h: 1.max((ch - y).min(h)) }
}

fn background(rgb: &[u8], w: usize, h: usize) -> [i64; 3] {
    let mut edges = Vec::with_capacity(2 * (w + h));
    for x in 0..w { edges.push(x); edges.push((h - 1) * w + x); }
    for y in 0..h { edges.push(y * w); edges.push(y * w + w - 1); }
    let mut out = [0; 3];
    for (c, o) in out.iter_mut().enumerate() {
        let v: Vec<i64> = edges.iter().map(|&i| rgb[i * 3 + c] as i64).collect();
        *o = median(&v, 1);
    }
    out
}

fn ink_box(alpha: &[u8], w: usize, top: i64, bottom: i64) -> Option<Rect> {
    let (mut x0, mut y0, mut x1, mut y1) = (i64::MAX, i64::MAX, -1i64, -1i64);
    for y in top.max(0)..bottom {
        let row = &alpha[y as usize * w..(y as usize + 1) * w];
        for (x, &v) in row.iter().enumerate() {
            if v > 40 { let x = x as i64; x0 = x0.min(x); x1 = x1.max(x); y0 = y0.min(y); y1 = y1.max(y); }
        }
    }
    if x1 < 0 { None } else { Some(Rect { x: x0, y: y0, w: x1 - x0 + 1, h: y1 - y0 + 1 }) }
}

fn erase(alpha: &mut [u8], w: usize, h: usize, r: Rect) {
    let (x0, x1) = (r.x.max(0), (w as i64).min(r.x + r.w));
    if x1 <= x0 { return; }
    for y in r.y.max(0)..(h as i64).min(r.y + r.h) {
        let base = y as usize * w;
        alpha[base + x0 as usize..base + x1 as usize].fill(0);
    }
}

fn remove_rules(alpha: &mut [u8], w: usize, h: usize) {
    let (wi, hi) = (w as i64, h as i64);
    let (vertical, horizontal) = (50f64.max(h as f64 * 0.23), 100f64.max(w as f64 * 0.52));
    let mut clear: Vec<Rect> = Vec::new();
    for x in 0..w {
        let mut start = -1i64;
        for y in 0..=h {
            if y < h && alpha[y * w + x] > 25 { if start < 0 { start = y as i64; } }
            else if start >= 0 {
                if (y as i64 - start) as f64 > vertical { clear.push(Rect { x: x as i64 - 1, y: start, w: 3, h: y as i64 - start }); }
                start = -1;
            }
        }
    }
    for y in 0..h {
        let mut start = -1i64;
        for x in 0..=w {
            if x < w && alpha[y * w + x] > 25 { if start < 0 { start = x as i64; } }
            else if start >= 0 {
                if (x as i64 - start) as f64 > horizontal { clear.push(Rect { x: start, y: y as i64 - 1, w: x as i64 - start, h: 3 }); }
                start = -1;
            }
        }
    }
    let mut visited = vec![0u8; w * h];
    let mut pixels: Vec<usize> = Vec::new();
    for r in &clear {
        let seed = if r.h > r.w { r.y * wi + (wi - 1).min(r.x + 1) } else { (hi - 1).min(r.y + 1) * wi + r.x } as usize;
        if visited[seed] != 0 || alpha[seed] <= 25 { continue; }
        pixels.clear(); pixels.push(seed); visited[seed] = 1;
        let (mut x0, mut y0) = (seed % w, seed / w); let (mut x1, mut y1) = (x0, y0);
        let mut i = 0;
        while i < pixels.len() {
            let p = pixels[i]; let (x, y) = (p % w, p / w); i += 1;
            x0 = x0.min(x); x1 = x1.max(x); y0 = y0.min(y); y1 = y1.max(y);
            let mut visit = |q: usize| if visited[q] == 0 && alpha[q] > 25 { visited[q] = 1; pixels.push(q); };
            if x > 0 { visit(p - 1); }
            if x < w - 1 { visit(p + 1); }
            if y > 0 { visit(p - w); }
            if y < h - 1 { visit(p + w); }
        }
        let (bw, bh) = ((x1 - x0 + 1) as f64, (y1 - y0 + 1) as f64);
        if (bh > vertical && bh / bw > 25.0) || (bw > horizontal && bw / bh > 25.0) { for &p in &pixels { alpha[p] = 0; } }
    }
}

pub fn find_bands(alpha: &[u8], w: usize, h: usize, attach_marks: bool) -> Vec<Band> {
    let mut raw: Vec<Band> = Vec::new();
    let mut start = -1i64;
    let need = 2f64.max(w as f64 * 0.0015);
    for y in 0..=h {
        let on = y < h && alpha[y * w..(y + 1) * w].iter().filter(|&&v| v > 55).count() as f64 >= need;
        if on && start < 0 { start = y as i64; }
        if !on && start >= 0 { raw.push((start, y as i64)); start = -1; }
    }
    if !attach_marks { return raw; }
    let mut tall: Vec<i64> = heights(&raw).into_iter().filter(|&v| v >= 4).collect();
    tall.sort();
    let typical = tall.get((tall.len() as f64 * 0.7).floor() as usize).copied().unwrap_or(10) as f64;
    let mut main: Vec<Band> = raw.iter().copied().filter(|&(a, b)| (b - a) as f64 >= typical * 0.4).collect();
    if main.is_empty() { return raw; }
    for &(a, b) in &raw {
        if (b - a) as f64 >= typical * 0.4 { continue; }
        let mut best = 0; let mut gap = i64::MAX;
        for (k, l) in main.iter().enumerate() { let g = 0.max(a - l.1).max(l.0 - b); if g < gap { gap = g; best = k; } }
        let l = &mut main[best]; l.0 = l.0.min(a); l.1 = l.1.max(b);
    }
    main.sort_by_key(|b| b.0);
    let mut merged: Vec<Band> = Vec::new();
    for band in main {
        match merged.last_mut() { Some(last) if band.0 <= last.1 => last.1 = last.1.max(band.1), _ => merged.push(band) }
    }
    merged
}

fn centre(alpha: &[u8], w: usize, a: i64, b: i64) -> f64 {
    let (mut mass, mut moment) = (0f64, 0f64);
    for y in a..b {
        let row: u64 = alpha[y as usize * w..(y as usize + 1) * w].iter().map(|&v| v as u64).sum();
        mass += row as f64; moment += row as f64 * y as f64;
    }
    if mass != 0.0 { moment / mass } else { (a + b) as f64 / 2.0 }
}

#[derive(Clone, Copy)]
struct Comp { x0: i64, y0: i64, x1: i64, y1: i64, n: i64 }

fn components(alpha: &[u8], w: usize, h: usize) -> (Vec<i32>, Vec<Comp>) {
    let mut label = vec![0i32; w * h];
    let mut comps: Vec<Comp> = Vec::new();
    let mut stack: Vec<usize> = Vec::new();
    for start in 0..alpha.len() {
        if label[start] != 0 || alpha[start] <= 60 { continue; }
        let id = comps.len() as i32 + 1;
        let mut c = Comp { x0: w as i64, y0: h as i64, x1: -1, y1: -1, n: 0 };
        label[start] = id; stack.push(start);
        while let Some(p) = stack.pop() {
            let (x, y) = ((p % w) as i64, (p / w) as i64);
            c.n += 1; c.x0 = c.x0.min(x); c.x1 = c.x1.max(x); c.y0 = c.y0.min(y); c.y1 = c.y1.max(y);
            for dy in -1..=1i64 { for dx in -1..=1i64 {
                let (nx, ny) = (x + dx, y + dy);
                if nx < 0 || ny < 0 || nx >= w as i64 || ny >= h as i64 { continue; }
                let q = ny as usize * w + nx as usize;
                if label[q] == 0 && alpha[q] > 60 { label[q] = id; stack.push(q); }
            } }
        }
        comps.push(c);
    }
    (label, comps)
}

fn clear_components(alpha: &mut [u8], w: usize, h: usize, label: &[i32], ids: &[i64], b: Rect, fringe: i64) {
    for y in 0.max(b.y - fringe)..=(h as i64 - 1).min(b.y + b.h - 1 + fringe) {
        for x in 0.max(b.x - fringe)..=(w as i64 - 1).min(b.x + b.w - 1 + fringe) {
            let p = y as usize * w + x as usize;
            if label[p] == 0 || ids.contains(&(label[p] as i64)) { alpha[p] = 0; }
        }
    }
}

fn remove_dashed_edges(alpha: &mut [u8], w: usize, h: usize, label: &[i32], comps: &[Comp]) -> Vec<bool> {
    struct Thin { c: Comp, id: usize, cx: f64 }
    let mut thin: Vec<Thin> = comps.iter().enumerate().map(|(i, &c)| Thin { c, id: i + 1, cx: (c.x0 + c.x1) as f64 / 2.0 })
        .filter(|t| (t.c.x1 - t.c.x0 + 1) as f64 <= 4f64.max(w as f64 * 0.008) && (t.c.y1 - t.c.y0 + 1) as f64 <= h as f64 * 0.08)
        .collect();
    thin.sort_by(|a, b| a.cx.partial_cmp(&b.cx).unwrap());
    let mut lines: Vec<Vec<usize>> = Vec::new();
    for (k, t) in thin.iter().enumerate() {
        match lines.last_mut() { Some(line) if t.cx - thin[line[0]].cx <= 3.0 => line.push(k), _ => lines.push(vec![k]) }
    }
    let mut dashed = vec![false; comps.len() + 1];
    let mut own = vec![false; comps.len() + 1];
    for line in &lines {
        if line.len() < 5 { continue; }
        let (top, bottom) = (line.iter().map(|&k| thin[k].c.y0).min().unwrap(), line.iter().map(|&k| thin[k].c.y1).max().unwrap());
        if ((bottom - top) as f64) < h as f64 * 0.4 { continue; }
        let (x0, x1) = (line.iter().map(|&k| thin[k].c.x0).min().unwrap(), line.iter().map(|&k| thin[k].c.x1).max().unwrap());
        for &k in line { own[thin[k].id] = true; }
        let others = || comps.iter().enumerate().filter(|(i, _)| !own[i + 1]).map(|(_, c)| c);
        let outer_left = others().all(|c| c.x1 >= x0 || c.y1 < top || c.y0 > bottom);
        let outer_right = others().all(|c| c.x0 <= x1 || c.y1 < top || c.y0 > bottom);
        let inside = others().any(|c| c.x0 < x0 && c.x1 > x1 && c.y0 <= bottom && c.y1 >= top);
        let mut skip = inside || !(outer_left || outer_right);
        if !skip {
            let hs: Vec<i64> = line.iter().map(|&k| thin[k].c.y1 - thin[k].c.y0 + 1).collect();
            let t = 12f64.max(lower_median(&hs, 1) as f64);
            let touching = line.iter().filter(|&&k| { let tc = thin[k].c; others().any(|c| (c.y0 as f64) <= tc.y1 as f64 + t * 0.5 && (c.y1 as f64) >= tc.y0 as f64 - t * 0.5
                && ((c.x0 - tc.x1).max(tc.x0 - c.x1) as f64) < t * 1.5) }).count();
            skip = touching as f64 > line.len() as f64 * 0.2;
        }
        if !skip {
            for &k in line {
                let t = &thin[k]; dashed[t.id] = true;
                clear_components(alpha, w, h, label, &[t.id as i64], Rect { x: t.c.x0, y: t.c.y0, w: t.c.x1 - t.c.x0 + 1, h: t.c.y1 - t.c.y0 + 1 }, 1);
            }
        }
        for &k in line { own[thin[k].id] = false; }
    }
    dashed
}

struct Cluster { x0: i64, y0: i64, x1: i64, y1: i64, n: i64, ids: Vec<i64> }

fn remove_margin_marks(alpha: &mut [u8], colors: &[u8], w: usize, h: usize) {
    let (label, found) = components(alpha, w, h);
    let dashed = remove_dashed_edges(alpha, w, h, &label, &found);
    let comps: Vec<Comp> = found.iter().enumerate()
        .map(|(i, &c)| if dashed[i + 1] { Comp { x0: -1_000_000_000, x1: -1_000_000_000, y0: -1_000_000_000, y1: -1_000_000_000, ..c } } else { c }).collect();
    if comps.len() < 2 { return; }
    let tt: Vec<i64> = heights(&find_bands(alpha, w, h, true)).into_iter().filter(|&v| v >= 4).collect();
    let t = lower_median(&tt, 1) as f64;
    let mut parent: Vec<usize> = (0..comps.len()).collect();
    fn find(parent: &mut [usize], i: usize) -> usize {
        let mut r = i; while parent[r] != r { r = parent[r]; }
        let mut k = i; while parent[k] != r { let next = parent[k]; parent[k] = r; k = next; }
        r
    }
    let mut order: Vec<usize> = (0..comps.len()).collect();
    order.sort_by_key(|&i| comps[i].x0);
    for i in 0..order.len() {
        let a = comps[order[i]];
        let mut j = i + 1;
        while j < order.len() && (comps[order[j]].x0 as f64) <= a.x1 as f64 + t * 0.3 {
            let b = comps[order[j]];
            if (a.y0 as f64) <= b.y1 as f64 + t * 0.15 && (b.y0 as f64) <= a.y1 as f64 + t * 0.15 {
                let (ri, rj) = (find(&mut parent, order[i]), find(&mut parent, order[j]));
                parent[ri] = rj;
            }
            j += 1;
        }
    }
    let mut slot = vec![usize::MAX; comps.len()];
    let mut clusters: Vec<Cluster> = Vec::new();
    for (i, c) in comps.iter().enumerate() {
        let r = find(&mut parent, i);
        if slot[r] == usize::MAX { slot[r] = clusters.len(); clusters.push(Cluster { x0: c.x0, y0: c.y0, x1: c.x1, y1: c.y1, n: c.n, ids: vec![i as i64 + 1] }); }
        else { let k = &mut clusters[slot[r]]; k.x0 = k.x0.min(c.x0); k.x1 = k.x1.max(c.x1); k.y0 = k.y0.min(c.y0); k.y1 = k.y1.max(c.y1); k.n += c.n; k.ids.push(i as i64 + 1); }
    }
    let candidates: Vec<&Cluster> = clusters.iter().filter(|c| {
        let (cw, ch) = ((c.x1 - c.x0 + 1) as f64, (c.y1 - c.y0 + 1) as f64);
        if ch > t * 0.85 || ch < t * 0.2 || cw > t * 1.5 || c.ids.len() > 4 { return false; }
        let (mut left, mut right) = (f64::NEG_INFINITY, f64::INFINITY);
        for (i, o) in comps.iter().enumerate() {
            if c.ids.contains(&(i as i64 + 1)) || (o.y1 as f64) < c.y0 as f64 - t * 0.2 || (o.y0 as f64) > c.y1 as f64 + t * 0.2 { continue; }
            if o.x1 < c.x0 { left = left.max(o.x1 as f64); }
            else if o.x0 > c.x1 { right = right.min(o.x0 as f64); }
            else { return false; }
        }
        (left == f64::NEG_INFINITY && right - c.x1 as f64 >= t * 0.45) || (right == f64::INFINITY && c.x0 as f64 - left >= t * 0.45)
    }).collect();
    if candidates.is_empty() { return; }
    let rect = |c: &Cluster| Rect { x: c.x0, y: c.y0, w: c.x1 - c.x0 + 1, h: c.y1 - c.y0 + 1 };
    let mut rest = alpha.to_vec();
    for c in &candidates { clear_components(&mut rest, w, h, &label, &c.ids, rect(c), 2); }
    let rows: Vec<Band> = find_bands(&rest, w, h, true).into_iter().filter(|&(a, b)| (b - a) as f64 >= t * 0.4).collect();
    let centres: Vec<f64> = rows.iter().map(|&(a, b)| centre(&rest, w, a, b)).collect();
    let pitch = if centres.len() > 1 { lower_median(&centres.windows(2).map(|p| p[1] - p[0]).collect::<Vec<_>>(), 1.0) } else { 0.0 };
    for c in &candidates {
        let (cw, ch) = ((c.x1 - c.x0 + 1) as f64, (c.y1 - c.y0 + 1) as f64);
        let cy = (c.y0 + c.y1) as f64 / 2.0;
        let mut coloured = 0i64;
        for &id in &c.ids {
            let k = comps[id as usize - 1];
            for y in k.y0..=k.y1 { for x in k.x0..=k.x1 {
                if x < 0 || y < 0 || x >= w as i64 || y >= h as i64 { continue; }
                let p = y as usize * w + x as usize;
                if label[p] as i64 == id && colors[p * 3] as u32 + colors[p * 3 + 1] as u32 + colors[p * 3 + 2] as u32 > 0 { coloured += 1; }
            } }
        }
        let n = c.n as f64;
        let badge = n / (cw * ch) >= 0.5 && ch >= t * 0.3 && cw / ch >= 0.5 && cw / ch <= 2.0 && coloured as f64 >= n * 0.5;
        let level = comps.iter().enumerate().any(|(i, o)| !c.ids.contains(&(i as i64 + 1)) && (o.y1 - o.y0 + 1) as f64 >= t * 0.25
            && ((o.x0 - c.x1).max(c.x0 - o.x1) as f64) < t * 3.0
            && (o.y1.min(c.y1) - o.y0.max(c.y0)) as f64 >= ch.min((o.y1 - o.y0 + 1) as f64) * 0.6);
        let nearest = centres.iter().map(|r| (r - cy).abs()).fold(f64::INFINITY, f64::min);
        let between = pitch > 0.0 && nearest > pitch * 0.3 && !level;
        if badge || between { clear_components(alpha, w, h, &label, &c.ids, rect(c), 2); }
    }
}

fn split_merged_rows(alpha: &[u8], w: usize, bands: Vec<Band>) -> Vec<Band> {
    if bands.len() < 2 { return bands; }
    let normal = lower_median(&heights(&bands), 1) as f64;
    let mut out = Vec::new();
    let mut pending: Vec<Band> = bands.into_iter().rev().collect();
    while let Some((a, b)) = pending.pop() {
        if ((b - a) as f64) < normal * 1.7 { out.push((a, b)); continue; }
        let profile: Vec<i64> = (a..b).map(|y| alpha[y as usize * w..(y as usize + 1) * w].iter().filter(|&&v| v > 55).count() as i64).collect();
        let peak = *profile.iter().max().unwrap();
        let mut cut: i64 = -1;
        let (lo, hi) = (js_round((b - a) as f64 * 0.3) as i64, js_round((b - a) as f64 * 0.7) as i64);
        for i in lo..=hi { if (i as usize) < profile.len() && (cut < 0 || profile[i as usize] < profile[cut as usize]) { cut = i; } }
        if cut < 0 || profile[cut as usize] as f64 > peak as f64 * 0.12 { out.push((a, b)); continue; }
        pending.push((a + cut + 1, b)); pending.push((a, a + cut));
    }
    out
}

/// `cleanPixels(source, {}, { marks })` without a recognizer.
pub fn clean_pixels(data: &[u8], width: usize, height: usize, channels: usize, marks: bool) -> Result<Cleaned, &'static str> {
    let n = width * height;
    let flat;
    let rgb: &[u8] = if channels == 4 {
        let mut d = vec![0u8; n * 3];
        for i in 0..n {
            let a = data[i * 4 + 3] as f64 / 255.0;
            for c in 0..3 { d[i * 3 + c] = clamp(data[i * 4 + c] as f64 * a + 255.0 * (1.0 - a)); }
        }
        flat = d; &flat
    } else { &data[..n * 3] };
    let (w, h) = (width, height);
    let bg = background(rgb, w, h);
    let dark = *bg.iter().max().unwrap() < 128;
    let mut alpha = vec![0u8; n];
    let mut colors = vec![0u8; n * 3];
    let (b0, b1, b2) = (bg[0] as f64, bg[1] as f64, bg[2] as f64);
    let d = |b: i64| 1f64.max(if dark { 255 - b } else { b } as f64);
    let (d0, d1, d2) = (d(bg[0]), d(bg[1]), d(bg[2]));
    for i in 0..n {
        let (r, g, b) = (rgb[i * 3], rgb[i * 3 + 1], rgb[i * 3 + 2]);
        let (rf, gf, bf) = (r as f64, g as f64, b as f64);
        let coverage = if dark { ((rf - b0) / d0).max((gf - b1) / d1).max((bf - b2) / d2) }
            else { ((b0 - rf) / d0).max((b1 - gf) / d1).max((b2 - bf) / d2) };
        if coverage < 0.045 { continue; }
        alpha[i] = clamp(coverage * 255.0);
        if r.max(g).max(b) - r.min(g).min(b) > 45 {
            let a = coverage.max(0.01);
            colors[i * 3] = clamp((rf - (1.0 - a) * b0) / a);
            colors[i * 3 + 1] = clamp((gf - (1.0 - a) * b1) / a);
            colors[i * 3 + 2] = clamp((bf - (1.0 - a) * b2) / a);
        }
    }
    remove_rules(&mut alpha, w, h);
    {
        let raw = find_bands(&alpha, w, h, false);
        let tall: Vec<i64> = heights(&raw).into_iter().filter(|&v| v >= 10).collect();
        let typical = median(&tall, 1) as f64;
        for (i, &(a, b)) in raw.iter().enumerate() {
            if !((a <= 1 || b >= h as i64 - 1) && ((b - a) as f64) < typical * 0.55) { continue; }
            let inward = if a <= 1 { raw.get(i + 1) } else if i > 0 { raw.get(i - 1) } else { None };
            let gap = inward.map(|v| if a <= 1 { v.0 - b } else { a - v.1 } as f64).unwrap_or(f64::INFINITY);
            if raw.len() > 1 && gap < typical * 0.2 { continue; }
            erase(&mut alpha, w, h, Rect { x: 0, y: a, w: w as i64, h: b - a });
        }
    }
    if marks && n <= 12_000_000 { remove_margin_marks(&mut alpha, &colors, w, h); }
    let mut warnings: Vec<&'static str> = Vec::new();
    let typical = median(&heights(&find_bands(&alpha, w, h, true)), 1) as f64;
    let bands = split_merged_rows(&alpha, w, find_bands(&alpha, w, h, true));
    let bounds = ink_box(&alpha, w, 0, h as i64).ok_or("No complete text found. Try a screenshot containing a complete verse.")?;
    let padding = 3i64.max(js_round(typical * 0.09) as i64);
    let t = clamp_rect(bounds.x - padding, bounds.y - padding, bounds.w + padding * 2, bounds.h + padding * 2, w as i64, h as i64);
    let (tx, ty, tw, th) = (t.x as usize, t.y as usize, t.w as usize, t.h as usize);
    let mut image = vec![0u8; tw * th * 4];
    for y in 0..th { for x in 0..tw {
        let i = (y + ty) * w + x + tx; let o = (y * tw + x) * 4;
        image[o] = colors[i * 3]; image[o + 1] = colors[i * 3 + 1]; image[o + 2] = colors[i * 3 + 2]; image[o + 3] = alpha[i];
    } }
    let final_bands: Vec<Band> = bands.iter().map(|&(a, b)| (0.max(a - t.y), t.h.min(b - t.y)))
        .filter(|&(a, b)| b > a && ink_box(&alpha, w, a + t.y, b + t.y).is_some()).collect();
    if final_bands.is_empty() { return Err("No complete text found. Try a screenshot containing a complete verse."); }
    let centres: Vec<f64> = final_bands.iter().map(|&(a, b)| centre(&alpha, w, a + t.y, b + t.y) - t.y as f64).collect();
    let pitches: Vec<f64> = centres.windows(2).map(|p| p[1] - p[0]).collect();
    let mut sorted = pitches.clone(); sorted.sort_by(|p, q| p.partial_cmp(q).unwrap());
    let base_pitch = if pitches.len() >= 2 { sorted[(sorted.len() - 1) / 4] } else { f64::INFINITY };
    let ink_at = |y: i64| alpha[(y as usize + ty) * w + tx..(y as usize + ty) * w + tx + tw].iter().any(|&v| v > 55);
    let mut group = 0;
    let mut regions: Vec<Region> = Vec::new();
    for (i, &(core0, core1)) in final_bands.iter().enumerate() {
        if i > 0 && pitches[i - 1] > base_pitch * 1.25 { group += 1; }
        let (mut a, mut b) = (core0, core1);
        let above = if i > 0 { ((final_bands[i - 1].1 + a) as f64 / 2.0).ceil() as i64 } else { 0 };
        let below = if i + 1 < final_bands.len() { ((b + final_bands[i + 1].0) as f64 / 2.0).floor() as i64 } else { t.h };
        while a > above && ink_at(a - 1) { a -= 1; }
        while b < below && ink_at(b) { b += 1; }
        let ink = ink_box(&alpha, w, a + t.y, b + t.y).unwrap();
        let y = 0.max(a - padding).max(if i > 0 { ((final_bands[i - 1].1 + a) as f64 / 2.0).ceil() as i64 } else { 0 });
        let end = t.h.min(b + padding).min(if i + 1 < final_bands.len() { ((b + final_bands[i + 1].0) as f64 / 2.0).floor() as i64 } else { t.h });
        let x = 0.max(ink.x - t.x - padding);
        let core = (core1 - core0) as f64;
        let unresolved = core > 80.0 && ink.w as f64 / core < 2.5;
        if unresolved { warnings.push("Some closely joined lines could not be separated. Check their size; crop into complete verses if needed."); }
        let line_height = if unresolved { core.min(20f64.max(ink.w as f64 / 12.0)) } else { core };
        regions.push(Region { r: Rect { x, y, w: (t.w - x).min(ink.w + padding * 2), h: end - y }, line_height, group, top: a, bottom: b, center: js_round(centres[i] * 10.0) / 10.0 });
    }
    let first = regions[0].clone();
    let mut columns: Vec<Band> = Vec::new();
    let mut run = -1i64;
    for x in first.r.x..=first.r.x + first.r.w {
        let mut ink = false;
        if x < first.r.x + first.r.w { for y in first.r.y..first.r.y + first.r.h { if alpha[(y as usize + ty) * w + x as usize + tx] > 55 { ink = true; break; } } }
        if ink && run < 0 { run = x; }
        if !ink && run >= 0 { columns.push((run, x)); run = -1; }
    }
    let mut words: Vec<Band> = Vec::new();
    for c in columns {
        match words.last_mut() { Some(p) if ((c.0 - p.1) as f64) < first.line_height * 0.16 => p.1 = c.1, _ => words.push(c) }
    }
    let selected = if words.len() > 6 { &words[words.len() - 5..] } else { &words[..] };
    let opening = if !selected.is_empty() {
        let x = 0.max(selected[0].0 - padding);
        Rect { x, y: first.r.y, w: t.w.min(selected.last().unwrap().1 + padding) - x, h: first.r.h }
    } else { first.r };
    let (ow, oh) = (1.max((t.w - opening.x).min(opening.w)) as usize, 1.max((t.h - opening.y).min(opening.h)) as usize);
    let (ox, oy) = (opening.x as usize, opening.y as usize);
    let mut navy = vec![0u8; ow * oh * 4];
    for y in 0..oh { for x in 0..ow {
        let o = (y * ow + x) * 4;
        navy[o..o + 3].copy_from_slice(&NAVY); navy[o + 3] = alpha[(y + oy + ty) * w + x + ox + tx];
    } }
    let fh = heights(&final_bands);
    if median(&fh, 1) < 20 { warnings.push("Low-resolution source: a larger original screenshot or PDF will print more clearly."); }
    Ok(Cleaned {
        width: t.w, height: t.h, line_height: median(&fh, 1), bands: final_bands, regions,
        opening: Rect { x: ox as i64, y: oy as i64, w: ow as i64, h: oh as i64 }, warnings,
        image: Pixels { data: image, width: tw, height: th }, opening_image: Pixels { data: navy, width: ow, height: oh },
    })
}

/// The geometry as JSON, shaped like the TypeScript result's fields.
pub fn geometry_json(c: &Cleaned) -> String {
    let rect = |r: &Rect| format!("\"x\":{},\"y\":{},\"w\":{},\"h\":{}", r.x, r.y, r.w, r.h);
    let bands: Vec<String> = c.bands.iter().map(|b| format!("[{},{}]", b.0, b.1)).collect();
    let regions: Vec<String> = c.regions.iter().map(|g| format!("{{{},\"lineHeight\":{},\"group\":{},\"top\":{},\"bottom\":{},\"center\":{}}}",
        rect(&g.r), g.line_height, g.group, g.top, g.bottom, g.center)).collect();
    let warnings: Vec<String> = c.warnings.iter().map(|w| format!("\"{}\"", w)).collect();
    format!("{{\"width\":{},\"height\":{},\"bands\":[{}],\"lineHeight\":{},\"regions\":[{}],\"opening\":{{{}}},\"warnings\":[{}]}}",
        c.width, c.height, bands.join(","), c.line_height, regions.join(","), rect(&c.opening), warnings.join(","))
}

#[cfg(target_arch = "wasm32")]
mod wasm {
    use std::cell::RefCell;
    thread_local! { static OUT: RefCell<(String, Vec<u8>, Vec<u8>, [u32; 4])> = RefCell::new(Default::default()); }

    #[no_mangle]
    pub extern "C" fn alloc(n: usize) -> *mut u8 { let mut v = Vec::<u8>::with_capacity(n); let p = v.as_mut_ptr(); std::mem::forget(v); p }
    #[no_mangle]
    pub unsafe extern "C" fn dealloc(p: *mut u8, n: usize) { drop(Vec::from_raw_parts(p, 0, n)); }

    /// Cleans `w`×`h` pixels at `p`; the result is read through `out`.
    #[no_mangle]
    pub unsafe extern "C" fn clean(p: *const u8, w: u32, h: u32, channels: u32, marks: u32) -> u32 {
        let data = std::slice::from_raw_parts(p, (w * h * channels) as usize);
        let result = super::clean_pixels(data, w as usize, h as usize, channels as usize, marks != 0);
        OUT.with(|o| {
            let mut o = o.borrow_mut();
            match result {
                Ok(c) => { *o = (super::geometry_json(&c), c.image.data, c.opening_image.data, [c.image.width as u32, c.image.height as u32, c.opening_image.width as u32, c.opening_image.height as u32]); 1 }
                Err(e) => { *o = (format!("{{\"error\":\"{}\"}}", e), Vec::new(), Vec::new(), [0; 4]); 0 }
            }
        })
    }

    /// 0/1: JSON ptr/len, 2/3: image ptr/len, 4/5: opening ptr/len, 6..9: image w, h, opening w, h.
    #[no_mangle]
    pub extern "C" fn out(field: u32) -> u32 {
        OUT.with(|o| {
            let o = o.borrow();
            match field {
                0 => o.0.as_ptr() as u32, 1 => o.0.len() as u32,
                2 => o.1.as_ptr() as u32, 3 => o.1.len() as u32,
                4 => o.2.as_ptr() as u32, 5 => o.2.len() as u32,
                k => o.3[(k - 6) as usize],
            }
        })
    }
}
