"""Builds the kalam library from Zikre Husain AS 1446 (references/).

The PDF lists every kalam on its index pages (title + page link). Each
kalam starts under a pink title box (or at its index link) and ends with a
red ٭٭٭٭٭ ornament. This finds every kalam, its verse rows and stanzas, and
what must never print (page numbers, title boxes, navigation bars, verse
numbers, the ornament), so the server can render any kalam, or chosen
stanzas of a long one, straight from the PDF's vector lettering.

Output:
  server/library/analysis.json  every kalam found (intermediate)
  server/library/library.json   geometry the server renders from
  public/library/index.json     search index (transliterated titles, kinds)
  public/library/contents.json  the index pages' links, for the app's browser

`--extras` adds, after every other kalam, any the index points to that no
kalam covers (Yaseen), then finalizes. Needs PyMuPDF, numpy and Pillow:  python3 tools/build_library.py
Transliterated titles come from tools/library_titles.txt (one per kalam, in
PDF order). `--finalize` rebuilds only the two app files from analysis.json.
"""
import json, os, re, sys, hashlib, unicodedata
from collections import Counter, defaultdict

import numpy as np
import pymupdf as fitz
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, 'references', 'Zikre Husain AS 1446.pdf')
OUT_SERVER = os.path.join(ROOT, 'server', 'library')
OUT_PUBLIC = os.path.join(ROOT, 'public', 'library')

# Index pages (1-based): the master menu, the two verse indexes of the long
# marasi, and every section's index.
INDEX_RANGES = [(1, 3), (62, 110), (1156, 1156), (1173, 1174), (1278, 1279), (1316, 1317),
                (1376, 1404), (2279, 2292), (2711, 2738), (3648, 3667), (4186, 4217)]
VERSE_INDEX = {2, 3}
# Groups of the master menu: first index page (1-based) → kind, label.
GROUPS = [
    (1, 'marathi', 'Marasi'),
    (62, 'naat', 'Rasulullah SAW – Naat'),
    (66, 'noha', 'Rasulullah SAW – Noha & Nasaih'),
    (67, 'manqabat', 'Amirul Mumineen AS – Manqabat'),
    (71, 'noha', 'Amirul Mumineen AS – Noha & Nasaih'),
    (73, 'noha', 'Maulatona Fatema AS'),
    (75, 'noha', 'Imam Hasan AS'),
    (76, 'dua', 'Iltija'),
    (79, 'kalam', 'Imam Husain AS na Mojizaat'),
    (96, 'nasihat', 'Nasiha'),
    (99, 'nasihat', "Nasaih fi Madh Maulana al-Mun'im"),
    (101, 'nasihat', 'Nasaih – Mutafarriq'),
    (103, 'marathi', 'Awliya Kiram'),
    (105, 'kalam', 'Mutafarriq Manzumat'),
    (106, 'kalam', 'Hifz al-Quran & Mutafarriq'),
    (108, 'qasida', 'Mutafarriq Qasaid'),
    (109, 'marathi', 'Marasi Sayyid al-Shuhada (Arabic)'),
    (1156, 'marathi', 'Chehlum Imam Husain AS'),
    (1173, 'marathi', 'Dars ni Majlis'),
    (1278, 'marathi', 'Mithi Shitabi'),
    (1316, 'kalam', 'Karbala ni Shaadi'),
    (1376, 'salam', 'Salam Noha'),
    (2279, 'noha', 'Ahle Bait e Imam Husain AS'),
    (2711, 'noha', 'Matami Noha'),
    (3648, 'madh', 'Madaih – Syedna Mufaddal Saifuddin TUS'),
    (4186, 'madh', 'Madaih – Syedna Mohammed Burhanuddin RA'),
]

PINK = (0.95, 0.86, 0.86)
SCALE = 2  # analysis raster, px per pt
PAGE_TOP = 36  # page number above this line


def rgb(c):
    return ((c >> 16) & 255, (c >> 8) & 255, c & 255)


def near(f, ref, tol=0.03):
    return f is not None and len(f) == 3 and all(abs(a - b) <= tol for a, b in zip(f, ref))


class Book:
    def __init__(self, path):
        self.doc = fitz.open(path)
        self.n = len(self.doc)
        self.index = {p - 1 for a, b in INDEX_RANGES for p in range(a, b + 1)}
        self._spans = {}
        self._chars = {}

    def chars(self, i):
        """Every character on page i with its centre: (x, y, char)."""
        if i not in self._chars:
            out = []
            for b in self.doc[i].get_text('rawdict')['blocks']:
                for l in b.get('lines', []):
                    for sp in l['spans']:
                        for ch in sp['chars']:
                            if not ch['c'].isspace():
                                x0, y0, x1, y1 = ch['bbox']
                                out.append(((x0 + x1) / 2, (y0 + y1) / 2, ch['c']))
            self._chars[i] = out
        return self._chars[i]

    def spans(self, i):
        if i not in self._spans:
            out = []
            for b in self.doc[i].get_text('dict')['blocks']:
                for l in b.get('lines', []):
                    for s in l['spans']:
                        if s['text'].strip():
                            out.append(s)
            self._spans[i] = out
        return self._spans[i]

    # ---- kalam starts ---------------------------------------------------
    def index_rows(self):
        rows = []
        for i in sorted(self.index):
            for l in self.doc[i].get_links():
                if l['kind'] != 1 or l['from'].width <= 100:
                    continue
                to = l.get('to')
                rows.append({'ip': i, 'rect': list(l['from']), 't': l['page'], 'y': to.y if to else 0})
        return rows

    def title_boxes(self, i):
        out = []
        for x in self.doc[i].get_drawings():
            r = x['rect']
            if near(x.get('fill'), PINK) and r.width > 120 and r.height > 20:
                out.append(r)
        return out

    def ornaments(self, i):
        # ٭٭٭٭٭, sometimes with the kalam's verse count in the middle (٭٭٭١٣٭٭٭).
        return [s['bbox'] for s in self.spans(i) if re.fullmatch(r'[٭*\s\d\u0660-\u0669\u06f0-\u06f9]+', s['text']) and s['text'].count('٭') + s['text'].count('*') >= 3]


def group_of(page_1based):
    g = GROUPS[0]
    for first, kind, label in GROUPS:
        if page_1based >= first:
            g = (first, kind, label)
    return g


def find_kalams(book):
    rows = book.index_rows()
    starts = defaultdict(list)  # page -> [(y, source)]
    row_of = {}
    for r in rows:
        t = r['t']
        if t in book.index or not (0 <= t < book.n):
            continue
        if r['ip'] + 1 in VERSE_INDEX:
            continue
        starts[t].append(r['y'])
        row_of.setdefault((t, round(r['y'] / 40)), r)
    # The two long marasi of the menu start at the first verse of their verse index.
    for vi in VERSE_INDEX:
        ts = [l['page'] for l in book.doc[vi - 1].get_links() if l['kind'] == 1 and l['page'] not in book.index]
        if ts:
            starts[min(ts)].append(0)
    for i in range(book.n):
        if i in book.index:
            continue
        for r in book.title_boxes(i):
            starts[i].append(r.y0)
    # Cluster starts on a page: one kalam per title box / link target.
    kalams = []
    for p in sorted(starts):
        ys = sorted(starts[p])
        boxes = sorted(book.title_boxes(p), key=lambda r: r.y0)
        clusters = []
        for y in ys:
            if clusters and y - clusters[-1][-1] < 60:
                clusters[-1].append(y)
            else:
                clusters.append([y])
        for c in clusters:
            y = min(c)
            # Snap to the title box that starts there, if any.
            box = next((b for b in boxes if abs(b.y0 - y) < 70 or (y < 60 and b.y0 < 160)), None)
            kalams.append({'p': p, 'y': box.y0 if box else (0 if y < 60 else y), 'box': list(box) if box else None})
    # Dedupe (a box and a link at the same place).
    kalams.sort(key=lambda k: (k['p'], k['y']))
    out = []
    for k in kalams:
        if out and out[-1]['p'] == k['p'] and abs(out[-1]['y'] - k['y']) < 60:
            if k['box'] and not out[-1]['box']:
                out[-1] = k
            continue
        out.append(k)
    # Index rows give each kalam its title cell and group.
    by_page = defaultdict(list)
    for r in rows:
        if r['ip'] + 1 not in VERSE_INDEX and r['ip'] != 0:
            by_page[r['t']].append(r)
    for k in out:
        cands = by_page.get(k['p'], [])
        best = None
        for r in cands:
            dy = abs(r['y'] - k['y']) if k['y'] > 60 else (0 if r['y'] < 100 else r['y'])
            if best is None or dy < best[0]:
                best = (dy, r)
        if best and best[0] < 80:
            k['row'] = best[1]
    # Group: the index the row came from; otherwise the kalam before it.
    prev = (1, 'marathi', 'Marasi')
    for k in out:
        if k.get('row'):
            prev = group_of(k['row']['ip'] + 1)
        k['group'] = prev
    return out


