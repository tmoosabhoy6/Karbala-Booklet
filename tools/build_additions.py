"""Kalams the library takes from other sources than Zikre Husain AS 1446.

Some kalams are wanted in other lettering than the Zikre Husain PDF sets them
in, and some are not in it at all. Their sources (references/additions/) are
pictures: slides of pasted screenshots, or a booklet scanned with a phone.
This makes one small PDF of them (server/library/additions.pdf), every verse
a clean page of its own at print resolution, and says where each verse is
(server/library/additions.json). `tools/build_library.py --finalize` then puts
them into the library: a kalam with `replace` takes the place of that library
kalam (same number, same verses, new lettering), the others are added after
every other kalam. The app renders them like any Zikre Husain verse.

Nothing is redrawn: the ink is the source's own. It is separated from the
paper, verse numbers and badges are left out, small pictures are enlarged and
their soft edges sharpened (as server/ink.ts does for screenshots), and every
verse of a kalam is brought to one lettering size by its line pitch.

Needs PyMuPDF, numpy, scipy and Pillow:  python3 tools/build_additions.py
`--sheets <folder>` also writes contact sheets of every verse, to check them.
"""
import hashlib, io, json, os, sys

import numpy as np
import pymupdf as fitz
from PIL import Image
from scipy import ndimage as ndi

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SOURCES = os.path.join(ROOT, 'references', 'additions')
OUT = os.path.join(ROOT, 'server', 'library')

PX = 4            # pixels per PDF point in additions.pdf; the app renders at this zoom
LH = 128 / PX     # the row height the library is told, so its zoom is PX (geometry.ts zoomOf)
ROW = 110         # px: height of a verse row's ink band, as server/ink.ts enhances screenshots to
PAGE_W = 612      # pt, as Zikre Husain; verses are centred in it
SPAN = (18, 594)  # pt: what the library crops of a page (geometry.ts spanOf)
PAD = 6           # pt of paper above and below a verse on its page
EDGE_LOW, EDGE_HIGH = 0.2, 0.8  # server/ink.ts: the upscaled edge is clear below, solid above
STRONG, FAINT = 90 / 255, 14 / 255


# ---- ink ---------------------------------------------------------------

def ink_of(rgb, colour):
    """Ink coverage (0..1) of an RGB picture on light paper, and whether each
    pixel is coloured. Black-only lettering reads the least-covered channel,
    so a highlighter mark or a yellowed speck is not ink; and a coloured
    thing pasted over it (a slide's speaker icon) goes with its soft rim."""
    a = rgb.astype(np.float32)
    edge = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    bg = np.maximum(1, np.median(edge, axis=0))
    deficit = np.clip((bg - a) / bg, 0, 1)
    cover = deficit.max(axis=2) if colour else deficit.min(axis=2)
    cover[cover < 0.045] = 0
    chroma = a.max(axis=2) - a.min(axis=2)
    if colour:
        return cover, (chroma > 45) & (cover > 0)
    labels, boxes = components(chroma > 35)
    for i, box in enumerate(boxes):
        if (labels[box] == i + 1).sum() < 30:
            continue
        near = (slice(max(0, box[0].start - 12), box[0].stop + 12), slice(max(0, box[1].start - 12), box[1].stop + 12))
        cover[near][cover[near] < 0.6] = 0
        cover[ndi.binary_dilation(labels == i + 1)] = 0
    return cover, np.zeros(cover.shape, bool)


def components(mask):
    labels, n = ndi.label(mask, structure=np.ones((3, 3)))
    return labels, ndi.find_objects(labels)


def without_specks(cover, pitch):
    """Drop dust: a tiny mark far from any lettering (a letter's dot is small
    too, but sits by its letter)."""
    labels, boxes = components(cover > 0.15)
    if len(boxes) < 2:
        return cover
    size = np.bincount(labels.ravel())
    small = np.flatnonzero(size < (pitch * 0.16) ** 2)
    small = small[small > 0]
    for i in small:
        others = (labels > 0) & (labels != i)
        box = boxes[i - 1]
        r = int(pitch * 0.3)
        near = (slice(max(0, box[0].start - r), box[0].stop + r), slice(max(0, box[1].start - r), box[1].stop + r))
        if not others[near].any():
            cover = np.where(ndi.binary_dilation(labels == i, iterations=2), 0, cover)
    return cover


