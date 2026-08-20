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

    # ---- assignment: one slot per image, every slot covered ------------
    items = [("promo.jpg", 1600, 900), ("offer.png", 900, 900),
             ("hero.png", 1122, 1402), ("brand-logo.png", 512, 512)]
    plan = G.assign_slots(items, G.assets_for("rda"), "detect")
    keys = {items[i][0]: a["key"] for i, a, _ in plan}
    ok(len(plan) == 4, f"4 images in should plan 4 out, got {len(plan)}")
    ok(keys["promo.jpg"] == "horizontal", f'1600x900 should be horizontal, got {keys["promo.jpg"]}')
    ok(keys["offer.png"] == "square", f'900x900 should be square, got {keys["offer.png"]}')
    ok(keys["brand-logo.png"] == "logo_square",
       f'a file named *logo* must fill a logo slot, got {keys["brand-logo.png"]}')
    ok(not G.uncovered_required(plan, G.assets_for("rda")),
       "the required slots were left uncovered")

    # one image alone still has to cover both required slots, so it is reused
    solo = G.assign_slots([("only.png", 1600, 900)], G.assets_for("rda"), "detect")
    ok(len(solo) == 2 and any(r for _, _, r in solo),
       f"a lone image must be reused to cover horizontal AND square, got {solo}")

    # coverage must hold when nothing is naturally square
    wides = G.assign_slots([(f"wide{n}.png", 1600, 900) for n in range(5)],
                           G.assets_for("rda"), "image")
    ok(not G.uncovered_required(wides, G.assets_for("rda")),
       "five landscapes did not cover the square slot")
    ok(len(wides) == 5, f"5 landscapes should still give 5 files, got {len(wides)}")

    # an optional slot is skipped rather than filled past the 80% blank line
    wide = G.assign_slots([("a.png", 4000, 500), ("b.png", 4000, 500)],
                          G.assets_for("rda"), "image")
    ok(all(a["key"] != "vertical" for _, a, _ in wide),
       "an 8:1 strip was forced into the 9:16 slot, which would be over 90% blank")

    # ---- a default responsive display run -----------------------------
    code, out = run(str(src), cwd=tmp)
    ok(code == 0, f"default run failed:\n{out}")
    outdir = src / src.name
    ok(outdir.is_dir(), f"the output folder should keep the source folder's name: {outdir}")
    w = written(outdir)
    ok(len(w) == 5, f"5 images in should give 5 files out, got {len(w)}: {sorted(w)}")
    ok(sorted(w) == ["already-valid.png", "brand-logo.png", "photo.png",
                     "referrer-analysis.png", "tiny.png"],
       f"filenames were changed: {sorted(w)}")
    ok(not any(p.is_dir() for p in outdir.iterdir()),
       "the output folder has sub-folders; it should be flat")
    for p in outdir.rglob("*.*"):
        ok(p.stat().st_size <= G.MAX_FILE_BYTES, f"{p.name} is over the 5120 KB ceiling")
        im = Image.open(p)
        ok(im.mode == "RGBA", f"{p.name} is {im.mode}, transparent padding needs RGBA")
        ok(im.size in {(a["w"], a["h"]) for a in G.assets_for("rda")},
           f"{p.name} is {im.size}, which is not a Google size")
        ok(not dict(im.getexif()) and not im.info.get("icc_profile"),
           f"{p.name} still carries metadata")
    ok("WARNING" not in out, f"a full set should not warn about coverage:\n{out}")

    # ---- rerunning must not eat its own output ------------------------
    code, out = run(str(src), cwd=tmp)
    ok(code == 0, "rerun failed")
    ok(len(written(outdir)) == 5, "a recursive rerun reprocessed its own output")

    # ---- every-size is still available --------------------------------
    shutil.rmtree(outdir)
    code, out = run(str(src), "--every-size", cwd=tmp)
    w = written(outdir)
    ok(len(w) == 10, f"--every-size should give 10 files, got {len(w)}")
    ok(len(set(w)) == len(w), "--every-size produced colliding filenames")

    # ---- performance max ----------------------------------------------
    shutil.rmtree(outdir)
    code, out = run(str(src), "--type", "pmax", cwd=tmp)
    w = written(outdir)
    ok(len(w) == 5, f"pmax should also give 5 files out, got {len(w)}")
    ok(any(s == (960, 1200) for s in w.values()), "no 4:5 vertical was produced for pmax")
    ok(not any(s in ((900, 1600), (1080, 1920)) for s in w.values()),
       "Performance Max produced a 9:16 image, which it has no slot for")

    # ---- the folder tree comes back the way it went in ------------------
    tree = tmp / "campaign"
    for sub in ["ad-1", "ad-2", "brand/logos"]:
        (tree / sub).mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (1600, 900), (20, 60, 120)).save(tree / "ad-1" / "wide.png")
    Image.new("RGB", (1100, 1400), (120, 30, 40)).save(tree / "ad-1" / "tall.png")
    Image.new("RGB", (1600, 900), (30, 110, 80)).save(tree / "ad-2" / "hero.jpg")
    Image.new("RGB", (1200, 700), (90, 60, 120)).save(tree / "ad-2" / "second.png")
    lg = Image.new("RGBA", (600, 600), (0, 0, 0, 0))
    ImageDraw.Draw(lg).ellipse((30, 30, 570, 570), fill=(220, 30, 40, 255))
    lg.save(tree / "brand" / "logos" / "brand-logo.png")
    Image.new("RGB", (1400, 800), (60, 60, 60)).save(tree / "top.png")

    code, out = run(str(tree), cwd=tmp)
    ok(code == 0, f"tree run failed:\n{out}")
    tout = tree / "campaign"
    got = sorted(str(p.relative_to(tout)).replace("\\", "/") for p in tout.rglob("*.*"))
    ok(got == ["ad-1/tall.png", "ad-1/wide.png", "ad-2/hero.png", "ad-2/second.png",
               "brand/logos/brand-logo.png", "top 1200x1200.png", "top.png"],
       f"the folder tree was not mirrored: {got}")

    # each folder is covered on its OWN - the killer case, because pooling them
    # would let ad-1's square stand in for ad-2's and ad-2 would post without one
    for sub in ("ad-1", "ad-2"):
        sizes = {Image.open(p).size for p in (tout / sub).glob("*.*")}
        ok((1200, 628) in sizes and (1200, 1200) in sizes,
           f"{sub} is not independently covered: {sizes}")
    ok("brand/logos" not in out or "WARNING" not in out.split("brand/logos")[-1][:200],
       "a logos-only folder was warned about as if it were an ad set")
    ok("across 4 folder(s)" in out, f"the folder count is wrong:\n{out}")

    # ---- the 9:16 vertical is off unless asked for ----------------------
    ok(all(a["key"] != "vertical" for a in G.assets_for("rda")),
       "the responsive-display 9:16 vertical is not off by default")
    ok(any(a["key"] == "vertical" for a in G.assets_for("rda", include_all=True)),
       "the 9:16 vertical vanished from the spec instead of being switched off")
    ok(any(a["key"] == "vertical" for a in G.assets_for("pmax")),
       "the Performance Max 4:5 vertical was switched off by mistake")
    # A folder of two images has two required slots to fill, so the optional
    # vertical correctly stays empty there.  Test the flag where there is slack.
    shutil.rmtree(outdir)
    code, out = run(str(src), "--include-916", cwd=tmp)
    sizes = {Image.open(p).size for p in outdir.rglob("*.*")}
    ok((900, 1600) in sizes, f"--include-916 did not build the 9:16 vertical: {sizes}")
    shutil.rmtree(outdir)
    code, out = run(str(src), cwd=tmp)
    sizes = {Image.open(p).size for p in outdir.rglob("*.*")}
    ok((900, 1600) not in sizes, f"the 9:16 vertical was built without being asked for: {sizes}")

    # ---- explicit modes ------------------------------------------------
    shutil.rmtree(outdir)
    run(str(src), "--mode", "fit", "--pad", "#ff0000", "--only", "image", cwd=tmp)
    im = Image.open(outdir / "photo.png")
    ok(im.getpixel((3, 3))[:3] == (255, 0, 0),
       f"--pad #ff0000 did not paint the bars red: {im.getpixel((3, 3))}")
    ok(im.mode == "RGB", "an explicit pad colour should not leave an alpha channel")

    shutil.rmtree(outdir)
    run(str(src), "--mode", "crop", "--pad", "#ff0000", "--only", "image", cwd=tmp)
    im = Image.open(outdir / "photo.png")
    corners = [im.getpixel(c)[:3] for c in [(3, 3), (im.width - 3, 3)]]
    ok(all(c != (255, 0, 0) for c in corners), "crop mode left padding behind")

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
