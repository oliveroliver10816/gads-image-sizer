#!/usr/bin/env python3
"""
gads_resize.py - turn any pile of images into Google Ads image assets that
Google Ads Editor will actually accept.

    python3 gads_resize.py ./my-images
    python3 gads_resize.py ./my-images --type pmax --mode crop
    python3 gads_resize.py ./my-images --check

Outputs land in <folder>/google-ready/<asset>/ - one folder per asset slot, so
you can point Editor's image picker straight at the folder it needs.

Only dependency is Pillow:  pip install Pillow
"""
import argparse, io, json, os, re, sys
from pathlib import Path

try:
    from PIL import Image, ImageFilter, ImageOps
except ImportError:
    sys.exit("Pillow is missing.  Install it with:  pip install Pillow")

# --- SPEC ------------------------------------------------------------------
# Verbatim from Google Ads Help, fetched 2026-08-20.  Kept in sync with
# specs.json and index.html by test/test_spec_sync.py - if you edit one, edit
# all three or the test fails.
MAX_FILE_BYTES = 5242880          # "5120 KB"
SPEC = {
    "rda": {
        "label": "Responsive Display Ad",
        "assets": [
            ("horizontal",      "image", "Horizontal",      "1.91:1", 1200,  628, 600, 314, True),
            ("square",          "image", "Square",          "1:1",    1200, 1200, 300, 300, True),
            ("vertical",        "image", "Vertical",        "9:16",    900, 1600, 600, 1067, False),
            ("logo_square",     "logo",  "Square logo",     "1:1",    1200, 1200, 128, 128, False),
            ("logo_horizontal", "logo",  "Horizontal logo", "4:1",    1200,  300, 512, 128, False),
        ],
    },
    "pmax": {
        "label": "Performance Max",
        "assets": [
            ("horizontal",      "image", "Horizontal",      "1.91:1", 1200,  628, 600, 314, True),
            ("square",          "image", "Square",          "1:1",    1200, 1200, 300, 300, True),
            ("vertical",        "image", "Vertical",        "4:5",     960, 1200, 480, 600, False),
            ("logo_square",     "logo",  "Square logo",     "1:1",    1200, 1200, 128, 128, True),
            ("logo_horizontal", "logo",  "Horizontal logo", "4:1",    1200,  300, 512, 128, False),
        ],
    },
    "demandgen": {
        "label": "Demand Gen",
        "assets": [
            ("horizontal",      "image", "Horizontal",      "1.91:1", 1200,  628, 600, 314, True),
            ("square",          "image", "Square",          "1:1",    1200, 1200, 300, 300, True),
            ("vertical",        "image", "Vertical",        "4:5",     960, 1200, 480, 600, False),
            ("vertical_916",    "image", "Vertical (Shorts)","9:16",  1080, 1920, 600, 1067, False),
            ("logo_square",     "logo",  "Square logo",     "1:1",    1200, 1200, 144, 144, True),
        ],
    },
}
FIELDS = ("key", "group", "label", "ratio", "w", "h", "minW", "minH", "required")
# Documented by Google but rejected by Google Ads Editor in practice, so not built
# unless asked for.  See specs.json for the evidence.
OFF_BY_DEFAULT = {("rda", "vertical")}
SRC_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".avif"}

# Below this fraction of the source surviving a crop, cropping is destroying the
# creative rather than reframing it, so "auto" stops cropping.
CROP_FLOOR = 0.62

# Google: "Blank space shouldn't take up more than 80% of the image."  An
# optional slot is skipped rather than filled past this line.
BLANK_CEILING = 0.8


def assets_for(campaign, include_all=False):
    out = [dict(zip(FIELDS, a)) for a in SPEC[campaign]["assets"]]
    if include_all:
        return out
    return [a for a in out if (campaign, a["key"]) not in OFF_BY_DEFAULT]


# --- image work ------------------------------------------------------------
def load(path):
    im = Image.open(path)
    im.seek(0) if getattr(im, "is_animated", False) else None
    im = ImageOps.exif_transpose(im)          # a phone photo is not the size it claims
    if im.mode not in ("RGB", "RGBA"):
        im = im.convert("RGBA" if "A" in im.getbands() or im.mode in ("P", "LA") else "RGB")
    return im