def bands_of(cover, level=55 / 255):
    """Rows of lettering [top, bottom) from the ink's row profile, detached
    dots and vowel marks joined to the nearest row (src/library/ink.ts findBands)."""
    h, w = cover.shape
    on = (cover > level).sum(axis=1) >= max(2, w * 0.0015)
    raw, start = [], -1
    for y in range(h + 1):
        v = y < h and on[y]
        if v and start < 0:
            start = y
        if not v and start >= 0:
            raw.append([start, y]); start = -1
    tall = sorted(b - a for a, b in raw if b - a >= 4)
    typical = tall[int(len(tall) * 0.7)] if tall else 10
    main = [[a, b] for a, b in raw if b - a >= typical * 0.4]
    if not main:
        return raw
    for a, b in raw:
        if b - a >= typical * 0.4:
            continue
        near = min(main, key=lambda l: max(0, a - l[1], l[0] - b))
        near[0], near[1] = min(near[0], a), max(near[1], b)
    merged = []
    for band in sorted(main):
        if merged and band[0] <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], band[1])
        else:
            merged.append(band)
    # Two rows whose marks touch read as one tall band: cut at the valley
    # between them (src/library/ink.ts splitMergedRows).
    normal = sorted(b - a for a, b in merged)[(len(merged) - 1) // 2]
    out, pending = [], merged[::-1]
    while pending:
        a, b = pending.pop()
        if len(merged) < 2 or b - a < normal * 1.7:
            out.append([a, b]); continue
        profile = (cover[a:b] > level).sum(axis=1)
        lo, hi = round((b - a) * 0.3), round((b - a) * 0.7)
        cut = lo + int(np.argmin(profile[lo:hi + 1]))
        if profile[cut] > profile.max() * 0.35:
            out.append([a, b]); continue
        pending += [[a + cut + 1, b], [a, a + cut]]
    return out


def centre_of(cover, a, b):
    rows = cover[a:b].sum(axis=1)
    return float((rows * np.arange(a, b)).sum() / rows.sum()) if rows.sum() else (a + b) / 2


def pitch_of(centres):
    d = sorted(np.diff(centres))
    return float(d[(len(d) - 1) // 2]) if len(d) else 0.0


def sharpen(cover, scale, firm=False):
    """The ink at `scale` times its size: washed-out ink brought to full
    strength, lone faint specks dropped, a Lanczos enlargement, and each soft
    enlarged edge made crisp (server/ink.ts enhance). Tones that are not
    solid ink (a grey flourish, a pale wash) keep their own strength."""
    inked = cover[cover > 40 / 255]
    core = float(np.percentile(inked, 95)) if inked.size > 50 else 1.0
    gain = min(4, (245 / 255) / max(core, 1 / 255)) if core < 230 / 255 else 1
    a = np.clip(cover * gain, 0, 1)
    labels, _ = ndi.label(a >= FAINT, structure=np.ones((3, 3)))
    keep = np.zeros(labels.max() + 1, bool)
    keep[np.unique(labels[a >= STRONG])] = True
    keep[0] = False
    a = np.where(keep[labels], a, 0)
    # Solid lettering: ink that reaches full strength nearby.
    solid = ndi.maximum_filter(a, size=7) >= 0.75
    size = (max(1, round(a.shape[1] * scale)), max(1, round(a.shape[0] * scale)))
    up = lambda m, how: np.asarray(Image.fromarray(m.astype(np.float32), mode='F').resize(size, how), dtype=np.float32)
    big, m = np.clip(up(a, Image.LANCZOS), 0, 1), np.clip(up(solid, Image.BILINEAR), 0, 1)
    if scale > 1.05 or firm:
        t = np.clip((big - EDGE_LOW) / (EDGE_HIGH - EDGE_LOW), 0, 1)
        big = m * (t * t * (3 - 2 * t)) + (1 - m) * big
    return big


def tint_of(rgb, cover, coloured, size):
    """Each pixel's ink colour at the enlarged `size`: that of the nearest
    pixel that is all ink (solid, or inside a stroke of a paler tone such as a
    grey flourish), so a letter's soft edge has its letter's colour (black for
    lettering that is not coloured)."""
    a = rgb.astype(np.float32)
    edge = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    bg = np.median(edge, axis=0)
    c = np.maximum(cover, 0.01)[..., None]
    pure = np.clip((a - (1 - c) * bg) / c, 0, 255)
    pure[~coloured] = 0
    core = (cover >= 0.5) | ndi.binary_erosion(cover >= 0.2, structure=np.ones((3, 3)))
    if not core.any():
        return np.zeros((size[1], size[0], 3), np.uint8)
    _, (iy, ix) = ndi.distance_transform_edt(~core, return_indices=True)
    tint = pure[iy, ix].astype(np.uint8)
    return np.asarray(Image.fromarray(tint).resize(size, Image.NEAREST))


def on_paper(alpha, tint):
    """The ink on white paper, as the library's renderer will see it. Edge
    strengths and tints are kept in a few dozen steps, which no eye tells
    apart and which packs to a third of the size."""
    a = (np.rint(alpha * 31) / 31)[..., None]
    t = (tint.astype(np.int32) + 4) // 8 * 8
    return np.clip(np.rint(np.minimum(t, 255) * a + 255 * (1 - a)), 0, 255).astype(np.uint8)


# ---- verses ------------------------------------------------------------

class Verse:
    """One verse: its ink at source size, and the rows found in it. `tint`:
    each pixel's ink colour when the source's own colours are not to be read
    (a photographed page). `firm`: its edges are made crisp at any scale (a
    photograph's ink is soft even when it is not enlarged)."""
    def __init__(self, rgb, cover, coloured, tint=None, firm=False):
        rows = bands_of(cover)
        cover = without_specks(cover, pitch_of([centre_of(cover, a, b) for a, b in rows]) or 40)
        ys, xs = np.nonzero(cover > 0.15)
        box = (slice(max(0, ys.min() - 3), ys.max() + 4), slice(max(0, xs.min() - 3), xs.max() + 4))
        self.rgb, self.cover, self.coloured = rgb[box], cover[box], coloured[box]
        self.tint, self.firm = None if tint is None else tint[box], firm
        self.bands = bands_of(self.cover)
        self.centres = [centre_of(self.cover, a, b) for a, b in self.bands]
        self.pitch = pitch_of(self.centres)
        self.band = float(np.median([b - a for a, b in self.bands]))

    def enlarged(self, scale):
        alpha = sharpen(self.cover, scale, self.firm)
        size = (alpha.shape[1], alpha.shape[0])
        tint = tint_of(self.rgb, self.cover, self.coloured, size) if self.tint is None else np.asarray(Image.fromarray(self.tint).resize(size, Image.NEAREST))
        return on_paper(alpha, tint)


def slide_pictures(doc, page):
    """The pictures pasted on a slide: (bbox, RGB pixels), each upright."""
    out = []
    for info in doc[page].get_image_info(xrefs=True):
        img = Image.open(io.BytesIO(doc.extract_image(info['xref'])['image'])).convert('RGB')
        out.append((info['bbox'], np.asarray(img)))
    return out


def ya_sayyid(doc):
    """Slides 2-52, the picture at the top right: verses 1-51. The verse's
    number stands alone above its first row and is left out."""
    verses = []
    for p in range(1, 52):
        _, rgb = next(x for x in slide_pictures(doc, p) if x[0][0] > 450 and x[0][1] < 270)
        cover, coloured = ink_of(rgb, False)
        rows = bands_of(cover)
        if len(rows) < 5:
            raise SystemExit(f'Ya Sayyid al-Shuhada, slide {p + 1}: {len(rows)} rows, expected the number and four rows')
        centres = [centre_of(cover, a, b) for a, b in rows[-4:]]
        pitch = pitch_of(centres)
        labels, boxes = components(cover > 0.25)
        for i, box in enumerate(boxes):
            if (box[0].start + box[0].stop) / 2 < centres[0] - pitch * 0.62:
                cover[labels == i + 1] = 0
        cover[:int(centres[0] - pitch * 0.62)][cover[:int(centres[0] - pitch * 0.62)] < 0.5] = 0
        verses.append(Verse(rgb, cover, coloured))
    return verses


def fulk(doc):
    """Slides 2-53, the picture at the top left: verses 1-52."""
    verses = []
    for p in range(1, 53):
        _, rgb = next(x for x in slide_pictures(doc, p) if x[0][0] < 450 and x[0][1] < 270)
        verses.append(Verse(rgb, *ink_of(rgb, False)))
    # Verse 14: a speaker icon pasted on the slide hides half of the هُ of
    # اَبَاهُ; it is set again from the هُ of مَوْلَاهُ in verse 15. (Verse 27's
    # كَوْكَبٍ has the same icon over the join of its second ك, and no other
    # كَوْكَبٍ to mend it from: there the icon alone is taken off.)
    mend(verses, 14, (0.495, 0.525, 0.525, 0.615), 15, (0.452, 0.355, 0.478, 0.435), anchor='right')
    return verses


def zikr(doc):
    """Slides 2-33, the picture below: verses 1-32 (later slides repeat them).
    The red drop with the verse's number in it is left out."""
    verses = []
    for p in range(1, 33):
        _, rgb = next(x for x in slide_pictures(doc, p) if x[0][1] > 270)
        cover, coloured = ink_of(rgb, True)
        a = rgb.astype(int)
        red = (cover > 0.25) & (a[..., 0] - np.maximum(a[..., 1], a[..., 2]) > 60)
        rows = bands_of(cover)
        pitch = pitch_of([centre_of(cover, r0, r1) for r0, r1 in rows])
        labels, boxes = components(ndi.binary_closing(red, structure=np.ones((3, 3))))
        found = 0
        for i, box in enumerate(boxes):
            h, w = box[0].stop - box[0].start, box[1].stop - box[1].start
            filled = ndi.binary_fill_holes(labels[box] == i + 1).sum() / (h * w)
            if pitch * 0.25 <= h <= pitch * 0.9 and 0.5 <= w / h <= 1.6 and filled >= 0.6 and box[0].stop < rows[-1][0] + pitch * 0.2:
                cover[max(0, box[0].start - 3):box[0].stop + 3, max(0, box[1].start - 3):box[1].stop + 3] = 0
                found += 1
        if found != 1:
            raise SystemExit(f'Zikr al-Husain, slide {p + 1}: {found} number badges found, expected one')
        verses.append(Verse(rgb, cover, coloured & (cover > 0)))
    return verses


# ---- a booklet photographed page by page -------------------------------

def page_pixels(doc, p):
    """A scanned page upright, at its photograph's own resolution."""
    info = doc[p].get_image_info()[0]
    zoom = min(info['width'], info['height']) / min(doc[p].rect.width, doc[p].rect.height)
    pm = doc[p].get_pixmap(matrix=fitz.Matrix(zoom, zoom))
    return np.frombuffer(pm.samples, np.uint8).reshape(pm.height, pm.width, 3).copy()


def photo_ink(rgb):
    """Ink coverage of a photographed page: against the paper around each
    spot (the brightest nearby), so shading across the page is not ink."""
    a = rgb.astype(np.float32)
    h, w = a.shape[:2]
    small = np.asarray(Image.fromarray(a.max(axis=2).astype(np.uint8)).resize((w // 8, h // 8), Image.BILINEAR)).astype(np.float32)
    paper = ndi.gaussian_filter(ndi.maximum_filter(small, size=25), 8)
    paper = np.maximum(np.asarray(Image.fromarray(paper).resize((w, h), Image.BILINEAR)), 60)[..., None]
    cover = np.clip((paper - a) / paper, 0, 1).max(axis=2)
    cover[cover < 0.045] = 0
    return cover


def skew_of(cover):
    """The angle (degrees) that makes the rows of lettering level."""
    small = np.asarray(Image.fromarray((cover * 255).astype(np.uint8)).resize((cover.shape[1] // 4, cover.shape[0] // 4), Image.BILINEAR)).astype(np.float32)
    best = (0.0, -1.0)
    for angle in np.arange(-4, 4.01, 0.25):
        r = ndi.rotate(small, angle, reshape=False, order=1)
        score = float(np.var(np.diff(r[:, r.shape[1] // 6:-r.shape[1] // 6].sum(axis=1))))
        if score > best[1]:
            best = (float(angle), score)
    return best[0]


def revive(cover, pitch):
    """Ink the scan washed out (glare on the page) brought back to full
    strength from what is left of it: each spot is strengthened by how weak
    the strongest ink near it is, and where a stroke was washed hollow, its
    two remaining edges are closed to one stroke again. Only what is there
    is strengthened; no shape is added."""
    near = ndi.gaussian_filter(ndi.maximum_filter(ndi.gaussian_filter(cover, 2), size=int(pitch * 0.35)), pitch * 0.2)
    gain = np.where(near > 0.08, np.clip(0.9 / np.maximum(near, 1e-3), 1, 6), 1)
    out = np.clip(cover * gain, 0, 1)
    faded = ndi.gaussian_filter((gain > 1.6).astype(np.float32), pitch * 0.1) > 0.3
    r = max(2, round(pitch * 0.027))
    y, x = np.ogrid[-r:r + 1, -r:r + 1]
    out = np.where(faded, np.maximum(out, ndi.grey_closing(out, footprint=x * x + y * y <= r * r)), out)
    return np.clip(ndi.gaussian_filter(out, 1.0), 0, 1)


def scanned_verses(doc, erase=()):
    """A booklet's verses, each three black rows and a red refrain row, three
    to a photographed page. Left out: the stanza number beside each verse's
    first rows, page numbers, notes written in the margin (`erase`: (page, x0,
    y0, x1, y1) as fractions of the page), the page's border and whatever the
    photograph caught beside the page. Returns the verses and the refrain's red."""
    found, reds = [], []
    for p in range(len(doc)):
        rgb = page_pixels(doc, p)
        for page, x0, y0, x1, y1 in erase:
            if page == p:
                h, w = rgb.shape[:2]
                rgb[int(y0 * h):int(y1 * h), int(x0 * w):int(x1 * w)] = 255
        angle = skew_of(photo_ink(rgb))
        if angle:
            rgb = ndi.rotate(rgb, angle, reshape=False, order=1, cval=255)
        cover = photo_ink(rgb)
        h, w = cover.shape
        # Rows, read down the middle of the text column (the numbers and the
        # margins are not there), and which of them are red.
        xs = np.flatnonzero((cover > 0.3).sum(axis=0) > h * 0.02)
        mid = slice(int(xs.min() + (xs.max() - xs.min()) * 0.38), int(xs.min() + (xs.max() - xs.min()) * 0.62))
        a = rgb.astype(int)
        red = (a[..., 0] - np.maximum(a[..., 1], a[..., 2]) > 40) & (cover > 0.3)
        rows = [(r0, r1, centre_of(cover[:, mid], r0, r1), red[r0:r1, mid].sum() > 0.5 * (cover[r0:r1, mid] > 0.3).sum()) for r0, r1 in bands_of(cover[:, mid])]
        pitch = pitch_of([r[2] for r in rows])
        cover = revive(cover, pitch)
        labels, boxes = components(cover > 0.25)
        cy = np.array([(b[0].start + b[0].stop) / 2 for b in boxes])
        cx = np.array([(b[1].start + b[1].stop) / 2 for b in boxes])
        xm = (mid.start + mid.stop) / 2
        x0s, x1s = np.array([b[1].start for b in boxes]), np.array([b[1].stop for b in boxes])
        mass = ndi.sum(cover, labels, index=np.arange(1, len(boxes) + 1))
        big = np.array([b[0].stop - b[0].start for b in boxes]) > pitch * 0.25
        for i, row in enumerate(rows):
            if not row[3] or i < 3 or any(r[3] for r in rows[i - 3:i]):
                continue  # not a refrain under three black rows (the bismillah, the border)
            verse = rows[i - 3:i + 1]
            centres = np.array([r[2] for r in verse])
            step = float(np.median(np.diff(centres)))
            if np.abs(np.diff(centres) / step - 1).max() > 0.3:
                raise SystemExit(f'page {p + 1}: uneven rows {np.round(centres)}')
            # Lettering only: nothing taller than a row (the shadow down the
            # page's edge, a thumb), nothing beyond the verse's rows.
            tall = np.array([b[0].stop - b[0].start for b in boxes]) > step * 1.25
            # A photographed page is rarely quite level: the rows are lines
            # with one slope, found from the letters themselves.
            slope = 0.0
            for _ in range(4):
                dy = cy[:, None] - (centres[None, :] + slope * (cx[:, None] - xm))
                of = np.abs(dy).argmin(axis=1)
                off = dy[np.arange(len(boxes)), of]
                on = np.flatnonzero(~tall & big & (np.abs(off) < step * 0.3) & (cy > centres[0] - step) & (cy < centres[3] + step))
                slope += float(np.polyfit(cx[on] - xm, off[on], 1, w=np.sqrt(mass[on]))[0]) if len(on) > 3 else 0.0
            dy = cy[:, None] - (centres[None, :] + slope * (cx[:, None] - xm))
            of = np.abs(dy).argmin(axis=1)
            off = dy[np.arange(len(boxes)), of]
            inside = ~tall & (dy[:, 0] > -step * 0.8) & (dy[:, 3] < step * 0.6)
            # On its row's line: its middle close to the line, or, for a
            # letter with a tall stem or a deep tail, a little further off.
            level = (np.abs(off) < step * 0.2) | (big & (np.abs(off) < step * 0.38))
            # The stanza number stands between the first two rows, to the
            # left, with no letter of either row above or below it.
            number = np.zeros(len(boxes), bool)
            between = inside & (dy[:, 0] > step * 0.25) & (dy[:, 1] < -step * 0.25)
            letters = np.flatnonzero(inside & level & ~between & (of < 2))
            for c in np.flatnonzero(between):
                if not ((x1s[letters] > x0s[c] - step * 0.4) & (x0s[letters] < x1s[c] + step * 0.4)).any():
                    number[c] = True
            keep = np.zeros(len(boxes), bool)
            for r in range(4):
                # The row's lettering: the heaviest run of ink on its line
                # (a page number or a note in the margin stands apart from
                # it), with the dots and vowel marks over and under it.
                body = np.flatnonzero(inside & level & ~number & (of == r))
                order = body[np.argsort(x0s[body])]
                runs, end = [], -1e9
                for c in order:
                    if x0s[c] - end > step * 0.8:
                        runs.append([])
                    runs[-1].append(c)
                    end = max(end, x1s[c])
                run = max(runs, key=lambda cs: mass[cs].sum())
                keep |= inside & ~number & (of == r) & (x1s > x0s[run].min() - step * 0.3) & (x0s < x1s[run].max() + step * 0.3)
            # What is left out, for the build's report: anything sizeable is worth a look.
            around = inside & ~keep & ~number & (x1s > x0s[keep].min()) & (x0s < x1s[keep].max())
            dropped = float(mass[around].sum() / mass[keep].sum())
            mask = ndi.binary_dilation(np.isin(labels, np.flatnonzero(keep) + 1), iterations=3)
            ys, xs_ = np.nonzero(mask)
            box = (slice(max(0, ys.min() - 40), ys.max() + 40), slice(max(0, xs_.min() - 40), xs_.max() + 40))
            vc = np.where(mask, cover, 0)[box]
            row_y = centres[3] + slope * (np.arange(w)[None, :] - xm)
            refrain = (mask & (np.abs(np.arange(h)[:, None] - row_y) < step * 0.5))[box]
            reds.append(np.median(a[box][refrain & red[box]], axis=0))
            # Levelled, so its rows print straight.
            turn = float(np.degrees(np.arctan(slope)))
            if abs(turn) > 0.1:
                vc = np.clip(ndi.rotate(vc, turn, reshape=False, order=1), 0, 1)
                refrain = ndi.rotate(refrain.astype(np.uint8), turn, reshape=False, order=0) > 0
            found.append((vc, refrain))
            if dropped > 0.004:
                print(f'  verse {len(found)} (page {p + 1}): {dropped:.1%} of the ink among its rows left out as not lettering', file=sys.stderr)
    colour = np.median(reds, axis=0).astype(np.uint8)
    return [Verse(np.zeros(vc.shape + (3,), np.uint8), vc, np.zeros(vc.shape, bool), refrain[..., None] * colour, firm=True) for vc, refrain in found]


def mend(verses, target, box, source, from_box, anchor='left'):
    """A word the scan washed out past reading, set again from the same word
    where the same booklet prints it clearly in another verse. Verses count
    from 1; a box is (x0, y0, x1, y1) as fractions of its verse's picture and
    takes the marks whose middle lies in it. The word keeps its place: its
    left edge, where it meets the next word (or its right edge, `anchor`),
    and its height on the row's line."""
    def marks(v, b):
        h, w = v.cover.shape
        labels, boxes = components(v.cover > 0.25)
        ids = [i + 1 for i, s in enumerate(boxes) if b[0] * w <= (s[1].start + s[1].stop) / 2 <= b[2] * w and b[1] * h <= (s[0].start + s[0].stop) / 2 <= b[3] * h]
        mask = ndi.binary_dilation(np.isin(labels, ids), iterations=3)
        ys, xs = np.nonzero(mask)
        return mask, (ys.min(), ys.max() + 1, xs.min(), xs.max() + 1)
    t, s = verses[target - 1], verses[source - 1]
    old, (ty0, ty1, tx0, tx1) = marks(t, box)
    new, (sy0, sy1, sx0, sx1) = marks(s, from_box)
    row = lambda v, y0, y1: min(v.centres, key=lambda c: abs(c - (y0 + y1) / 2))
    scale = t.pitch / s.pitch
    word = np.where(new, s.cover, 0)[sy0:sy1, sx0:sx1]
    size = (max(1, round(word.shape[1] * scale)), max(1, round(word.shape[0] * scale)))
    word = np.clip(np.asarray(Image.fromarray(word.astype(np.float32), mode='F').resize(size, Image.LANCZOS)), 0, 1)
    y = round(row(t, ty0, ty1) + (sy0 - row(s, sy0, sy1)) * scale)
    x = tx0 if anchor == 'left' else tx1 - size[0]
    t.cover[old] = 0
    h, w = t.cover.shape
    if y < 0 or x + size[0] > w or y + size[1] > h:
        pad = (max(0, -y), max(0, y + size[1] - h), max(0, x + size[0] - w))
        t.cover = np.pad(t.cover, ((pad[0], pad[1]), (0, pad[2])))
        t.rgb, t.coloured = np.pad(t.rgb, ((pad[0], pad[1]), (0, pad[2]), (0, 0)), constant_values=255), np.pad(t.coloured, ((pad[0], pad[1]), (0, pad[2])))
        if t.tint is not None:
            t.tint = np.pad(t.tint, ((pad[0], pad[1]), (0, pad[2]), (0, 0)))
        y += pad[0]
    t.cover[y:y + size[1], x:x + size[0]] = np.maximum(t.cover[y:y + size[1], x:x + size[0]], word)
    if t.tint is not None:
        t.tint[y:y + size[1], x:x + size[0]][word > 0] = 0
    t.bands = bands_of(t.cover)
    t.centres = [centre_of(t.cover, a, b) for a, b in t.bands]
    t.pitch = pitch_of(t.centres)
    t.band = float(np.median([b - a for a, b in t.bands]))


def husaina(doc):
    verses = scanned_verses(doc, erase=NOTES)
    if len(verses) != 40:
        raise SystemExit(f'Husaina Ya Husaina Ya Husaina: {len(verses)} verses found, expected 40')
    # Words at the start of a first row, where glare took most of the ink:
    # عجب (verse 12) as verse 39 opens with it, چهے (15) as verse 20's second
    # row does, نبي (23) as verse 2 does.
    mend(verses, 12, (0.885, 0, 1, 0.2), 39, (0.86, 0, 1, 0.2))
    mend(verses, 15, (0.915, 0.03, 1, 0.25), 20, (0.885, 0.36, 1, 0.62))
    mend(verses, 23, (0.9, 0, 1, 0.26), 2, (0.915, 0, 1, 0.27))
    return verses


# Notes written in the scan's margins: (page, x0, y0, x1, y1), fractions of the page.
NOTES = []


KALAMS = [
    {'replace': 0, 'source': 'Ya Sayyid al-Shuhada, Fulk al-Husain, Zikr al-Husain.pdf', 'verses': ya_sayyid, 'rows': 4},
    {'replace': 1, 'source': 'Ya Sayyid al-Shuhada, Fulk al-Husain, Zikr al-Husain.pdf', 'verses': fulk, 'rows': 6},
    {'replace': 2, 'source': 'Ya Sayyid al-Shuhada, Fulk al-Husain, Zikr al-Husain.pdf', 'verses': zikr, 'rows': 5},
    # Syedna Mufaddal Saifuddin TUS's marsiya of 1447 (سواري غم ني آوي كربلاء ما), named by its refrain.
    {'title': 'Husaina Ya Husaina Ya Husaina', 'aliases': ['Sawari gham ni aavi Karbala ma', 'Ya Husaina Ya Husaina'], 'kind': 'marathi', 'group': 'Marasi',
     'source': 'Husaina Ya Husaina Ya Husaina 1447.pdf', 'verses': husaina, 'rows': 4, 'title_row': 3},
]


# ---- the PDF -----------------------------------------------------------

def build(sheets=None, only=None):
    out = fitz.open()
    entries = []
    for spec in KALAMS if only is None else [KALAMS[only]]:
        doc = fitz.open(os.path.join(SOURCES, spec['source']))
        verses = spec['verses'](doc)
        name = spec.get('title') or f"library kalam {spec['replace']}"
        for i, v in enumerate(verses):
            if len(v.bands) != spec['rows']:
                raise SystemExit(f'{name}, verse {i + 1}: {len(v.bands)} rows found, expected {spec["rows"]}')
        # One lettering size: every verse scaled so its line pitch is the
        # kalam's, and that pitch such that a row's ink band is ROW px tall.
        pitch = ROW * float(np.median([v.pitch / v.band for v in verses]))
        widest = max(v.cover.shape[1] * pitch / v.pitch for v in verses)
        pitch *= min(1, (SPAN[1] - SPAN[0] - 8) * PX / widest)
        st, pictures = [], []
        for v in verses:
            scale = pitch / v.pitch
            img = v.enlarged(scale)
            h, w = img.shape[:2]
            page = out.new_page(width=PAGE_W, height=np.ceil(h / PX + PAD * 2))
            x = round((PAGE_W / 2 - w / PX / 2) * PX) / PX
            pix = fitz.Pixmap(fitz.csRGB, w, h, img.tobytes(), False)
            if (img[..., 0] == img[..., 1]).all() and (img[..., 1] == img[..., 2]).all():
                pix = fitz.Pixmap(fitz.csGRAY, pix)
            page.insert_image(fitz.Rect(x, PAD, x + w / PX, PAD + h / PX), pixmap=pix)
            c = [PAD + y * scale / PX for y in (v.centres[0], v.centres[-1])]
            st.append([[page.number, 1, round(page.rect.height - 1, 2), round(c[0], 1), round(c[1], 1)]])
            pictures.append(img)
        # The title's preview: the first verse's first row (`title_row` picks another).
        first = verses[0]
        scale = pitch / first.pitch
        a, b = first.bands[spec.get('title_row', 0)]
        tr = [st[0][0][0], 30, round(PAD + a * scale / PX - 2, 1), 582, round(PAD + b * scale / PX + 2, 1)]
        entry = {k: spec[k] for k in ('replace', 'title', 'aliases', 'kind', 'group') if k in spec}
        entries.append({**entry, 'st': st, 'lh': LH, 'pitch': round(pitch / PX, 1), 'tr': tr, 'rows': sum(len(v.bands) for v in verses)})
        print(f'{name}: {len(verses)} verses, pitch {pitch:.0f} px, scale {min(pitch / v.pitch for v in verses):.2f}-{max(pitch / v.pitch for v in verses):.2f}', file=sys.stderr)
        if sheets:
            contact_sheets(pictures, os.path.join(sheets, f"{len(entries) - 1}"))
    out.set_metadata({'title': 'Kalam additions', 'producer': 'tools/build_additions.py'})
    data = out.tobytes(garbage=3, deflate=True, no_new_id=True)
    with open(os.path.join(OUT, 'additions.pdf'), 'wb') as f:
        f.write(data)
    with open(os.path.join(OUT, 'additions.json'), 'w') as f:
        json.dump({'source': 'server/library/additions.pdf', 'sha': hashlib.sha256(data).hexdigest()[:16], 'kalams': entries}, f, separators=(',', ':'), ensure_ascii=False)
    print(f'{len(out)} pages, {len(data) / 1e6:.1f} MB', file=sys.stderr)


def contact_sheets(pictures, prefix, per=12, cols=3, width=560):
    for s in range(0, len(pictures), per):
        tiles = []
        for img in pictures[s:s + per]:
            im = Image.fromarray(img)
            tiles.append(im.resize((width, max(1, round(im.height * width / im.width))), Image.LANCZOS) if im.width > width else im)
        rows = [tiles[i:i + cols] for i in range(0, len(tiles), cols)]
        heights = [max(t.height for t in r) + 12 for r in rows]
        sheet = Image.new('RGB', (cols * (width + 12), sum(heights)), (255, 255, 255))
        y = 0
        for r, h in zip(rows, heights):
            for i, t in enumerate(r):
                sheet.paste(t, (i * (width + 12) + (width - t.width) // 2, y))
            y += h
        sheet.save(f'{prefix}-{s // per}.png')


if __name__ == '__main__':
    sheets = sys.argv[sys.argv.index('--sheets') + 1] if '--sheets' in sys.argv else None
    if sheets:
        os.makedirs(sheets, exist_ok=True)
    build(sheets, int(sys.argv[sys.argv.index('--only') + 1]) if '--only' in sys.argv else None)