# ---- raster rows ----------------------------------------------------------

def render(book, i, whiteouts, zones, tints=()):
    page = book.doc[i]
    pix = page.get_pixmap(matrix=fitz.Matrix(SCALE, SCALE), alpha=False)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.h, pix.w, 3).copy()
    untint(img, tints)
    for x0, y0, x1, y1 in whiteouts:
        img[max(0, int(y0 * SCALE)):int(np.ceil(y1 * SCALE)), max(0, int(x0 * SCALE)):int(np.ceil(x1 * SCALE))] = 255
    for y0, y1 in zones:
        img[max(0, int(y0 * SCALE)):int(np.ceil(y1 * SCALE)), :] = 255
    return img


def grey(c):
    return c is not None and len(c) == 3 and max(c) - min(c) < 0.02 and 0.45 < c[0] < 0.8


def shadow_layers(page):
    """Lettering printed with a drop shadow: a grey copy, often a black copy,
    then the coloured lettering on top, each a point or two apart. Whiting
    out the shadow's box took the lettering above it with it (whole refrain
    lines of Ae Allah na Dai), so the layers under the top one are listed
    instead, and the renderer leaves those text objects out.

    Returns (drops, grey boxes kept as lettering): drops are
    [x0, y0, x1, y1, r, g, b, glyphs, first glyph's x, y] per text object
    to leave out."""
    # One entry per text object (what the renderer draws in one call).
    objs = {}
    for t in page.get_texttrace():
        o = objs.setdefault(t['seqno'], {'seq': t['seqno'], 'color': t['color'], 'bbox': list(t['bbox']), 'text': '', 'origin': t['chars'][0][2] if t['chars'] else (0, 0)})
        if tuple(o['color']) != tuple(t['color']):
            o['mixed'] = True
        o['bbox'] = [min(o['bbox'][0], t['bbox'][0]), min(o['bbox'][1], t['bbox'][1]), max(o['bbox'][2], t['bbox'][2]), max(o['bbox'][3], t['bbox'][3])]
        o['text'] += ''.join(chr(c[0]) for c in t['chars'])
    tr = [objs[k] for k in sorted(objs) if not objs[k].get('mixed')]
    groups = []
    for j, t in enumerate(tr):
        if not grey(t['color']):
            continue
        grp = [t]
        for u in tr[j + 1:j + 8]:
            if len(u['text']) == len(t['text']) and not grey(u['color']) and all(abs(a - b) <= 3.5 for a, b in zip(u['bbox'], t['bbox'])):
                grp.append(u)
        if len(grp) >= 2:
            groups.append(grp)
    letter = lambda g: any(ch.isalpha() for ch in g[0]['text'])
    digit = lambda g: any(ch.isdigit() for ch in g[0]['text'])
    def beside(a, b):
        (ax0, ay0, ax1, ay1), (bx0, by0, bx1, by1) = a[0]['bbox'], b[0]['bbox']
        return min(ay1, by1) - max(ay0, by0) > 0.5 * min(ay1 - ay0, by1 - by0) and max(bx0 - ax1, ax0 - bx1) < 24
    # Verse numbers keep their whiteouts; lettering, and punctuation inside a
    # line of it (the ! of اے مولى محمد !), loses only its lower layers.
    words = [g for g in groups if letter(g) and not digit(g)]
    words += [g for g in groups if not letter(g) and not digit(g) and any(beside(g, w) for w in words)
              and not any(beside(g, n) for n in groups if digit(n))]
    drops, kept = [], []
    # Every layer of a shadowed verse number goes: its whiteout leaves the
    # offset copies' edges behind.
    numbers = [g for g in groups if digit(g)]
    numbers += [g for g in groups if not letter(g) and not digit(g) and any(beside(g, n) for n in numbers)]
    for g in numbers:
        for u in g:
            drops.append([round(v, 1) for v in u['bbox']] + [round(v, 3) for v in u['color']] + [len(u['text'])] + [round(v, 2) for v in u['origin']])
    for g in words:
        for u in g[:-1]:
            drops.append([round(v, 1) for v in u['bbox']] + [round(v, 3) for v in u['color']] + [len(u['text'])] + [round(v, 2) for v in u['origin']])
        kept.append(g[0]['bbox'])
    return drops, kept


def box_edges(boxes):
    """The rounded frame of each title box as white strips, for the analysis
    raster only (the renderer leaves the frame out instead: marks `b`)."""
    out = []
    for x0, y0, x1, y1 in boxes:
        w, rad = 1.3, 9
        out += [(x0 - w, y0 - w, x1 + w, y0 + w), (x0 - w, y1 - w, x1 + w, y1 + w),
                (x0 - w, y0 - w, x0 + w, y1 + w), (x1 - w, y0 - w, x1 + w, y1 + w)]
        out += [(cx - w, cy - w, cx + rad, cy + rad) if cx == x0 and cy == y0 else
                (cx - rad, cy - w, cx + w, cy + rad) if cy == y0 else
                (cx - w, cy - rad, cx + rad, cy + w) if cx == x0 else
                (cx - rad, cy - rad, cx + w, cy + w) for cx in (x0, x1) for cy in (y0, y1)]
    return out


def page_marks(book, i):
    """What never prints on page i: zones (full-width y ranges), whiteouts
    (rects), text layers to leave out (shadows under lettering) and, among
    the whiteouts, the verse numbers (which also mark stanzas). `boxes`: the
    pink title boxes; the line in a box is the kalam's heading and prints,
    the box itself (fill and frame) does not."""
    page = book.doc[i]
    zones = [(0, PAGE_TOP)]
    whiteouts, numbers, tints, boxes = [], [], [], []
    drops, lettering_shadows = shadow_layers(page)
    for x in page.get_drawings():
        r, f = x['rect'], x.get('fill')
        if f is None:
            # Stroked lines and frames (badge rings, borders) are never lettering.
            if x.get('color') and x['type'] == 's':
                for it in x['items']:
                    if it[0] == 'l':
                        a, b = it[1], it[2]
                        if abs(a.x - b.x) < 3 or abs(a.y - b.y) < 3:
                            w = (x.get('width') or 1) / 2 + 1.5
                            whiteouts.append((min(a.x, b.x) - w, min(a.y, b.y) - w, max(a.x, b.x) + w, max(a.y, b.y) + w))
            continue
        dark = max(f) < 0.5
        if dark and min(r.width, r.height) <= 2.5 and (max(r.width, r.height) >= 8 or all(it[0] == 're' for it in x['items'])):
            # Table borders and rules, also when drawn as short pieces and dots.
            whiteouts.append((r.x0 - 1, r.y0 - 1, r.x1 + 1, r.y1 + 1))
        elif min(f) > 0.6 and max(f) < 0.99 and not near(f, PINK) and r.width > 30 and r.height > 8:
            # A light highlight behind text: printed as plain paper.
            tints.append([round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1), [round(v * 255) for v in f]])
        elif r.width > 150 and 20 < r.height < 60 and (near(f, (1, 0, 0)) or near(f, (0, 0.5, 0))):
            zones.append((r.y0 - 3, r.y1 + 3))  # navigation bar
        elif near(f, PINK) and r.width > 120 and r.height > 20:
            # A title box: its pink printed as paper (tint), its frame left out.
            boxes.append((round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1)))
            tints.append([round(r.x0, 1), round(r.y0, 1), round(r.x1, 1), round(r.y1, 1), [round(v * 255) for v in f]])
        elif near(f, PINK) and r.width < 60 and r.height < 60:
            # A verse number in a pink badge.
            whiteouts.append((r.x0 - 1.5, r.y0 - 1.5, r.x1 + 1.5, r.y1 + 1.5))
            numbers.append(tuple(r))
    spans = book.spans(i)
    for s in spans:
        x0, y0, x1, y1 = s['bbox']
        t = s['text'].strip()
        col = s['color']
        if col == 0xffffff:
            continue
        if re.fullmatch(r'[٭*\s\d\u0660-\u0669\u06f0-\u06f9]+', s['text']) and s['text'].count('٭') + s['text'].count('*') >= 3:
            zones.append((y0 - 2, y1 + 2))
            continue
        shadow = col in (0xc0c0c0, 0x999999, 0xa6a6a6, 0x808080, 0xbfbfbf)
        digit = re.fullmatch(r'[\d\u0660-\u0669\u06f0-\u06f9.<=;:\u060c]+', t) is not None
        # A number in the margin, or standing alone between columns, is a verse
        # number; one inside a line of verse (a year, a count) is lettering.
        alone = 'Arabic Web' in s['font'] and digit and len(t) <= 4 and (x0 > 500 or x1 < 110 or not any(
            o is not s and o['text'].strip() and o['bbox'][1] < y1 - 2 and o['bbox'][3] > y0 + 2
            and max(o['bbox'][0] - x1, x0 - o['bbox'][2]) < 14 and not (o['bbox'][0] >= x0 - 1 and o['bbox'][2] <= x1 + 1)
            for o in spans))
        if alone:
            whiteouts.append((x0 - 1.5, y0 - 1, x1 + 1.5, y1 + 1))
            header = t in ('786', '444', '٧٨٦', '۷۸۶', '٤٤٤', '۴۴۴')  # above a kalam, not a verse number
            if not header and not any(abs(n[0] - x0) < 6 and abs(n[1] - y0) < 6 for n in numbers):
                numbers.append((x0, y0, x1, y1))
        elif shadow and not any(min(b[2], x1) - max(b[0], x0) > 0.8 * max(1, x1 - x0) and b[1] < y1 and b[3] > y0 for b in lettering_shadows):
            whiteouts.append((x0 - 1.5, y0 - 1, x1 + 1.5, y1 + 1))
    # The coloured copy over each shadow, same place.
    sh = list(whiteouts)
    for s in spans:
        x0, y0, x1, y1 = s['bbox']
        if x1 - x0 < 40 and any(abs(x0 - (w[0] + 1.5)) < 4 and abs(y0 - (w[1] + 1)) < 4 for w in sh):
            whiteouts.append((x0 - 1.5, y0 - 1, x1 + 1.5, y1 + 1))
    whiteouts = sorted(set(tuple(round(v, 1) for v in w) for w in whiteouts))
    zones = sorted(set(tuple(round(v, 1) for v in z) for z in zones))
    return zones, whiteouts, numbers, tints, drops, boxes