def edge_colour(im):
    """Modal colour of the 1px border, quantised - so padding matches the artwork."""
    rgb = im.convert("RGB")
    w, h = rgb.size
    px = rgb.load()
    counts = {}
    step = max(1, (w + h) // 400)
    coords = ([(x, 0) for x in range(0, w, step)] + [(x, h - 1) for x in range(0, w, step)] +
              [(0, y) for y in range(0, h, step)] + [(w - 1, y) for y in range(0, h, step)])
    for x, y in coords:
        r, g, b = px[x, y][:3]
        k = (r >> 3, g >> 3, b >> 3)
        counts[k] = counts.get(k, 0) + 1
    k = max(counts, key=counts.get)
    return (k[0] << 3 | 4, k[1] << 3 | 4, k[2] << 3 | 4)


def parse_pad(value, im, transparent_ok):
    if value == "transparent":
        return None if transparent_ok else (255, 255, 255)
    if value == "auto":
        return edge_colour(im)
    if value == "white":
        return (255, 255, 255)
    if value == "black":
        return (0, 0, 0)
    m = re.fullmatch(r"#?([0-9a-fA-F]{6})", value)
    if not m:
        raise ValueError("--pad wants auto, white, black, transparent or #rrggbb")
    v = m.group(1)
    return (int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16))


def retained_fraction(sw, sh, tw, th):
    ra, rt = sw / sh, tw / th
    return min(ra, rt) / max(ra, rt)


def choose_mode(mode, group, sw, sh, tw, th):
    if mode != "auto":
        return mode
    if retained_fraction(sw, sh, tw, th) >= CROP_FLOOR:
        return "crop"
    # A logo must sit on a clean field; a photo looks better with a blurred bed.
    return "pad" if group == "logo" else "blur"


def shrink_to_native(sw, sh, asset, mode):
    """Largest output at the asset's exact ratio that needs no enlargement.

    Returns (w, h, capped).  capped is True when honouring that would fall below
    Google's stated minimum, in which case the recommended size is kept and the
    source really is too small.
    """
    tw, th = asset["w"], asset["h"]
    factor = max(tw / sw, th / sh) if mode == "crop" else min(tw / sw, th / sh)
    if factor <= 1:
        return tw, th, False
    nw, nh = round(tw / factor), round(th / factor)
    if nw < asset["minW"] or nh < asset["minH"]:
        return tw, th, True
    return nw, nh, False


def blank_fraction(sw, sh, tw, th, mode):
    """How much of the frame is flat padding.

    Google's own best-practice page: "Blank space shouldn't take up more than
    80% of the image."  Only a flat pad counts - a blurred bed is imagery.
    """
    if mode != "pad":
        return 0.0
    s = min(tw / sw, th / sh)
    return max(0.0, 1 - (sw * s) * (sh * s) / (tw * th))


def eligible_slots(name, assets, only):
    """Which asset slots a file may be assigned to."""
    is_logo = "logo" in Path(name).stem.lower()
    want = {"image": ["image"], "logo": ["logo"], "all": ["image", "logo"],
            "detect": ["logo"] if is_logo else ["image"]}[only]
    return [a for a in assets if a["group"] in want]


def fit_score(sw, sh, asset):
    """How much of the slot the image fills when contained. 1.0 is a perfect match."""
    return retained_fraction(sw, sh, asset["w"], asset["h"])


