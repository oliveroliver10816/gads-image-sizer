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
SRC_EXT = {".jpg", ".jpeg", ".png", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".avif"}

# Below this fraction of the source surviving a crop, cropping is destroying the
# creative rather than reframing it, so "auto" stops cropping.
CROP_FLOOR = 0.62


def assets_for(campaign):
    return [dict(zip(FIELDS, a)) for a in SPEC[campaign]["assets"]]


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

    if pad_rgb is None and has_alpha:
        return canvas
    return canvas.convert("RGB")


def encode(im, fmt):
    """Return (bytes, extension).  Honours Google's 5120 KB ceiling."""
    def png():
        b = io.BytesIO(); im.save(b, "PNG", optimize=True); return b.getvalue()

    def jpg(q):
        b = io.BytesIO()
        (im if im.mode == "RGB" else Image.alpha_composite(
            Image.new("RGBA", im.size, (255, 255, 255, 255)), im).convert("RGB")
         ).save(b, "JPEG", quality=q, optimize=True, progressive=True, subsampling=0)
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
def gather(folder, recursive, out_name):
    it = folder.rglob("*") if recursive else folder.glob("*")
    files = []
    for p in sorted(it):
        if not p.is_file() or p.suffix.lower() not in SRC_EXT:
            continue
        if out_name in p.parts:                 # never eat our own output
            continue
        files.append(p)
    return files


def main():
    ap = argparse.ArgumentParser(description="Resize images into Google Ads image assets.")
    ap.add_argument("folder", help="folder of images")
    ap.add_argument("--type", default="rda", choices=list(SPEC), help="campaign type (default rda)")
    ap.add_argument("--mode", default="auto", choices=["auto", "crop", "pad", "blur"],
                    help="auto crops when little is lost, otherwise blurred backdrop (default auto)")
    ap.add_argument("--pad", default="auto", help="auto | white | black | transparent | #rrggbb")
    ap.add_argument("--format", default="auto", choices=["auto", "png", "jpg"])
    ap.add_argument("--only", default="detect", choices=["detect", "image", "logo", "all"],
                    help="detect = files named *logo* make logo assets, the rest make image assets")
    ap.add_argument("--no-upscale", action="store_true",
                    help="never enlarge - drop to the biggest valid size that fits")
    ap.add_argument("--recursive", action="store_true")
    ap.add_argument("--out", default=None, help="output folder (default <folder>/google-ready)")
    ap.add_argument("--check", action="store_true", help="report only, write nothing")
    args = ap.parse_args()

    folder = Path(args.folder).expanduser().resolve()
    if not folder.is_dir():
        sys.exit(f"not a folder: {folder}")
    out_root = Path(args.out).expanduser().resolve() if args.out else folder / "google-ready"
    files = gather(folder, args.recursive, out_root.name)
    if not files:
        sys.exit(f"no images found in {folder}")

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

    written = 0
    for p in files:
        try:
            im = load(p)
        except Exception as e:
            print(f"SKIP {p.name}: {e}")
            continue
        is_logo = "logo" in p.stem.lower()
        want = {"image": ["image"], "logo": ["logo"], "all": ["image", "logo"],
                "detect": ["logo"] if is_logo else ["image"]}[args.only]
        pad_rgb = parse_pad(args.pad, im, transparent_ok=(im.mode == "RGBA"))
        for a in assets_for(args.type):
            if a["group"] not in want:
                continue
            tw, th = a["w"], a["h"]
            mode = choose_mode(args.mode, a["group"], im.width, im.height, tw, th)
            if args.no_upscale:
                tw, th, capped = shrink_to_native(im.width, im.height, a, mode)
                if capped:
                    print(f'  note: {p.name} is too small for {a["label"]} at native scale; '
                          f'kept the {a["w"]}x{a["h"]} recommended size')
            out = render(im, tw, th, mode, pad_rgb)
            data, ext = encode(out, args.format)
            soft = ""
            if im.width < a["minW"] or im.height < a["minH"]:
                soft = f'  <- SOURCE BELOW MINIMUM ({a["minW"]}x{a["minH"]}), will look soft'
            blank = blank_fraction(im.width, im.height, tw, th, mode)
            if blank > 0.8:
                soft += f'  <- {blank*100:.0f}% BLANK, over Google\'s 80% guidance'
            elif blank > 0.5:
                soft += f'  <- {blank*100:.0f}% of the frame is padding'
            d = out_root / f'{a["key"]}_{a["w"]}x{a["h"]}'
            d.mkdir(parents=True, exist_ok=True)
            dest = d / f'{p.stem}__{a["key"]}_{tw}x{th}.{ext}'
            dest.write_bytes(data)
            written += 1
            print(f'{p.name:<38} -> {a["label"]:<16} {tw}x{th} {mode:<5} {len(data)/1024:7.0f} KB{soft}')

    print("-" * 78)
    print(f"{written} file(s) written to {out_root}")


if __name__ == "__main__":
    main()