def untint(img, tints):
    """Ink over a highlight, re-composited over white (exact un-blending)."""
    for x0, y0, x1, y1, t in tints:
        ys, ye = max(0, int(y0 * SCALE)), int(np.ceil(y1 * SCALE))
        xs, xe = max(0, int(x0 * SCALE)), int(np.ceil(x1 * SCALE))
        sub = img[ys:ye, xs:xe].astype(float)
        tv = np.array(t, dtype=float).reshape(1, 1, 3)
        a = np.clip(((tv - sub) / np.maximum(tv, 1)).max(axis=2, keepdims=True), 0, 1)
        img[ys:ye, xs:xe] = np.clip(sub + (1 - a) * (255 - tv), 0, 255).astype(np.uint8)


def bands_of(img):
    """Ink rows like server/ink.ts findBands (marks attached to the nearest row)."""
    a = 255 - img.min(axis=2)
    on = (a > 55).sum(axis=1) >= 3
    raw = []
    start = -1
    for y, v in enumerate(list(on) + [False]):
        if v and start < 0:
            start = y
        if not v and start >= 0:
            raw.append([start, y])
            start = -1
    if not raw:
        return [], a
    tall = sorted(b - t for t, b in raw if b - t >= 4)
    typical = tall[int(len(tall) * 0.7)] if tall else 10
    main = [r for r in raw if r[1] - r[0] >= typical * 0.4]
    if not main:
        return raw, a
    for t, b in raw:
        if b - t >= typical * 0.4:
            continue
        nearest = min(main, key=lambda l: max(0, t - l[1], l[0] - b))
        nearest[0] = min(nearest[0], t)
        nearest[1] = max(nearest[1], b)
    merged = []
    for band in sorted(main):
        if merged and band[0] <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], band[1])
        else:
            merged.append(band)
    return merged, a


def band_info(img, a, t, b):
    sub = img[t:b]
    al = a[t:b]
    ink = al > 100
    n = int(ink.sum()) or 1
    spread = sub.max(axis=2).astype(int) - sub.min(axis=2).astype(int)
    colored = int(((spread > 60) & ink).sum())
    cols = np.where((al > 55).any(axis=0))[0]
    rows_mass = al.sum(axis=1).astype(float)
    centre = t + float((rows_mass * np.arange(b - t)).sum() / max(1.0, rows_mass.sum()))
    return {'t': t / SCALE, 'b': b / SCALE, 'c': centre / SCALE, 'col': colored / n,
            'x0': (cols[0] / SCALE) if len(cols) else 0, 'x1': (cols[-1] / SCALE) if len(cols) else 0}


def analyse_kalam(book, k, end_page, end_y, through=False):
    """Rows of the kalam from (k.p, k.y) to (end_page, end_y), page by page.
    Its ٭٭٭٭٭ ornament ends it, unless `through`: a kalam in parts with an
    ornament after each part (orphans below)."""
    pages = []
    ended = False
    for i in range(k['p'], end_page + 1):
        if i in book.index:
            break
        zones, whiteouts, numbers, tints, drops, boxes = page_marks(book, i)
        top = k['y'] if i == k['p'] else 0
        # The kalam's own title box prints (its heading); any other stays out.
        # (Boxes side by side on its line are the same heading.)
        own = [b for b in boxes if i == k['p'] and k['box'] and min(b[3], k['box'][3]) - max(b[1], k['box'][1]) > 0.5 * (b[3] - b[1])]
        others = [(b[1] - 3, b[3] + 3) for b in boxes if b not in own]
        # Verse rows are found with every box left out, as they always were;
        # the heading line in the kalam's own box is read on its own below.
        others_all = others + [(b[1] - 3, b[3] + 3) for b in own]
        bottom = end_y if i == end_page else book.doc[i].rect.height
        orn = [o for o in book.ornaments(i) if o[1] >= top - 2 and o[3] <= bottom + 2]
        if orn and not through:
            bottom = min(bottom, min(o[1] for o in orn) - 1)
            ended = True
        img = render(book, i, whiteouts, zones + others_all + [(0, top), (bottom, 1e9)], tints)
        zones = [z for z in zones if z[1] > PAGE_TOP]
        bands, a = bands_of(img)
        rows = [band_info(img, a, t, b) for t, b in bands]
        rows = [r for r in rows if r['b'] - r['t'] >= 3]
        for r in rows:
            r['txt'] = row_text(book, i, r)
        if own:
            himg = render(book, i, whiteouts + box_edges(boxes), zones + others + [(0, top), (bottom, 1e9)], tints)
            ha = 255 - himg.min(axis=2)
            y0, y1 = int((min(b[1] for b in own) + 1.5) * SCALE), int((max(b[3] for b in own) - 1.5) * SCALE)
            ink = np.where((ha[y0:y1] > 55).sum(axis=1) >= 3)[0]
            if len(ink):
                head = band_info(himg, ha, y0 + int(ink[0]), y0 + int(ink[-1]) + 1)
                rows = [{**head, 'head': True}] + rows
        numbers = [n for n in numbers if top <= (n[1] + n[3]) / 2 <= bottom]
        pages.append({'p': i, 'rows': rows, 'numbers': numbers, 'tints': tints, 'drops': drops, 'boxes': [list(b) for b in boxes], 'zones': [list(z) for z in zones], 'whiteouts': [list(map(lambda v: round(v, 1), w)) for w in whiteouts], 'top': top, 'bottom': bottom})
        if ended:
            break
    # Leading header rows (786, the kalam's title and its author, in red) are not
    # verses. Only a kalam without a title box that opens a page has them; red
    # rows under a title box, or opening a kalam mid-page, are its refrain.
    # A heading drawn as a picture (the calligraphed first line, Zikr al-Husain
    # khair zaad al-zaakireen) is the kalam's heading line: it prints.
    dropped = 0
    for pg in (pages if not k['box'] and k['y'] < 60 and not k.get('part') else []):
        pics = [im['bbox'] for im in book.doc[pg['p']].get_image_info() if im['bbox'][2] - im['bbox'][0] > 150]
        j = 0
        while j < len(pg['rows']) and pg['rows'][j]['col'] > 0.8 and sum(len(p['rows']) for p in pages) > 1 and dropped < 8:
            r = pg['rows'][j]
            if any(min(r['b'], im[3]) - max(r['t'], im[1]) > 0.5 * (r['b'] - r['t']) and im[0] < r['x1'] and im[2] > r['x0'] for im in pics):
                r['head'] = True
                j += 1
                continue
            pg['rows'].pop(j)
            dropped += 1
        if any(not r.get('head') for r in pg['rows']):
            break
    return pages, ended, dropped


