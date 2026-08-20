#!/usr/bin/env python3
"""Checks the CLI by reading the files it actually wrote, not its stdout."""
import shutil, subprocess, sys, tempfile
from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import gads_resize as G

fails, checks = [], 0


def ok(cond, msg):
    global checks
    checks += 1
    if not cond:
        fails.append(msg)


def fixtures(d):
    im = Image.new("RGB", (1122, 1402), (8, 8, 10))
    ImageDraw.Draw(im).rectangle((120, 600, 1000, 760), fill=(200, 20, 30))
    im.save(d / "referrer-analysis.png")
    p = Image.new("RGB", (2400, 1600))
    px = p.load()
    for y in range(0, 1600, 2):
        for x in range(0, 2400, 2):
            c = ((x * 7) % 255, (y * 11) % 255, ((x + y) * 3) % 255)
            for dy in (0, 1):
                for dx in (0, 1):
                    px[min(x + dx, 2399), min(y + dy, 1599)] = c
    p.save(d / "photo.jpg", quality=95)
    lg = Image.new("RGBA", (600, 600), (0, 0, 0, 0))
    ImageDraw.Draw(lg).ellipse((40, 40, 560, 560), fill=(220, 30, 40, 255))
    lg.save(d / "brand-logo.png")
    Image.new("RGB", (1200, 628), (18, 40, 90)).save(d / "already-valid.png")
    Image.new("RGB", (200, 150), (30, 120, 90)).save(d / "tiny.png")


def run(*args, cwd):
    r = subprocess.run([sys.executable, str(ROOT / "gads_resize.py"), *args],
                       capture_output=True, text=True, cwd=cwd)
    return r.returncode, r.stdout + r.stderr


def written(out):
    return {p.name: Image.open(p).size for p in out.rglob("*.*")}