def assign_slots(items, assets, only):
    """One slot per image: every slot gets the image that fits it best.

    `items` is a list of (name, width, height).  Returns (index, asset, reused)
    where `reused` marks an image that had to fill a second slot because there
    were not enough images to go round.

    Slots are filled required-first, so the two shapes Google insists on get the
    pick of the images.  An OPTIONAL slot is left empty rather than filled with
    something that would land over Google's own 80% blank-space line - a
    landscape photo stretched into a 9:16 frame is 70% empty and helps nobody.
    Anything still unassigned afterwards goes to its own nearest shape.
    """
    pairs = [(i, eligible_slots(name, assets, only), w, h)
             for i, (name, w, h) in enumerate(items)]
    order = [a for a in assets if a["required"]] + [a for a in assets if not a["required"]]

    assigned, extra, used = {}, [], set()
    for a in order:
        pool = [(fit_score(w, h, a), -i, i) for i, el, w, h in pairs
                if i not in used and any(x["key"] == a["key"] for x in el)]
        if pool:
            score, _, i = max(pool)
            if not a["required"] and (1 - score) > BLANK_CEILING:
                continue                       # leave the optional slot empty
            assigned[i] = a
            used.add(i)
        else:
            pool = [(fit_score(w, h, a), -i, i) for i, el, w, h in pairs
                    if any(x["key"] == a["key"] for x in el)]
            if pool and a["required"]:         # better a duplicate than a dead ad
                extra.append((max(pool)[2], a))

    for i, el, w, h in pairs:                  # leftovers go where they fit best
        if i not in used and el:
            assigned[i] = max(el, key=lambda a: fit_score(w, h, a))
            used.add(i)

    result = [(i, assigned[i], False) for i in sorted(assigned)]
    result += [(i, a, True) for i, a in extra]
    return result


def uncovered_required(result, assets):
    filled = {a["key"] for _, a, _ in result}
    return [a for a in assets if a["required"] and a["key"] not in filled]