def with_heads(first, pages, heads):
    """The first verse's parts with the kalam's heading line(s) above them:
    the heading prints as part of the opening verse, so verse numbers (and
    the verses booklets already chose) stay as they were."""
    if not heads:
        return first
    pg = pages[heads[0][0]]
    t, b = min(r['t'] for _, r in heads), max(r['b'] for _, r in heads)
    y0 = round(t - max(1, min(8, (t - pg['top']) / 2)), 1)
    c0, c1 = round(heads[0][1]['c'], 1), round(heads[-1][1]['c'], 1)
    part = first[0]
    if part[0] == pg['p'] and part[1] >= t - 10:
        return [[part[0], min(y0, part[1]), part[2], c0, part[4]]] + [list(p) for p in first[1:]]
    return [[pg['p'], y0, round(b + 1, 1), c0, c1]] + [list(p) for p in first]


def labelled_breaks(pages, seq, base):
    """Stanza breaks where each stanza's number sits beside it (a label).

    A label stands beside its stanza's body: the block of rows set alike
    (sharing both edges) around the label. Rows between two bodies (a refrain
    line in another setting, Ya Husaina par hame qurbaan che) close the stanza
    above them, unless a clearly wider gap says where the break is. Picking
    the widest of evenly spaced gaps put the refrain at the top of one verse
    and the bottom of the next."""
    brk = [False] * len(seq)
    brk[0] = True
    gap = lambda j: seq[j][1]['c'] - seq[j - 1][1]['c']
    # Right-aligned rows of one body; their left ends vary with line length.
    alike = lambda a, b: abs(a['x1'] - b['x1']) < EDGE and abs(a['x0'] - b['x0']) < 3 * EDGE

    def clear_gap(cands):
        """The break among `cands` that a stanza-sized gap marks, or None."""
        if not cands:
            return None
        gs = sorted((gap(j), j) for j in cands)
        top, j = gs[-1]
        second = gs[-2][0] if len(gs) > 1 else base
        return j if top > base * 1.5 and top > second + base * 0.2 else None

    for pi, pg in enumerate(pages):
        idx = [j for j, (p2, _) in enumerate(seq) if p2 == pi]
        cs = sorted((n[1] + n[3]) / 2 for n in pg['numbers'])
        labels = []
        for c in cs:
            if not labels or c - labels[-1] > 12:
                labels.append(c)
        if not idx or not labels:
            continue
        # Each label's body: the rows set alike around the row nearest to it,
        # never reaching past halfway to the next label.
        bodies = []
        for li, c in enumerate(labels):
            lo = (labels[li - 1] + c) / 2 if li else -1e9
            hi = (labels[li + 1] + c) / 2 if li + 1 < len(labels) else 1e9
            near_rows = [j for j in idx if lo <= seq[j][1]['c'] <= hi]
            if not near_rows:
                bodies.append(None)
                continue
            j0 = min(near_rows, key=lambda j: abs(seq[j][1]['c'] - c))
            a = b = j0
            while a - 1 in near_rows and alike(seq[a - 1][1], seq[j0][1]):
                a -= 1
            while b + 1 in near_rows and alike(seq[b + 1][1], seq[j0][1]):
                b += 1
            bodies.append((a, b))
        bodies = [x for x in bodies if x]
        for (a1, b1), (a2, b2) in zip(bodies, bodies[1:]):
            cut = clear_gap(list(range(b1 + 1, a2 + 1)))
            brk[cut if cut is not None else a2] = True
        if not bodies or idx[0] == 0:
            continue
        # Rows above the page's first body close the stanza of the page before.
        a = bodies[0][0]
        cut = clear_gap(list(range(idx[0] + 1, a + 1)))
        brk[cut if cut is not None else a] = True
    return brk


def row_text(book, p, r):
    """The text of a row (characters whose centre lies in it), without
    spaces: the PDF's own glyph codes, enough to tell two lines apart."""
    # Marks, kashidas and stretching fillers vary from copy to copy of a line.
    return ''.join(c for x, _, c in sorted((x, y, c) for x, y, c in book.chars(p)
                                           if r['t'] - 1 <= y <= r['b'] + 1 and r['x0'] - 3 <= x <= r['x1'] + 3)
                   if unicodedata.category(c)[0] not in 'MCZP' and c != '\u0640')