def main():
    tmp = Path(tempfile.mkdtemp())
    src = tmp / "creatives"
    src.mkdir()
    fixtures(src)

    # ---- unit: the pure decisions ------------------------------------
    ok(round(G.retained_fraction(1122, 1402, 1200, 628), 3) == 0.419,
       "retained fraction for the 1122x1402 -> 1.91:1 case is wrong")
    ok(G.choose_mode("auto", "image", 1122, 1402, 1200, 628) == "blur",
       "auto should not crop a 0.80:1 source into 1.91:1")
    ok(G.choose_mode("auto", "logo", 600, 600, 1200, 300) == "pad",
       "a logo should pad, never sit on a blurred bed")
    ok(G.choose_mode("auto", "image", 2400, 1600, 1200, 1200) == "crop",
       "auto should crop when most of the frame survives")
    a = dict(w=1200, h=628, minW=600, minH=314)
    ok(G.shrink_to_native(2400, 1600, a, "crop") == (1200, 628, False),
       "a large source should keep the recommended size")
    ok(G.shrink_to_native(800, 500, a, "crop") == (800, 419, False),
       "a source that cannot fill 1200x628 should drop to its native scale")
    ok(G.shrink_to_native(200, 150, a, "crop") == (1200, 628, True),
       "a source under the minimum should be capped and flagged")

    ok(round(G.blank_fraction(1122, 1402, 1200, 628, "pad"), 2) == 0.58,
       "blank fraction for the padded portrait case is wrong")
    ok(G.blank_fraction(1122, 1402, 1200, 628, "blur") == 0.0,
       "a blurred bed is imagery, it must not count as blank space")
    ok(G.blank_fraction(1200, 628, 1200, 628, "pad") == 0.0,
       "an exact-size source has no padding")
    ok(round(G.blank_fraction(600, 600, 1200, 300, "pad"), 2) == 0.75,
       "a square logo padded to 4:1 should read as 75% blank")

    # ---- the checker -------------------------------------------------
    code, out = run(str(src), "--check", cwd=tmp)
    ok(code == 0, "--check exited non-zero")
    ok("referrer-analysis.png" in out and "matches no" in out,
       "--check did not reject the 1122x1402 portrait")
    ok("OK   already-valid.png" in out, "--check did not pass a 1200x628 image")
    ok("2 usable, 3 would be rejected" in out, f"--check tally is wrong:\n{out}")
    ok(not (src / "google-ready").exists(), "--check wrote files, it must not")

    # ---- a default responsive display run -----------------------------
    code, out = run(str(src), cwd=tmp)
    ok(code == 0, f"default run failed:\n{out}")
    outdir = src / "google-ready"
    w = written(outdir)
    ok(len(w) == 14, f"4 image files x 3 assets + 1 logo x 2 assets = 14, got {len(w)}")
    WANT = {"horizontal": (1200, 628), "square": (1200, 1200), "vertical": (900, 1600),
            "logo_square": (1200, 1200), "logo_horizontal": (1200, 300)}
    for name, size in w.items():
        key = name.rsplit("__", 1)[1].rsplit("_", 1)[0]
        ok(size == WANT[key], f"{name} is {size}, expected {WANT[key]}")
    for p in outdir.rglob("*.*"):
        ok(p.stat().st_size <= G.MAX_FILE_BYTES, f"{p.name} is over the 5120 KB ceiling")
        ok(p.suffix in (".png", ".jpg"), f"{p.name} is not a png or jpg")
    ok(any("logo_horizontal" in n for n in w), "the logo did not produce a 4:1 asset")
    ok(not any(n.startswith("photo__logo") for n in w),
       "a photograph was turned into a logo asset by Detect")
    ok("SOURCE BELOW MINIMUM" in out, "the undersized source was not flagged")

    # one folder per asset slot, which is what Editor's picker wants
    folders = sorted(p.name for p in outdir.iterdir() if p.is_dir())
    ok(folders == ["horizontal_1200x628", "logo_horizontal_1200x300",
                   "logo_square_1200x1200", "square_1200x1200", "vertical_900x1600"],
       f"asset folders are wrong: {folders}")
    ok(w.get("referrer-analysis__vertical_900x1600.png") == (900, 1600),
       "the responsive-display 9:16 vertical was not produced")

    # ---- rerunning must not eat its own output ------------------------
    code, out = run(str(src), "--recursive", cwd=tmp)
    ok(code == 0, "recursive rerun failed")
    ok(len(written(outdir)) == 14, "a recursive rerun reprocessed its own output")

    # ---- performance max, no upscale ----------------------------------
    shutil.rmtree(outdir)
    code, out = run(str(src), "--type", "pmax", "--no-upscale", "--only", "image", cwd=tmp)
    ok(code == 0, f"pmax run failed:\n{out}")
    w = written(outdir)
    ok(any(s == (960, 1200) for s in w.values()), "no 4:5 vertical was produced for pmax")
    ok(not any(s == (900, 1600) or s == (1080, 1920) for s in w.values()),
       "Performance Max produced a 9:16 image, which it has no slot for")
    ok(w.get("already-valid__horizontal_1200x628.png") == (1200, 628),
       "an already-correct file did not come through untouched in size")
    # Under Auto a 1.91:1 source lands on a blurred bed at native scale, so the
    # 1200x1200 canvas costs nothing.  Crop is the mode that would enlarge it,
    # and that is the path --no-upscale has to shorten.
    ok(w.get("already-valid__square_1200x1200.png") == (1200, 1200),
       "blur at native scale should still fill the 1200x1200 canvas")
    shutil.rmtree(outdir)
    run(str(src), "--type", "pmax", "--no-upscale", "--mode", "crop", "--only", "image", cwd=tmp)
    w = written(outdir)
    ok(w.get("already-valid__square_628x628.png") == (628, 628),
       f"--no-upscale --mode crop should shrink the square to 628x628, got "
       f"{[k for k in w if 'already-valid__square' in k]}")
    ok(w.get("photo__square_1200x1200.png") == (1200, 1200),
       "a big source should still get the full recommended size under --no-upscale")

    # ---- explicit modes ------------------------------------------------
    shutil.rmtree(outdir)
    run(str(src), "--mode", "pad", "--pad", "#ff0000", "--only", "image", cwd=tmp)
    im = Image.open(outdir / "horizontal_1200x628" / "referrer-analysis__horizontal_1200x628.png")
    ok(im.getpixel((3, 314))[:3] == (255, 0, 0), f"--pad #ff0000 did not paint the bars red: {im.getpixel((3,314))}")
    ok(im.size == (1200, 628), "pad mode changed the output size")

    shutil.rmtree(outdir)
    run(str(src), "--mode", "crop", "--only", "image", cwd=tmp)
    im = Image.open(outdir / "horizontal_1200x628" / "referrer-analysis__horizontal_1200x628.png")
    corners = [im.getpixel(c)[:3] for c in [(3, 3), (1196, 3), (3, 624), (1196, 624)]]
    ok(all(c != (255, 0, 0) for c in corners), "crop mode left padding behind")

    # a run that pads heavily must say so
    shutil.rmtree(outdir)
    _, padout = run(str(src), "--mode", "pad", "--only", "logo", cwd=tmp)
    ok("75% of the frame is padding" in padout,
       f"a square logo padded to 4:1 was not flagged as mostly padding:\n{padout}")

    # ---- format forcing ------------------------------------------------
    shutil.rmtree(outdir)
    run(str(src), "--format", "jpg", "--only", "image", cwd=tmp)
    ok(all(p.suffix == ".jpg" for p in outdir.rglob("*.*")), "--format jpg produced non-jpg files")

    shutil.rmtree(tmp)
    print(f"{checks - len(fails)}/{checks} checks passed")
    if fails:
        print("\nFAILED:")
        for f in fails:
            print(" -", f)
        sys.exit(1)
    print("cli OK")


if __name__ == "__main__":
    main()