def render(im, tw, th, mode, pad_rgb):
    sw, sh = im.size
    has_alpha = im.mode == "RGBA"
    bg = (0, 0, 0, 0) if pad_rgb is None else tuple(pad_rgb) + (255,)
    canvas = Image.new("RGBA", (tw, th), bg)

    if mode == "crop":
        scale = max(tw / sw, th / sh)
    else:
        scale = min(tw / sw, th / sh)
    nw, nh = max(1, round(sw * scale)), max(1, round(sh * scale))

    if mode == "blur":
        # Cover-scale, overfill by 12% so the blur has material at the edges.
        cs = max(tw / sw, th / sh) * 1.12
        bw, bh = max(1, round(sw * cs)), max(1, round(sh * cs))
        bed = im.convert("RGB").resize((bw, bh), Image.LANCZOS)
        bed = bed.filter(ImageFilter.GaussianBlur(max(8, round(max(tw, th) * 0.035))))
        canvas.paste(bed.convert("RGBA"), ((tw - bw) // 2, (th - bh) // 2))

    fg = im.resize((nw, nh), Image.LANCZOS)
    box = ((tw - nw) // 2, (th - nh) // 2)
    canvas.paste(fg, box, fg if has_alpha else None)

    # Transparent padding was asked for: keep the alpha channel even when the
    # source had none, or the transparent margin is silently filled with black.
    if pad_rgb is None:
        return canvas
    return canvas.convert("RGB")


def encode(im, fmt):
    """Return (bytes, extension).  Honours Google's 5120 KB ceiling.

    Nothing is carried over from the source file: the canvas is freshly built,
    and `info` is emptied so Pillow cannot re-attach an ICC profile, a dpi pair
    or any text chunk.  No EXIF is ever passed, so none is ever written.
    """
    im = im.copy()
    im.info = {}

    def png():
        b = io.BytesIO()
        im.save(b, "PNG", optimize=True)          # no pnginfo=, so no text chunks
        return b.getvalue()

    def jpg(q):
        b = io.BytesIO()
        flat = im if im.mode == "RGB" else Image.alpha_composite(
            Image.new("RGBA", im.size, (255, 255, 255, 255)), im).convert("RGB")
        flat.info = {}
        flat.save(b, "JPEG", quality=q, optimize=True, progressive=True, subsampling=0)
        return b.getvalue()

    if fmt in ("png", "auto"):
        data = png()
        if len(data) <= MAX_FILE_BYTES:
            return data, "png"
        if fmt == "png":
            for q in (95, 90, 85, 80, 70):        # PNG asked for but impossible
                d = jpg(q)
                if len(d) <= MAX_FILE_BYTES:
                    return d, "jpg"
            return d, "jpg"
    for q in (95, 92, 88, 84, 78, 70, 60):
        d = jpg(q)
        if len(d) <= MAX_FILE_BYTES:
            return d, "jpg"
    return d, "jpg"


# --- checking --------------------------------------------------------------
def check(path, campaign):
    """What Google Ads Editor will say about this file, before you try to post it."""
    try:
        im = load(path)
    except Exception as e:
        return {"ok": False, "notes": [f"cannot read: {e}"], "matches": []}
    w, h = im.size
    size = path.stat().st_size
    notes, matches = [], []
    for a in assets_for(campaign):
        if abs(w / h - a["w"] / a["h"]) <= 0.01 * (a["w"] / a["h"]):
            if w >= a["minW"] and h >= a["minH"]:
                matches.append(a["label"])
            else:
                notes.append(f'{a["label"]} ratio, but below the {a["minW"]}x{a["minH"]} minimum')
    if not matches:
        notes.append(f"{w}x{h} ({w/h:.3f}:1) matches no {SPEC[campaign]['label']} image slot")
    if path.suffix.lower() not in (".jpg", ".jpeg", ".png"):
        notes.append(f"{path.suffix} is not accepted - Google takes .jpg and .png only")
    if size > MAX_FILE_BYTES:
        notes.append(f"{size/1024:.0f} KB is over the 5120 KB ceiling")
    return {"ok": bool(matches) and not notes, "notes": notes, "matches": matches,
            "w": w, "h": h, "bytes": size}


# --- driving ---------------------------------------------------------------
def gather(folder, recursive, out_root):
    it = folder.rglob("*") if recursive else folder.glob("*")
    files = []
    for p in sorted(it):
        if not p.is_file() or p.suffix.lower() not in SRC_EXT:
            continue
        if out_root == p.parent or out_root in p.parents:   # never eat our own output
            continue
        files.append(p)
    return files


def rel_dir(path, folder):
    """Where this file sat inside the folder that was handed in."""
    r = path.parent.relative_to(folder)
    return "" if str(r) == "." else str(r)


def main():
    ap = argparse.ArgumentParser(description="Resize images into Google Ads image assets.")
    ap.add_argument("folder", help="folder of images")
    ap.add_argument("--type", default="rda", choices=list(SPEC), help="campaign type (default rda)")
    ap.add_argument("--mode", default="fit", choices=["fit", "auto", "crop", "blur"],
                    help="fit keeps the whole image and pads the rest (default)")
    ap.add_argument("--pad", default="transparent",
                    help="transparent (default) | auto | white | black | #rrggbb")
    ap.add_argument("--format", default="auto", choices=["auto", "png", "jpg"])
    ap.add_argument("--only", default="detect", choices=["detect", "image", "logo", "all"],
                    help="detect = files named *logo* fill logo slots, the rest fill image slots")
    ap.add_argument("--include-916", action="store_true",
                    help="also build the 9:16 vertical for a responsive display ad; Google "
                         "documents it on one page but Editor warns on it")
    ap.add_argument("--every-size", action="store_true",
                    help="old behaviour: build every asset size from every image")
    ap.add_argument("--no-upscale", action="store_true",
                    help="never enlarge - drop to the biggest valid size that fits")
    ap.add_argument("--out", default=None,
                    help="output folder (default <folder>/<folder name>)")
    ap.add_argument("--check", action="store_true", help="report only, write nothing")
    args = ap.parse_args()

    folder = Path(args.folder).expanduser().resolve()
    if not folder.is_dir():
        sys.exit(f"not a folder: {folder}")
    # The folder keeps its name, so the set stays identifiable, and the originals
    # are never at risk of being overwritten by a file of the same name.
    out_root = Path(args.out).expanduser().resolve() if args.out else folder / folder.name
    files = gather(folder, True, out_root)   # subfolders are the point now
    if not files:
        sys.exit(f"no images found in {folder}")

    assets = assets_for(args.type, include_all=args.include_916)
    print(f"{SPEC[args.type]['label']}  |  {len(files)} source file(s)  |  {folder}")
    print("-" * 78)

    if args.check:
        bad = 0
        for p in files:
            r = check(p, args.type)
            tag = "OK  " if r["ok"] else "FAIL"
            bad += 0 if r["ok"] else 1
            extra = ", ".join(r["matches"]) if r["matches"] else "; ".join(r["notes"])
            print(f'{tag} {p.name:<44} {r.get("w","?")}x{r.get("h","?")}  {extra}')
        print("-" * 78)
        print(f"{len(files)-bad} usable, {bad} would be rejected")
        return

    loaded = []
    for p in files:
        try:
            loaded.append((p, load(p)))
        except Exception as e:
            print(f"SKIP {p.name}: {e}")

    # Each folder is its own set of assets, so each folder is covered on its own.
    # Pooling them would let one folder's square stand in for another's, and the
    # second ad would go up without one.
    groups = {}
    for idx, (p, im) in enumerate(loaded):
        groups.setdefault(rel_dir(p, folder), []).append(idx)

    plan, missing = [], {}
    for rel, idxs in groups.items():
        if args.every_size:
            sub = [(i, a, False) for i in idxs
                   for a in eligible_slots(loaded[i][0].name, assets, args.only)]
        else:
            sub = assign_slots([(loaded[i][0].name, loaded[i][1].width, loaded[i][1].height)
                                for i in idxs], assets, args.only)
            sub = [(idxs[i], a, r) for i, a, r in sub]
        plan += [(i, a, r, rel) for i, a, r in sub]
        gone = uncovered_required([(0, a, r) for _, a, r, _ in
                                   [(x, y, z, rel) for x, y, z in sub]], assets)
        # A folder holding nothing but logos was never going to be an ad set,
        # so it does not get told it is missing the image slots.
        has_creative = any(any(x["group"] == "image" for x in
                               eligible_slots(loaded[i][0].name, assets, args.only))
                           for i in idxs)
        if gone and has_creative:
            missing[rel] = gone

    out_root.mkdir(parents=True, exist_ok=True)
    written, seen = 0, set()
    for i, a, reused, rel in plan:
        p, im = loaded[i]
        tw, th = a["w"], a["h"]
        mode = choose_mode("pad" if args.mode == "fit" else args.mode,
                           a["group"], im.width, im.height, tw, th)
        if args.no_upscale:
            tw, th, capped = shrink_to_native(im.width, im.height, a, mode)
        pad_rgb = parse_pad(args.pad, im, transparent_ok=True)
        out = render(im, tw, th, mode, pad_rgb)
        data, ext = encode(out, "png" if pad_rgb is None and args.format == "auto"
                           else args.format)

        # The file keeps its own name, in the same place in the tree it came from.
        name = f"{p.stem}.{ext}"
        key = f"{rel}/{name}"
        if key in seen or reused or args.every_size:
            name = f'{p.stem} {tw}x{th}.{ext}'
            key = f"{rel}/{name}"
        while key in seen:
            name = f'{p.stem} {tw}x{th} {len(seen)}.{ext}'
            key = f"{rel}/{name}"
        seen.add(key)

        dest_dir = out_root / rel if rel else out_root
        dest_dir.mkdir(parents=True, exist_ok=True)
        (dest_dir / name).write_bytes(data)
        written += 1
        note = "  <- second slot, name suffixed" if reused else ""
        if im.width < a["minW"] or im.height < a["minH"]:
            note += f'  <- SOURCE BELOW MINIMUM ({a["minW"]}x{a["minH"]}), will look soft'
        blank = blank_fraction(im.width, im.height, tw, th, mode)
        if blank > 0.8:
            note += f"  <- {blank*100:.0f}% BLANK, over Google's 80% guidance"
        where = f"{rel}/" if rel else ""
        print(f'{(where + p.name)[:40]:<40} -> {a["label"]:<15} {tw}x{th} {mode:<4} '
              f'{len(data)/1024:6.0f} KB  {where}{name}{note}')

    print("-" * 78)
    print(f"{written} file(s) written to {out_root}"
          + (f", across {len(groups)} folder(s)" if len(groups) > 1 else ""))
    for rel, gone in missing.items():
        print(f'WARNING: {rel or "(root)"} has nothing filling '
              + ", ".join(a["label"] for a in gone)
              + " - Google requires it, so that folder will not make a postable ad.")


if __name__ == "__main__":
    main()