def stanzas_of(pages):
    """Rows grouped into stanzas (the units a long kalam's verses are chosen by).

    Verse numbers decide where they exist: a number at the start of a row
    (right margin) opens a stanza there; a number beside a stanza (a label)
    owns the rows nearest to it. Otherwise the source's spacing decides: a
    break is a pitch or gap clearly wider than the kalam's line spacing."""
    seq = [(pi, r) for pi, pg in enumerate(pages) for r in pg['rows']]
    if not seq:
        return None
    heights = sorted(r['b'] - r['t'] for _, r in seq)
    hmed = heights[len(heights) // 2]
    pitches = sorted(seq[j + 1][1]['c'] - seq[j][1]['c'] for j in range(len(seq) - 1) if seq[j][0] == seq[j + 1][0])
    base = pitches[(len(pitches) - 1) // 4] if pitches else hmed * 1.4
    nums = [(pi, n) for pi, pg in enumerate(pages) for n in pg['numbers']]
    brk = [False] * len(seq)
    brk[0] = True
    for j in range(1, len(seq)):
        pi, r = seq[j]
        ppi, pr = seq[j - 1]
        brk[j] = pi != ppi or (r['c'] - pr['c'] > base * 1.3) or (r['t'] - pr['b'] > max(base * 0.62, hmed * 0.55))
    # Refrains: whole rows in red (or blue) that close each stanza.
    refrain = [r['col'] > 0.75 for _, r in seq]
    ends = [j for j in range(len(seq)) if refrain[j] and (j + 1 == len(seq) or not refrain[j + 1])]
    use_refrain = len(ends) >= 3 and len(seq) / max(1, len(ends)) >= 2.5 and not refrain[0]
    leading = []
    if nums:
        def overlaps(n, r):
            cy = (n[1] + n[3]) / 2
            return r['t'] - 2 <= cy <= r['b'] + 2
        leading = [(pi, n) for pi, n in nums if any(p2 == pi and overlaps(n, r) and n[0] >= r['x1'] - 25 for p2, r in seq)]
    if use_refrain and len(leading) < max(1, len(nums) * 0.6):
        gaps = brk
        brk = [False] * len(seq)
        brk[0] = True
        for j in ends:
            if j + 1 < len(seq):
                brk[j + 1] = True
        # The opening (matla) set apart by a gap above the first stanza: a
        # verse of its own, when what follows the gap is a usual stanza.
        starts = [j for j in range(len(seq)) if brk[j]] + [len(seq)]
        usual = Counter(b - a for a, b in zip(starts[1:], starts[2:])).most_common(1)
        if usual and starts[1] > usual[0][0]:
            j = starts[1] - usual[0][0]
            if 0 < j and gaps[j]:
                brk[j] = True
        nums = nums or [None]
    elif nums:
        def overlaps(n, r):
            cy = (n[1] + n[3]) / 2
            return r['t'] - 2 <= cy <= r['b'] + 2
        leading = [(pi, n) for pi, n in nums if any(p2 == pi and overlaps(n, r) and n[0] >= r['x1'] - 25 for p2, r in seq)]
        if len(leading) >= max(1, len(nums) * 0.6):
            # Each numbered row opens a verse; a verse runs on across a page break.
            brk = [False] * len(seq)
            brk[0] = True
            for j, (pi, r) in enumerate(seq):
                if any(p2 == pi and overlaps(n, r) for p2, n in leading):
                    brk[j] = True
        else:
            brk = labelled_breaks(pages, seq, base)
    groups = []
    for j, item in enumerate(seq):
        if brk[j]:
            groups.append([item])
        else:
            groups[-1].append(item)
    if nums:
        return groups, base, hmed, None
    # A stanza cut by a page break: join the pieces when together they make
    # the kalam's usual stanza length and neither piece does alone.
    inner = [len(g) for gi, g in enumerate(groups) if 0 < gi < len(groups) - 1 and g[0][0] == groups[gi - 1][-1][0] and g[-1][0] == groups[gi + 1][0][0]]
    mode = Counter(inner or [len(g) for g in groups]).most_common(1)[0][0]
    out = [groups[0]]
    for g in groups[1:]:
        last = out[-1]
        if g[0][0] != last[-1][0] and len(last) < mode and len(g) < mode and len(last) + len(g) <= mode:
            out[-1] = last + g
        else:
            out.append(g)
    # Evenly spaced verses with no stanza break inside any page: page breaks
    # are not stanza breaks either, so the kalam is one continuous run.
    if len(out) > 1 and all(out[j][0][0] != out[j - 1][-1][0] for j in range(1, len(out))):
        out = [[item for g in out for item in g]]
    return out, base, hmed, mode


def crops_for(pages, stanzas):
    """Each stanza as [[page, y0, y1], ...] (pt); cuts sit in the blank space between stanzas."""
    flat = []
    for g in stanzas:
        parts = []
        for pi in sorted(set(pi for pi, _ in g)):
            rs = [r for p, r in g if p == pi]
            parts.append([pi, min(r['t'] for r in rs), max(r['b'] for r in rs), round(rs[0]['c'], 1), round(rs[-1]['c'], 1)])
        flat.append(parts)
    # Expand each part into the gap around it, halfway to its neighbours on the page.
    for si, parts in enumerate(flat):
        for part in parts:
            pi, t, b = part[:3]
            pg = pages[pi]
            ys = [(p2[1], p2[2]) for sj, ps in enumerate(flat) if sj != si for p2 in ps if p2[0] == pi]
            above = [bb for tt, bb in ys if bb <= t]
            below = [tt for tt, bb in ys if tt >= b]
            lo = max(above) if above else pg['top']
            hi = min(below) if below else pg['bottom']
            pad_top = min(8, (t - lo) / 2)
            pad_bot = min(8, (hi - b) / 2)
            part[1] = round(t - max(1, pad_top), 1)
            part[2] = round(b + max(1, pad_bot), 1)
    # [page, y0, y1, centre of the first row, centre of the last row]
    return [[[pages[pi]['p'], y0, y1, c0, c1] for pi, y0, y1, c0, c1 in parts] for parts in flat]


# Rows of one stanza share both edges (they are set as one justified block);
# where a kalam prints its stanzas without a gap, the block moves instead
# (Mere Baba ko na maqtal mein: three rows to the right, three to the left).
EDGE = 14


def layout_runs(rows):
    """Consecutive rows that share both edges, as run lengths."""
    runs = []
    for j, r in enumerate(rows):
        p = rows[j - 1] if j else None
        if p and abs(r['x0'] - p['x0']) < EDGE and abs(r['x1'] - p['x1']) < EDGE:
            runs[-1] += 1
        else:
            runs.append(1)
    return runs


def split_multiples(sizes):
    """A run that is a whole multiple of the kalam's usual stanza is that many
    stanzas set alike (two blocks on the same side, usually across a page
    break): it is cut into stanzas of the usual size."""
    common = Counter(s for s in sizes if s >= 2).most_common(1)
    if not common or common[0][1] < 3:
        return sizes
    typical = common[0][0]
    out = []
    for s in sizes:
        out += [typical] * (s // typical) if s >= 2 * typical and s % typical == 0 else [s]
    return out


def merge_refrains(units):
    """Units [(first row, end row, stanza)] → verses. A kalam whose units
    alternate long and short (four rows, then two sung to another tune; three
    rows, then a refrain line) is chosen body and refrain together: each long
    unit followed by a short one becomes one verse. Only inside one printed
    block: stanzas the source sets apart (numbered, or a gap between them)
    stay apart."""
    sizes = [b - a for a, b, _ in units]
    same = [units[j][2] == units[j + 1][2] for j in range(len(units) - 1)]
    pairs = Counter((x, y) for x, y, s in zip(sizes, sizes[1:], same) if x > y and s)
    if not pairs:
        return units
    (big, small), _ = pairs.most_common(1)[0]
    merged, j, covered, count = [], 0, 0, 0
    while j < len(units):
        if j + 1 < len(units) and same[j] and sizes[j] == big and sizes[j + 1] == small:
            merged.append((units[j][0], units[j + 1][1], units[j][2]))
            covered += big + small
            count += 1
            j += 2
        else:
            merged.append(units[j])
            j += 1
    return merged if count >= 2 and covered >= 0.6 * sum(sizes) else units


def stanza_blocks(g, start, si, repeated={}):
    """A stanza's rows as blocks set alike, when it is several stanzas: at
    least two blocks of two or more rows each (a short refrain line counted
    with the block it closes, once its pattern repeats), else None."""
    n = len(g)
    runs, at = [], start
    for s in split_multiples(layout_runs([r for _, r in g])):
        runs.append((at, at + s, si))
        at += s
    sizes = [b - a for a, b, _ in runs]
    # Body and refrain: a long run then a short one, the same pair every time.
    pairs = [(x, y) for x, y in zip(sizes[::2], sizes[1::2])]
    if len(pairs) >= 2 and len(set(pairs)) == 1 and pairs[0][0] > pairs[0][1] and len(sizes) % 2 == 0:
        runs = [(runs[i][0], runs[i + 1][1], si) for i in range(0, len(runs), 2)]
        sizes = [b - a for a, b, _ in runs]
    if len(runs) < 2 or min(sizes) < 2 or max(sizes) > 0.6 * n:
        # Otherwise a line repeated through the kalam (its refrain, Shah na
        # ehsaan che) closes each stanza, and the next line starts a new one.
        rep = lambda r: r.get('txt') and repeated.get(r['txt'], 0) >= 3
        cuts = [j + 1 for j in range(n - 1) if rep(g[j][1]) and not rep(g[j + 1][1])]
        bounds = [0] + cuts + [n]
        runs = [(start + a, start + b, si) for a, b in zip(bounds, bounds[1:])]
        sizes = [b - a for a, b, _ in runs]
        if len(runs) < 2 or min(sizes) < 2 or max(sizes) > 0.6 * n:
            return None
    return runs


def split_units(units):
    """Verses that are whole multiples of the kalam's usual verse (three
    rows, then a run of nine whose ragged lines hid where its blocks move):
    cut into verses of the usual size. Only where the usual size is clear."""
    sizes = [b - a for a, b, _ in units]
    common = Counter(x for x in sizes if x >= 2).most_common(1)
    if not common or common[0][1] < 3 or common[0][1] < 0.5 * len(units):
        return units
    t = common[0][0]
    out = []
    for a, b, si in units:
        if b - a >= 2 * t and (b - a) % t == 0:
            out += [(c, c + t, si) for c in range(a, b, t)]
        else:
            out.append((a, b, si))
    return out


def verse_plan(stanzas):
    """The verses a kalam is chosen by: its stanzas, unless they are not
    enough. A kalam in one continuous run and any oversized stanza are cut
    where their rows' block moves (layout_runs); with no such moves they
    become one verse per row (a ghazal, couplet after couplet; two columns,
    one couplet per row). A stanza that is a whole multiple of the usual
    stanza becomes stanzas of that size, and a long stanza followed by a short
    one (a refrain in another tune) is one verse. `stanzas` are the stanzas'
    rows; the result is [(first row, end row, stanza), ...] over the kalam's
    rows, or None when every stanza stays one verse. Pieces keep their
    stanza: chosen together they print exactly as the stanza did."""
    rows = [len(g) for g in stanzas]
    real = sorted(n for n in rows if n >= 2)
    typical = real[len(real) // 2] if real else 1
    common = Counter(rows)
    repeated = Counter(r['txt'] for g in stanzas for _, r in g if r.get('txt'))
    units, start = [], 0
    for si, g in enumerate(stanzas):
        n = len(g)
        if len(real) >= 3 and typical >= 2 and n >= 2 * typical and n % typical == 0:
            units += [(start + c, start + c + typical, si) for c in range(0, n, typical)]
        elif n >= 2 and (len(rows) == 1 or (n >= 10 and (len(real) < 3 or n >= 1.5 * typical))):
            runs, at = [], start
            for s in split_multiples(layout_runs([r for _, r in g])):
                runs.append((at, at + s, si))
                at += s
            # Real blocks: most rows in blocks of two or more, once a refrain
            # line is counted with the block it closes.
            if len(runs) >= 2 and sum(b - a for a, b, _ in merge_refrains(runs) if b - a >= 2) >= 0.75 * n:
                units += runs
            else:
                units += [(start + r, start + r + 1, si) for r in range(n)]
        elif n >= 6 and (common[n] < 3 or n >= 12) and (blocks := stanza_blocks(g, start, si, repeated)):
            # A page of stanzas set without gaps, each block moving side to
            # side (Ek daur Ali ka tha Kufe mein: a matla, then a gap, then
            # whole pages of three-row stanzas): one verse per block.
            units += blocks
        else:
            units.append((start, start + n, si))
        start += n
    units = split_units(merge_refrains(units))
    plain = [(sum(rows[:i]), sum(rows[:i + 1]), i) for i in range(len(rows))]
    return None if units == plain else units


def staggered(rows):
    """A run of single misras printed in pairs: each couplet's first row set
    to the right, its second further left (Main Saif-ul-Huda par chhoon).
    Such a kalam is chosen couplet by couplet, two rows at a time."""
    pairs = [(rows[i], rows[i + 1]) for i in range(0, len(rows) - 1, 2)]
    if len(pairs) < 2:
        return False
    shifted = sum(1 for a, b in pairs if a['x1'] - b['x1'] > 12 and a['x0'] - b['x0'] > 12)
    return shifted >= 0.8 * len(pairs)


def join_parts(parts):
    """Row crops of one verse in order → its parts: rows on the same page join
    into one crop (first row's top to last row's bottom)."""
    out = []
    for p in parts:
        if out and out[-1][0] == p[0]:
            out[-1] = [p[0], out[-1][1], p[2], out[-1][3], p[4]]
        else:
            out.append(list(p))
    return out


_book = None


def end_of(book, nxt):
    """Where a kalam's range stops: where the next one starts."""
    if nxt is None:
        return book.n - 1, 1e9
    if nxt['y'] > 60:
        return nxt['p'], nxt['y']
    return nxt['p'] - 1, 1e9


def orphans(args):
    """Verse rows after a kalam's ornament and before the next kalam starts,
    which no kalam had: the rest of a kalam printed in parts, or the opening
    of the next one when its index link points a page too late (Ya Sayyid
    al-Shuhada in Mithi Shitabi). Poets' names, dates and link bars under the
    ornament are short lines, not verses; rows on the next kalam's own page
    above its start are its heading; a run under a title box of its own is
    another kalam. Returns ([(page, top)] of the verse rows, whether an
    ornament closes them), or None."""
    global _book
    n, res, nxt = args
    if _book is None:
        _book = Book(SRC)
    book = _book
    last = max(res['pages'])
    end = max(part[2] for parts in res['stanzas'] for part in parts if part[0] == last)
    end_page, end_y = end_of(book, nxt)
    if nxt and nxt['y'] > 60:
        end_page, end_y = nxt['p'] - 1, 1e9
    found, closed = [], False
    for p in range(last, end_page + 1):
        if p in book.index:
            break
        zones, whiteouts, numbers, tints, drops, boxes = page_marks(book, p)
        top = end if p == last else 0
        bottom = end_y if p == end_page else 1e9
        img = render(book, p, whiteouts, zones + [(b[1] - 3, b[3] + 3) for b in boxes] + [(0, top), (bottom, 1e9)], tints)
        bands, a = bands_of(img)
        rows = [band_info(img, a, t, b) for t, b in bands]
        verses = [r for r in rows if res['lh'] * 0.7 <= r['b'] - r['t'] <= res['lh'] * 1.6 and r['x1'] - r['x0'] >= 200]
        if not found and verses and any(near(x.get('fill'), PINK) and x['rect'].width > 60 and x['rect'].height > 15
                                        and top - 2 <= x['rect'].y0 <= verses[0]['t'] for x in book.doc[p].get_drawings()):
            return n, None
        found += [(p, r['t']) for r in verses]
        if found and any(o[1] > (found[0][1] if p == found[0][0] else 0) for o in book.ornaments(p) if o[3] <= bottom):
            closed = True
    return n, (found, closed) if len(found) >= 2 else None


def analyse_one(args):
    """One kalam, from its start up to where the next one starts; `extra`, a
    (page, y) after its ornament where further parts of it begin."""
    global _book
    n, k, nxt, *more = args
    extra = more[0] if more else None
    if _book is None:
        _book = Book(SRC)
    book = _book
    end_page, end_y = end_of(book, nxt)
    pages, ended, dropped = analyse_kalam(book, k, end_page, end_y)
    dup_head = False
    # The heading line (in the title box, or a calligraphed heading) is not a
    # verse of its own: it is laid out with the first verse (with_heads).
    heads = [(pi, r) for pi, pg in enumerate(pages) for r in pg['rows'] if r.get('head')]
    for pg in pages:
        pg['rows'] = [r for r in pg['rows'] if not r.get('head')]
    # A heading that only repeats the first verse row (Ya Husaina par hame
    # qurbaan che: the title box holds the opening line) would print the
    # line twice: the verse already has it.
    first = next(((pi, r) for pi, pg in enumerate(pages) for r in pg['rows']), None)
    if heads and first and len(heads) == 1:
        h = row_text(book, pages[heads[0][0]]['p'], heads[0][1])
        if h and h == row_text(book, pages[first[0]]['p'], first[1]):
            heads = []
            dup_head = True
    st = stanzas_of(pages)
    if not st:
        return n, None, {}
    stanzas, base, hmed, mode = st
    crops = crops_for(pages, stanzas)
    rows = [len(g) for g in stanzas]
    plan = verse_plan(stanzas)
    # Each row's own crop (cut halfway to its neighbours), for verse_plan.
    def row_crops(pages, stanzas, heads=()):
        rows = [c[0] for c in crops_for(pages, [[it] for g in stanzas for it in g])]
        first = with_heads([rows[0]], pages, heads) if rows else []
        return [first[0]] + rows[1:] if len(first) == 1 else rows
    crops = [with_heads(crops[0], pages, heads)] + crops[1:]
    split = plan and {'plan': plan, 'rows': row_crops(pages, stanzas, heads)}
    # A ghazal whose misras are staggered row by row: chosen a couplet at a time.
    couplets = len(stanzas) == 1 and split and all(b - a == 1 for a, b, _ in plan) and staggered([r for _, r in stanzas[0]])
    every = list(pages)
    xpages = extra and analyse_kalam(book, {'p': extra[0], 'y': extra[1], 'box': None, 'part': True}, end_page, end_y, through=True)[0]
    xst = xpages and stanzas_of(xpages)
    if xst:
        # The later parts become further verses after the kalam's own, which
        # keep their numbers: each part's stanzas (or rows) as it stands.
        xstanzas = xst[0]
        xrows = [len(g) for g in xstanzas]
        plain = lambda rows: [(sum(rows[:i]), sum(rows[:i + 1]), i) for i in range(len(rows))]
        r0, s0 = sum(rows), len(rows)
        both = row_crops(pages, stanzas, heads) + row_crops(xpages, xstanzas)
        joined = lambda own, xplan: [*own, *[(a + r0, b + r0, g + s0) for a, b, g in xplan]]
        split = {'plan': joined(plan or plain(rows), verse_plan(xstanzas) or plain(xrows)), 'rows': both}
        crops = crops + crops_for(xpages, xstanzas)
        rows = rows + xrows
        every += xpages
        couplets = False
    used = {part[0] for s in crops for part in s}
    marks = {}
    for pg in every:
        if pg['p'] in used:
            m = {'w': pg['whiteouts'], 'z': pg['zones'], 't': pg['tints'], 'd': pg['drops'], 'b': pg['boxes']}
            marks[pg['p']] = {k2: v for k2, v in m.items() if v}
    return n, {
        'n': n,
        'p': k['p'], 'y': round(k['y'], 1), 'box': k['box'] and [round(v, 1) for v in k['box']],
        'row': k.get('row') and {'ip': k['row']['ip'], 'rect': [round(v, 1) for v in k['row']['rect']]},
        'kind': k['group'][1], 'group': k['group'][2],
        'stanzas': crops, 'rows': rows, **({'split': split} if split else {}),
        'lh': round(hmed, 1), 'pitch': round(base, 1), 'ended': ended, 'dropped': dropped,
        **({'heads': len(heads)} if heads else {}), **({'dup_head': True} if dup_head else {}),
        'pages': sorted(used), **({'couplets': 2} if couplets else {}), **({'parts': extra} if xst else {}),
        **({'was': k['was']} if k.get('was') else {}),
    }, marks


def main():
    from multiprocessing import Pool
    book = Book(SRC)
    kalams = find_kalams(book)
    only = [int(a) for a in sys.argv[1:]]
    print(f'{len(kalams)} kalam starts', file=sys.stderr)
    nxt = lambda n: kalams[n + 1] if n + 1 < len(kalams) else None
    jobs = [(n, k, nxt(n)) for n, k in enumerate(kalams) if not only or n in only]
    done = {}
    with Pool(os.cpu_count() or 2) as pool:
        for i, (n, result, marks) in enumerate(pool.imap(analyse_one, jobs, chunksize=8)):
            done[n] = (result, marks)
            if i % 100 == 0:
                print(f'  {i}/{len(jobs)}', file=sys.stderr)
        # Verses after an ornament that no kalam took: they open the next kalam
        # when its link lands at the top of a later page with no title box;
        # otherwise they are further parts of this one.
        ended = [(n, r, nxt(n)) for n, (r, _) in sorted(done.items()) if r and r['ended']]
        again = []
        for n, orphaned in pool.imap(orphans, ended, chunksize=8):
            if not orphaned:
                continue
            (found, closed), following = orphaned, nxt(n)
            p, top = found[0]
            start = max(PAGE_TOP, top - 6)
            if not closed and following and not following['box'] and (not only or n + 1 in only):
                kalams[n + 1] = {**following, 'p': p, 'y': start, 'was': [following['p'], following['y']]}
                again.append((n + 1, kalams[n + 1], nxt(n + 1)))
                print(f'  kalam {n + 1} starts earlier, on page {p + 1}', file=sys.stderr)
            else:
                again.append((n, kalams[n], following, (p, start)))
                print(f'  kalam {n} has {len(found)} more rows after its ornament, from page {p + 1}', file=sys.stderr)
        for n, result, marks in pool.imap(analyse_one, again):
            done[n] = (result, marks)
    results, whiteouts, pending_alias = [], {}, []
    for n, (result, marks) in sorted(done.items()):
        if result is None:
            # An index entry that points just above its kalam (the end of the
            # page before, or a second name over the same title): an alias.
            pending_alias.append(n)
            continue
        results.append({**result, 'aliases': pending_alias})
        pending_alias = []
        whiteouts.update(marks)
    os.makedirs(OUT_SERVER, exist_ok=True)
    tmp = os.path.join(OUT_SERVER, 'analysis.json')
    with open(tmp, 'w') as f:
        json.dump({'kalams': results, 'whiteouts': {str(k): v for k, v in whiteouts.items()}}, f)
    print('wrote', tmp, file=sys.stderr)


def link_rows(book):
    """Every page link on the section indexes (not the master menu or the two
    verse indexes): narrow title cells (یٰس) too, which index_rows leaves out."""
    rows = []
    for i in sorted(book.index):
        if i == 0 or i + 1 in VERSE_INDEX:
            continue
        for l in book.doc[i].get_links():
            to = l.get('to')
            if l['kind'] == 1 and 0 <= l['page'] < book.n and l['page'] not in book.index:
                rows.append({'ip': i, 'rect': list(l['from']), 't': l['page'], 'y': to.y if to else 0})
    return rows


def covers(k, t, y):
    """Whether analysed kalam k starts at (t, y) or runs through page t."""
    if k['p'] == t and (abs(k['y'] - y) < 80 or (y < 60 and k['y'] < 160)):
        return True
    return k['p'] <= t <= (max(k['pages']) if k['pages'] else k['p'])


def extras():
    """Kalams the index links to that no analysed kalam covers (Yaseen and the
    Dua after it in Dars ni Majlis: their title cells are too narrow for
    index_rows). They are added after every other kalam, so the kalam numbers
    booklets already use never change. Titles: tools/library_titles.txt."""
    book = Book(SRC)
    path = os.path.join(OUT_SERVER, 'analysis.json')
    with open(path) as f:
        A = json.load(f)
    ks = A['kalams']
    missing = {}
    for r in link_rows(book):
        if any(covers(k, r['t'], r['y']) for k in ks):
            continue
        missing.setdefault((r['t'], round(r['y'])), r)
    if not missing:
        print('no index entry is missing a kalam', file=sys.stderr)
        return
    # Where each one ends: where the next kalam (analysed or missing) starts.
    starts = sorted([(k['p'], k['y']) for k in ks] + [(t, r['y']) for (t, _), r in missing.items()])
    n = max(k['n'] for k in ks) + 1
    for (t, _), r in sorted(missing.items()):
        y = r['y'] if r['y'] > 60 else 0
        later = [s for s in starts if s > (t, r['y'])]
        nxt = {'p': later[0][0], 'y': later[0][1]} if later else None
        # A sura closes with its ayat count in red ﴾٨٣﴿ between ornaments,
        # drawn in a font the ٭٭٭٭٭ test cannot read: it ends the kalam there.
        for p in range(t, (nxt['p'] if nxt else book.n - 1) + 1):
            if p in book.index:
                break
            count = [s['bbox'][1] for s in book.spans(p) if '﴾' in s['text'] and s['color'] == 0xff0000 and (p > t or s['bbox'][1] > r['y'])]
            if count:
                nxt = {'p': p, 'y': max(61, min(count) - 2)}
                break
        k = {'p': t, 'y': y, 'box': None, 'row': r, 'group': group_of(r['ip'] + 1)}
        _, result, marks = analyse_one((n, k, nxt))
        if not result:
            print(f'  page {t + 1}: no verses found', file=sys.stderr)
            continue
        ks.append({**result, 'aliases': [], 'extra': True})
        A['whiteouts'].update({str(p): m for p, m in marks.items()})
        print(f'  kalam {n} (entry {len(ks) - 1}) added: page {t + 1}, {len(result["stanzas"])} verses', file=sys.stderr)
        n += 1
    with open(path, 'w') as f:
        json.dump(A, f)


def contents(book, index_kalams):
    """The PDF's own index pages as a menu (public/library/contents.json): each
    page's links, to another index page or to the library kalam at that place,
    so the app can show the index as the PDF has it and open any kalam from
    it. `kalams`: analysis entries in library order."""
    def kalam_at(t, y):
        best = None
        for n, k in enumerate(index_kalams):
            if k['p'] == t:
                d = abs(k['y'] - y) if y > 60 else (0 if k['y'] < 160 else k['y'])
                if d < 80 and (best is None or d < best[0]):
                    best = (d, n)
        if best:
            return best[1]
        # A link into a kalam (a verse index, or a start that became an alias):
        # the kalam running through that page, the latest that starts above.
        inside = [n for n, k in enumerate(index_kalams) if k['p'] <= t <= max(k['pages'] or [k['p']]) and (k['p'] < t or k['y'] <= y + 80)]
        return max(inside, key=lambda n: (index_kalams[n]['p'], index_kalams[n]['y'])) if inside else None
    pages = {}
    for i in sorted(book.index):
        links = []
        for l in book.doc[i].get_links():
            if l['kind'] != 1 or not (0 <= l['page'] < book.n):
                continue
            r = [round(v, 1) for v in l['from']]
            if r[2] - r[0] < 8 or r[3] - r[1] < 8:
                continue  # the slivers beside each cell
            t = l['page']
            to = l.get('to')
            if t in book.index:
                if t != i:
                    links.append({'r': r, 'p': t})
                continue
            n = kalam_at(t, to.y if to else 0)
            if n is not None:
                links.append({'r': r, 'k': n})
        # One link per place: a cell can carry the same link twice.
        seen, uniq = set(), []
        for l in links:
            key = (tuple(round(v) for v in l['r']), l.get('p'), l.get('k'))
            if key not in seen:
                seen.add(key)
                uniq.append(l)
        # A short title links only its own word (یٰس) and its page number
        # another cell: the row between them opens it too, when no other link
        # is in the way.
        def overlap(a, b):
            return min(a[2], b[2]) - max(a[0], b[0]) > 0.5 and min(a[3], b[3]) - max(a[1], b[1]) > 0.5
        merged = []
        for l in uniq:
            if 'k' in l:
                row = next((m for m in merged if m.get('k') == l['k'] and min(m['r'][3], l['r'][3]) - max(m['r'][1], l['r'][1]) > 0.6 * min(m['r'][3] - m['r'][1], l['r'][3] - l['r'][1])), None)
                if row:
                    r = [min(row['r'][0], l['r'][0]), min(row['r'][1], l['r'][1]), max(row['r'][2], l['r'][2]), max(row['r'][3], l['r'][3])]
                    if not any(overlap(r, o['r']) for o in uniq if (o.get('k'), o.get('p')) != (l['k'], None)):
                        row['r'] = r
                        continue
            merged.append(dict(l))
        rect = book.doc[i].rect
        pages[i] = {'w': round(rect.width, 1), 'h': round(rect.height, 1), 'l': merged}
    sections = [{'p': first - 1, 'k': kind, 'g': label} for first, kind, label in GROUPS]
    return {'start': 0, 'pages': pages, 'sections': sections}


def print_groups(plan, couplets=False):
    """Each verse's print group (src/library/geometry.ts stanzasOf): chosen
    verses of one group print as one stanza, at line pitch. Single rows of
    one run (a ghazal's couplets) share their stanza's group; a staggered
    ghazal's two rows of a couplet share one; every verse of two rows or more
    is a group of its own, set a stanza gap from the next (verses that are
    blocks of a run without gaps, Mere Baba ko na maqtal mein, ran together
    into one long verse)."""
    keys = [('c', i // 2) if couplets else ('s', si) if b - a == 1 else ('v', i) for i, (a, b, si) in enumerate(plan)]
    ids = {}
    return [ids.setdefault(key, len(ids)) for key in keys]


def regroup(verses):
    """Print groups for verses frozen from an older build, from their parts:
    a verse of one row ([page, y0, y1, c, c]; the first may carry its heading
    above it) keeps its group, any other gets its own."""
    if 'g' not in verses:
        return verses
    st, g = verses['st'], verses['g']
    one = lambda i: len(st[i]) == 1 and (st[i][0][3] == st[i][0][4] or (i == 0 and len(st) > 1 and len(st[1]) == 1 and st[1][0][3] == st[1][0][4]))
    ids = {}
    return {**verses, 'g': [ids.setdefault(('s', g[i]) if one(i) else ('v', i), len(ids)) for i in range(len(st))]}


def finalize():
    """analysis.json + the transliterated titles → the files the app reads."""
    with open(os.path.join(OUT_SERVER, 'analysis.json')) as f:
        A = json.load(f)
    titles, spellings = {}, {}
    with open(os.path.join(ROOT, 'tools', 'library_titles.txt')) as f:
        for line in f:
            if re.match(r'^\d+\|', line):
                n, t, *other = [part.strip() for part in line.rstrip('\n').split('|')]
                titles[int(n)] = t
                spellings[int(n)] = [o for o in other if o]
    # The library this build replaces: its verses stay what older ids name.
    try:
        with open(os.path.join(OUT_SERVER, 'library.json')) as f:
            before = json.load(f)
    except FileNotFoundError:
        before = None
    # This PDF's kalams in it. Kalams it took from other sources (on its second
    # PDF's pages, tools/build_additions.py) come after them and are no part
    # of this count; one that took a kalam's place holds none of its verses.
    second = ((before or {}).get('extra') or {}).get('first')
    olds = [None if second is not None and k['st'][0][0][0] >= second else k for k in before['kalams']] if before else []
    while olds and olds[-1] is None:
        olds.pop()
    kalams, index = [], []
    for k in A['kalams']:
        if k.get('row'):
            tr = [k['row']['ip']] + k['row']['rect']
        elif k.get('box'):
            tr = [k['p']] + k['box']
        else:
            s0 = k['stanzas'][0][0]
            tr = [s0[0], 30, s0[1], 582, min(s0[2], s0[1] + k['pitch'] * 1.2)]
        def verses(split):
            # Verses other than stanzas; `g` is each one's stanza, which the
            # server prints without a stanza gap inside (server/library.ts).
            if not split:
                return {'st': k['stanzas']}
            rows, plan = split['rows'], split['plan']
            return {'st': [join_parts(rows[a:b]) for a, b, _ in plan], 'g': print_groups(plan, k.get('couplets'))}
        entry = {**verses(k.get('split')), 'lh': k['lh'], 'pitch': k['pitch'], 'tr': [round(v, 1) for v in tr]}
        # The verses older library versions numbered, frozen from the library
        # this replaces, so a booklet keeps exactly the verses it chose:
        # `l3` version 3's, `l2` version 2's (`o`: what version 1 ids leave out).
        # (Kalams are only ever added at the end, so earlier ones keep their place.)
        prev = olds[len(kalams)] if len(kalams) < len(olds) else None
        if prev:
            own = lambda e, keys=('st', 'g'): {x: e[x] for x in keys if x in e}
            l3 = prev.get('l3') if before['v'] >= 4 else None
            l2 = prev.get('l2') if before['v'] >= 4 else None
            if before['v'] < 4:
                # Version 3 printed blocks of a gapless run as one; its verses
                # print apart now, as they do in this version.
                l3 = regroup(own(prev))
                l2 = regroup(prev['l2']) if prev.get('l2') else regroup(own(prev, ('st', 'g', 'o')))
            l3 = l3 or own(prev)
            l2 = l2 or l3
            if l3 != own(entry):
                entry['l3'] = l3
            if l2 != own(entry.get('l3') or entry):
                entry['l2'] = l2
        kalams.append(entry)
        title = titles.get(k['n'], '')
        aliases = [titles[a] for a in k['aliases'] if titles.get(a, '-') not in ('-', '', title)] + spellings.get(k['n'], [])
        # `c`: verses are chosen this many at a time (a couplet of two rows).
        index.append({'t': title, **({'a': aliases} if aliases else {}), 'k': k['kind'], 'g': k['group'],
                      'v': len(entry['st']), 'r': sum(k['rows']), **({'c': k['couplets']} if k.get('couplets') else {})})
    # Kalams from other sources (tools/build_additions.py): one that replaces a
    # library kalam takes its number and its place in the index, with its own
    # verses in the new lettering (older ids name the same verses, so nothing
    # is frozen for them); the others come after every other kalam. Their
    # pages are in a second PDF, numbered on from this one's. `n`: the rows of
    # each of its verses, which the cleaner is told (src/library/geometry.ts).
    extra = None
    try:
        with open(os.path.join(OUT_SERVER, 'additions.json')) as f:
            additions = json.load(f)
    except FileNotFoundError:
        additions = None
    if additions:
        first = len(fitz.open(SRC))
        extra = {'source': additions['source'], 'sha': additions['sha'], 'first': first}
        for a in additions['kalams']:
            entry = {'st': [[[part[0] + first] + part[1:] for part in verse] for verse in a['st']],
                     'lh': a['lh'], 'pitch': a['pitch'], 'tr': [a['tr'][0] + first] + a['tr'][1:], 'n': a['n']}
            if 'replace' in a:
                n = a['replace']
                kalams[n] = entry
                index[n] = {**{x: v for x, v in index[n].items() if x != 'c'}, 'v': len(entry['st']), 'r': a['rows']}
            else:
                kalams.append(entry)
                index.append({'t': a['title'], **({'a': a['aliases']} if a.get('aliases') else {}), 'k': a['kind'], 'g': a['group'],
                              'v': len(entry['st']), 'r': a['rows']})
    used = {part[0] for k in kalams for v in [k, k.get('l2') or {}, k.get('l3') or {}] for s in v.get('st', []) for part in s} | {k['tr'][0] for k in kalams}
    marks = {**{p: m for p, m in (before or {}).get('marks', {}).items() if int(p) in used},
             **{p: m for p, m in A['whiteouts'].items() if int(p) in used}}
    with open(SRC, 'rb') as f:
        digest = hashlib.sha256(f.read()).hexdigest()[:16]
    # `build` changes with the geometry, so made images and cached previews of
    # an older build are never reused (server/library.ts libraryBuild).
    build = hashlib.sha256(json.dumps([digest, kalams, marks] + ([extra['sha']] if extra else []), separators=(',', ':')).encode()).hexdigest()[:16]
    lib = {'v': 4, 'source': 'references/Zikre Husain AS 1446.pdf', 'sha': digest, 'build': build, 'kalams': kalams, 'marks': marks, **({'extra': extra} if extra else {})}
    os.makedirs(OUT_PUBLIC, exist_ok=True)
    with open(os.path.join(OUT_SERVER, 'library.json'), 'w') as f:
        json.dump(lib, f, separators=(',', ':'), ensure_ascii=False)
    with open(os.path.join(OUT_PUBLIC, 'index.json'), 'w') as f:
        json.dump({'v': 4, 'sha': digest, 'build': build, **({'extra': extra['sha']} if extra else {}), 'kalams': index}, f, separators=(',', ':'), ensure_ascii=False)
    with open(os.path.join(OUT_PUBLIC, 'contents.json'), 'w') as f:
        json.dump(contents(Book(SRC), A['kalams']), f, separators=(',', ':'), ensure_ascii=False)
    print(len(kalams), 'kalams;', sum(1 for i in index if not i['t']), 'without a title', file=sys.stderr)


if __name__ == '__main__':
    if sys.argv[1:] == ['--finalize']:
        finalize()
    elif sys.argv[1:] == ['--extras']:
        extras()
        finalize()
    else:
        main()
        if len(sys.argv) == 1:
            finalize()
