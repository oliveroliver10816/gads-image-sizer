#!/usr/bin/env python3
"""Drives the real panel in a real browser and checks the real pixels.

The point of this file is that it decodes every image the panel produces and
compares its actual width and height against the spec, unzips the ZIP the
panel writes, and fails on a single console error.  A test that only asserted
"the page rendered" would have passed on every bug found while building it.
"""
import base64, io, json, subprocess, sys, zipfile
from pathlib import Path

from PIL import Image
from playwright.sync_api import sync_playwright

SPEC_RDA = [
    {"key": "horizontal", "w": 1200, "h": 628}, {"key": "square", "w": 1200, "h": 1200},
    {"key": "vertical", "w": 900, "h": 1600}, {"key": "logo_square", "w": 1200, "h": 1200},
    {"key": "logo_horizontal", "w": 1200, "h": 300},
]


def retained(sw, sh, tw, th):
    a, t = sw / sh, tw / th
    return min(a, t) / max(a, t)

ROOT = Path(__file__).resolve().parent.parent
FIX = ROOT / "test" / "browser-fixtures"
import os
BASE = os.environ.get("SIZER_BASE", "file://" + str(ROOT) + "/")
PAGE = BASE + "index.html"

fails, checks = [], 0


def ok(cond, msg):
    global checks
    checks += 1
    if not cond:
        fails.append(msg)


def make_fixtures():
    from PIL import ImageDraw
    FIX.mkdir(parents=True, exist_ok=True)
    # the exact shape that Google Ads Editor rejected
    im = Image.new("RGB", (1122, 1402), (8, 8, 10))
    d = ImageDraw.Draw(im)
    d.ellipse((-300, -300, 500, 500), fill=(120, 10, 20))
    d.rectangle((120, 600, 1000, 760), fill=(200, 20, 30))
    im.save(FIX / "referrer-analysis.png")
    # a normal landscape photograph
    p = Image.new("RGB", (800, 500))
    px = p.load()
    for y in range(500):
        for x in range(800):
            px[x, y] = ((x * 7) % 255, (y * 11) % 255, ((x + y) * 3) % 255)
    p.save(FIX / "photo.jpg", quality=88)
    # a logo, transparent, and named so Detect picks it up
    lg = Image.new("RGBA", (600, 600), (0, 0, 0, 0))
    ImageDraw.Draw(lg).ellipse((40, 40, 560, 560), fill=(220, 30, 40, 255))
    lg.save(FIX / "brand-logo.png")
    # already the right shape and size
    Image.new("RGB", (1200, 628), (18, 40, 90)).save(FIX / "already-valid.png")
    # a non-ASCII name, because his own folder is Vietnamese
    Image.new("RGB", (900, 900), (40, 90, 40)).save(FIX / "quang-cao-về.png")
    # below Google's minimum
    Image.new("RGB", (200, 150), (30, 120, 90)).save(FIX / "tiny.png")


PUT_FILES = """
async (payload) => {
  const files = payload.map(p => {
    const bin = atob(p.b64), arr = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
    return new File([arr], p.name, { type: p.type });
  });
  await window.__t.addFiles(files, payload.map(p => p.dir || ""));
  return window.__t.S.files.map(f => ({ name: f.name, dir: f.dir, w: f.w, h: f.h,
                                        verdict: window.__t.verdict(f) }));
}
"""

READ_OUTS = """
async () => {
  const out = [];
  for (const o of window.__t.S.outs) {
    const bmp = await createImageBitmap(o.blob);
    out.push({ key:o.asset.key, label:o.asset.label, want_w:o.asset.w, want_h:o.asset.h,
               tw:o.tw, th:o.th, aw:bmp.width, ah:bmp.height, bytes:o.blob.size,
               ext:o.ext, mode:o.mode, name:o.name, folder:o.folder,
               src:o.file.name, dir:o.dir, soft:o.soft });
    bmp.close();
  }
  return out;
}
"""

RAW_B64 = """
async () => {
  const out = [];
  for (const o of window.__t.S.outs) {
    const buf = new Uint8Array(await o.blob.arrayBuffer());
    let s = "";
    for (let i = 0; i < buf.length; i += 8192)
      s += String.fromCharCode.apply(null, buf.subarray(i, i + 8192));
    out.push({ name: o.name, b64: btoa(s) });
  }
  return out;
}
"""

ZIP_B64 = """
async () => {
  const files = [];
  const seen = new Set();
  for (const o of window.__t.S.outs) {
    const sub = o.folder + (o.dir ? "/" + o.dir : "");
    let n = sub + "/" + o.name, k = 2;
    while (seen.has(n)) n = sub + "/" + o.name.replace(/(\\.\\w+)$/, "-" + (k++) + "$1");
    seen.add(n);
    files.push({ name:n, data:new Uint8Array(await o.blob.arrayBuffer()) });
  }
  const buf = new Uint8Array(await window.__t.makeZip(files).arrayBuffer());
  let s = "";
  for (let i = 0; i < buf.length; i += 8192)
    s += String.fromCharCode.apply(null, buf.subarray(i, i + 8192));
  return btoa(s);
}
"""

# Every visible run of text, composited against what is actually behind it.
CONTRAST = """
() => {
  const lum = c => { const [r,g,b] = c.map(v => { v/=255;
        return v <= 0.03928 ? v/12.92 : Math.pow((v+0.055)/1.055, 2.4); });
      return 0.2126*r + 0.7152*g + 0.0722*b; };
  const parse = s => { const m = String(s||"").match(/[\d.]+/g); return m && m.length >= 3 ? m.slice(0,4).map(Number) : null; };
  const over = (fg, bg) => { const a = fg.length > 3 ? fg[3] : 1;
      return [0,1,2].map(i => fg[i]*a + bg[i]*(1-a)); };
  const bgOf = node => { let el = node, stack = [];
      while (el && el !== document.documentElement) {
        const c = parse(getComputedStyle(el).backgroundColor);
        if (c && (c.length < 4 || c[3] > 0)) { stack.push(c); if (c.length < 4 || c[3] === 1) break; }
        el = el.parentElement; }
      let base = [10,12,17];
      for (let i = stack.length - 1; i >= 0; i--) base = over(stack[i], base);
      return base; };
  const bad = [], skipped = []; let examined = 0;
  for (const el of document.querySelectorAll("body *")) {
    if (!el.offsetParent && getComputedStyle(el).position !== "fixed") continue;
    const txt = [...el.childNodes].filter(n => n.nodeType === 3 && n.textContent.trim()).map(n => n.textContent.trim()).join(" ");
    if (!txt) continue;
    const cs = getComputedStyle(el);
    if (cs.visibility === "hidden" || +cs.opacity === 0) continue;
    const fgRaw = parse(cs.color);
    if (!fgRaw) { skipped.push(el.tagName + " color=" + cs.color); continue; }
    const fg = over(fgRaw, bgOf(el));
    const bg = bgOf(el);
    const L1 = lum(fg), L2 = lum(bg);
    const ratio = (Math.max(L1,L2) + 0.05) / (Math.min(L1,L2) + 0.05);
    const size = parseFloat(cs.fontSize), weight = +cs.fontWeight || 400;
    const large = size >= 24 || (size >= 18.66 && weight >= 700);
    const need = large ? 3 : 4.5;
    examined++;
    if (ratio < need) bad.push({ txt: txt.slice(0,44), ratio: +ratio.toFixed(2), need, size, tag: el.tagName });
  }
  return { bad, skipped, examined };
}
"""


# A stand-in for a real directory handle.  showDirectoryPicker cannot be driven
# from a test, but everything after it can, and that is where the file writing
# lives.
SAVE_TO_FOLDER = """
async () => {
  const written = {};
  const makeDir = (path) => ({
    kind: "directory", name: path.split("/").pop(),
    async getDirectoryHandle(n, o) { if (!o || !o.create) throw new Error("no create"); return makeDir(path + "/" + n); },
    async getFileHandle(n, o) {
      if (!o || !o.create) throw new Error("no create");
      const full = path + "/" + n;
      return { kind: "file", name: n, async createWritable() {
        return { async write(blob) { written[full] = blob.size; }, async close() {} };
      } };
    }
  });
  const root = makeDir("MyPictures");
  root.name = "MyPictures";
  window.__t.S.dirHandle = root;
  document.querySelector("#saveDir").hidden = false;
  document.querySelector("#saveDir").disabled = false;
  document.querySelector("#saveDir").click();
  for (let i = 0; i < 200; i++) {
    await new Promise(r => setTimeout(r, 25));
    if (Object.keys(written).length === window.__t.S.outs.length) break;
  }
  return { written, status: document.querySelector("#status").textContent };
}
"""

def run():
    make_fixtures()
    payload = []
    for name in ["referrer-analysis.png", "photo.jpg", "brand-logo.png",
                 "already-valid.png", "quang-cao-về.png", "tiny.png"]:
        p = FIX / name
        payload.append({"name": name, "dir": "",
                        "type": "image/png" if name.endswith(".png") else "image/jpeg",
                        "b64": base64.b64encode(p.read_bytes()).decode()})

    errors = []
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        pg = b.new_page(viewport={"width": 1680, "height": 1000})
        pg.on("console", lambda m: errors.append(f"console.{m.type}: {m.text}")
              if m.type == "error" else None)
        pg.on("pageerror", lambda e: errors.append(f"pageerror: {e}"))
        pg.goto(PAGE)
        pg.wait_for_selector("#drop")

        # ---- intake ---------------------------------------------------
        pg.evaluate("() => { window.__t.S.folderName = 'my-creatives'; }")
        got = pg.evaluate(PUT_FILES, payload)
        ok(len(got) == 6, f"6 files should decode, got {len(got)}")
        by = {g["name"]: g for g in got}
        ok(by["referrer-analysis.png"]["w"] == 1122 and by["referrer-analysis.png"]["h"] == 1402,
           "1122x1402 source not read correctly")
        ok(by["referrer-analysis.png"]["verdict"]["ok"] is False,
           "the 1122x1402 portrait should be reported invalid for a responsive display ad")
        ok(by["already-valid.png"]["verdict"]["ok"] is True,
           "a 1200x628 image should be reported already valid")
        ok(by["tiny.png"]["verdict"]["ok"] is False, "a 200x150 image should be reported invalid")

        # Detect must send only the logo file down the logo path.
        groups = pg.evaluate("() => window.__t.S.files.map(f => "
                             "({n:f.name, g:window.__t.groupsFor(f)}))")
        for g in groups:
            want = ["logo"] if "logo" in g["n"] else ["image"]
            ok(g["g"] == want, f'Detect put {g["n"]} in {g["g"]}, expected {want}')

        # ---- the plan is visible BEFORE anything is written ------------
        plan = pg.evaluate("() => window.__t.assignSlots(window.__t.S.files, "
                           "window.__t.SPEC[window.__t.S.camp].assets)"
                           ".map(j => ({name: window.__t.S.files[j.i].name, key: j.a.key, reused: j.reused}))")
        ok(len(plan) == 6, f"6 images in should plan 6 files out, got {len(plan)}")
        byname = {}
        for j in plan:
            byname.setdefault(j["name"], []).append(j["key"])
        ok(byname.get("brand-logo.png") == ["logo_square"],
           f'the logo should fill a logo slot and nothing else, got {byname.get("brand-logo.png")}')
        ok(all("logo" not in k for n, ks in byname.items() if n != "brand-logo.png" for k in ks),
           "a creative was assigned to a logo slot")
        ok({"horizontal", "square"} <= {j["key"] for j in plan},
           f'the required slots are not covered: {sorted({j["key"] for j in plan})}')

        # Coverage must hold even when NOTHING is naturally square: five
        # landscapes still have to yield a square, or the ad cannot post.
        allwide = pg.evaluate("""() => {
          const files = [1,2,3,4,5].map(n => ({name: 'wide' + n + '.png', w: 1600, h: 900}));
          return window.__t.assignSlots(files, window.__t.SPEC.rda.assets)
                   .map(j => ({name: files[j.i].name, key: j.a.key}));
        }""")
        ok({"horizontal", "square"} <= {j["key"] for j in allwide},
           f'five landscapes did not cover the square slot: {sorted({j["key"] for j in allwide})}')
        ok(len(allwide) == 5, f"5 landscapes should still give 5 files, got {len(allwide)}")
        # each creative must land on its NEAREST shape among what it was given
        for j in plan:
            f = by[j["name"]]
            got = next(a for a in SPEC_RDA if a["key"] == j["key"])
            ok(retained(f["w"], f["h"], got["w"], got["h"]) > 0.4,
               f'{j["name"]} ({f["w"]}x{f["h"]}) was sent to {j["key"]}, which wastes most of the frame')

        # ---- run ------------------------------------------------------
        pg.click("#go")
        pg.wait_for_function("() => !window.__t.S.busy && window.__t.S.outs.length > 0",
                             timeout=120000)
        outs = pg.evaluate(READ_OUTS)

        ok(len(outs) == 6, f"6 images in should give 6 files out, got {len(outs)}")
        for o in outs:
            ok(o["aw"] == o["tw"] and o["ah"] == o["th"],
               f'{o["name"]}: asked for {o["tw"]}x{o["th"]}, the actual file is {o["aw"]}x{o["ah"]}')
            ok((o["aw"], o["ah"]) == (o["want_w"], o["want_h"]),
               f'{o["name"]}: {o["aw"]}x{o["ah"]} is not the spec size {o["want_w"]}x{o["want_h"]}')
            ok(o["bytes"] <= 5242880, f'{o["name"]} is {o["bytes"]} bytes, over the 5120 KB ceiling')
            ok(o["mode"] == "pad", f'{o["name"]} used {o["mode"]}, but Fit is the default')

        # THE filenames must survive untouched, extension aside
        got_names = sorted(o["name"] for o in outs)
        want_names = sorted(n.rsplit(".", 1)[0] + ".png" for n in
                            ["referrer-analysis.png", "photo.jpg", "brand-logo.png",
                             "already-valid.png", "quang-cao-về.png", "tiny.png"])
        ok(got_names == want_names, f"filenames changed:\n  got  {got_names}\n  want {want_names}")
        ok(all(o["folder"] == "my-creatives" for o in outs),
           f'output folder should be the source folder name, got {set(o["folder"] for o in outs)}')

        # transparent sides, by default, even from a source with no alpha
        alpha = pg.evaluate("""async () => {
          const o = window.__t.S.outs.find(x => x.file.name === 'photo.jpg');
          const bmp = await createImageBitmap(o.blob);
          const c = document.createElement('canvas');
          c.width = bmp.width; c.height = bmp.height;
          c.getContext('2d').drawImage(bmp, 0, 0);
          const px = c.getContext('2d').getImageData(0, 0, 1, 1).data;
          const mid = c.getContext('2d').getImageData(bmp.width>>1, bmp.height>>1, 1, 1).data;
          return { cornerAlpha: px[3], centreAlpha: mid[3], ext: o.ext };
        }""")
        ok(alpha["ext"] == "png", f'transparent padding needs PNG, got .{alpha["ext"]}')
        ok(alpha["cornerAlpha"] == 0,
           f'the padded corner is not transparent (alpha {alpha["cornerAlpha"]})')
        checker = pg.evaluate("() => getComputedStyle(document.querySelector('.card .ph'))"
                              ".backgroundImage.includes('gradient')")
        ok(checker, "the preview has no checkerboard, so transparent padding reads as black")
        ok(alpha["centreAlpha"] == 255,
           f'the image itself went transparent (alpha {alpha["centreAlpha"]})')

        # ---- no metadata rides along ----------------------------------
        for r in pg.evaluate(RAW_B64):
            raw = base64.b64decode(r["b64"])
            for marker in (b"tEXt", b"iTXt", b"zTXt", b"iCCP", b"eXIf", b"Exif\x00"):
                ok(marker not in raw,
                   f'{r["name"]} carries {marker.decode("latin1")} metadata')

        # ---- the ZIP --------------------------------------------------
        zb = base64.b64decode(pg.evaluate(ZIP_B64))
        zf = zipfile.ZipFile(io.BytesIO(zb))
        ok(zf.testzip() is None, "the ZIP is corrupt")
        ok(len(zf.namelist()) == len(outs), "the ZIP is missing files")
        for info in zf.infolist():
            ok(info.flag_bits & 0x800, f"{info.filename} has no UTF-8 name flag")
            try:
                im = Image.open(io.BytesIO(zf.read(info.filename)))
                want = next(o for o in outs if info.filename.endswith(o["name"]))
                ok(im.size == (want["aw"], want["ah"]),
                   f"{info.filename} unzips at {im.size}, expected {(want['aw'], want['ah'])}")
            except Exception as e:
                ok(False, f"{info.filename} did not unzip: {e}")
        dirs = {n.split("/")[0] for n in zf.namelist()}
        ok(dirs == {"my-creatives"}, f"the ZIP should hold ONE folder named after the source: {dirs}")
        ok(all(n.count("/") == 1 for n in zf.namelist()),
           "the ZIP has sub-folders; it should be one flat folder")
        ok(sorted(n.split("/")[1] for n in zf.namelist()) == got_names,
           "the ZIP renamed the files")
        ok(any("về" in n for n in zf.namelist()),
           "the non-ASCII filename did not survive the ZIP")

        # ---- writing back into the chosen folder ----------------------
        res = pg.evaluate(SAVE_TO_FOLDER)
        w = res["written"]
        ok(len(w) == len(outs), f"saved {len(w)} files to the folder, expected {len(outs)}")
        ok(all(k.startswith("MyPictures/MyPictures/") for k in w),
           f"files were not written into a folder that keeps its name: {list(w)[:3]}")
        ok(all(k.count("/") == 2 for k in w),
           f"the folder write made sub-folders; it should be flat: {list(w)[:3]}")
        ok(sorted(k.split("/")[-1] for k in w) == got_names,
           "the folder write renamed the files")
        ok(all(v > 0 for v in w.values()), "a zero-byte file was written")
        ok("MyPictures/MyPictures" in res["status"],
           f'status line after saving reads "{res["status"]}"')

        # ---- performance max adds the vertical ------------------------
        pg.evaluate("() => [...document.querySelectorAll('#camp button')]"
                    ".find(b => b.textContent.includes('Performance Max')).click()")
        ok(pg.evaluate("() => window.__t.S.outs.length") == 0,
           "switching campaign type left stale results on screen")
        pg.click("#go")
        pg.wait_for_function("() => !window.__t.S.busy && window.__t.S.outs.length > 0",
                             timeout=120000)
        pouts = pg.evaluate(READ_OUTS)
        ok(len(pouts) == 6, f"Performance Max should also give 6 files out, got {len(pouts)}")
        vert = [o for o in pouts if o["key"] == "vertical"]
        ok(vert and all((o["aw"], o["ah"]) == (960, 1200) for o in vert),
           "the Performance Max vertical is missing or is not 960x1200")
        ok({"horizontal", "square", "logo_square"} <= {o["key"] for o in pouts},
           f'Performance Max required slots not covered: {sorted({o["key"] for o in pouts})}')
        ok(all(o["key"] != "vertical_916" for o in pouts),
           "Performance Max produced a 9:16 image, which it has no slot for")

        # ---- demand gen carries both verticals ------------------------
        pg.evaluate("() => [...document.querySelectorAll('#camp button')]"
                    ".find(b => b.textContent.includes('Demand Gen')).click()")
        pg.click("#go")
        pg.wait_for_function("() => !window.__t.S.busy && window.__t.S.outs.length > 0", timeout=120000)
        douts = pg.evaluate(READ_OUTS)
        sizes = {(o["key"], o["aw"], o["ah"]) for o in douts}
        ok(("vertical", 960, 1200) in sizes, "Demand Gen is missing the 4:5 vertical")
        ok(len(douts) == 6, f"Demand Gen should also give 6 files out, got {len(douts)}")

        # ---- a nested drop comes back with the same tree ---------------
        pg.evaluate("() => [...document.querySelectorAll('#camp button')]"
                    ".find(b => b.textContent.includes('Responsive')).click()")
        pg.click("#clear")
        pg.evaluate("() => { window.__t.S.folderName = 'campaign'; }")
        tree = []
        for name, d in [("wide.png", "ad-1"), ("tall.png", "ad-1"),
                        ("hero.png", "ad-2"), ("second.png", "ad-2"),
                        ("brand-logo.png", "brand/logos"), ("top.png", "")]:
            src = {"wide.png": "photo.jpg", "tall.png": "referrer-analysis.png",
                   "hero.png": "photo.jpg", "second.png": "already-valid.png",
                   "brand-logo.png": "brand-logo.png", "top.png": "photo.jpg"}[name]
            tree.append({"name": name, "dir": d,
                         "type": "image/png" if name.endswith(".png") else "image/jpeg",
                         "b64": base64.b64encode((FIX / src).read_bytes()).decode()})
        got = pg.evaluate(PUT_FILES, tree)
        ok([g["dir"] for g in got] == ["ad-1", "ad-1", "ad-2", "ad-2", "brand/logos", ""],
           f'folder paths were lost on intake: {[g["dir"] for g in got]}')
        pg.click("#go")
        pg.wait_for_function("() => !window.__t.S.busy && window.__t.S.outs.length > 0", timeout=180000)
        touts = pg.evaluate(READ_OUTS)
        paths = sorted((o["dir"] + "/" if o["dir"] else "") + o["name"] for o in touts)
        ok(paths == ["ad-1/tall.png", "ad-1/wide.png", "ad-2/hero.png", "ad-2/second.png",
                     "brand/logos/brand-logo.png", "top 1200x1200.png", "top.png"],
           f"the tree was not mirrored: {paths}")

        # each folder covered on its own, which is the whole reason to plan per folder
        for sub in ("ad-1", "ad-2"):
            keys = {o["key"] for o in touts if o["dir"] == sub}
            ok({"horizontal", "square"} <= keys, f"{sub} is not independently covered: {keys}")

        zt = zipfile.ZipFile(io.BytesIO(base64.b64decode(pg.evaluate(ZIP_B64))))
        ok(sorted(zt.namelist()) == ["campaign/" + p for p in paths],
           f"the ZIP did not mirror the tree: {sorted(zt.namelist())}")

        # ---- the 9:16 vertical is off unless asked for -----------------
        ok(all(o["key"] != "vertical" for o in touts),
           "the responsive-display 9:16 vertical was built without being asked for")
        live = pg.evaluate("() => window.__t.liveAssets().map(a => a.key)")
        ok("vertical" not in live, f"9:16 is not off by default: {live}")
        pg.check("#inc916")
        live = pg.evaluate("() => window.__t.liveAssets().map(a => a.key)")
        ok("vertical" in live, f"the 9:16 toggle did not switch it on: {live}")
        pg.uncheck("#inc916")

        # ---- the every-size escape hatch still works ------------------
        pg.evaluate("() => [...document.querySelectorAll('#camp button')]"
                    ".find(b => b.textContent.includes('Responsive')).click()")
        pg.check("#every")
        pg.click("#go")
        pg.wait_for_function("() => !window.__t.S.busy && window.__t.S.outs.length > 0", timeout=180000)
        eouts = pg.evaluate(READ_OUTS)
        want = pg.evaluate("() => window.__t.planFor(window.__t.S.files, "
                           "window.__t.liveAssets(), true).length")
        ok(len(eouts) == want, f"every-size should rebuild {want} files, got {len(eouts)}")
        ok(len({o["name"] for o in eouts}) == len(eouts),
           "every-size produced duplicate filenames, which would overwrite")
        pg.uncheck("#every")

        # ---- contrast + errors ---------------------------------------
        c = pg.evaluate(CONTRAST)
        ok(c["examined"] > 25, f'the contrast walker only examined {c["examined"]} elements')
        ok(not c["skipped"], "contrast walker could not read: " + json.dumps(c["skipped"][:5]))
        ok(not c["bad"], "text below WCAG AA: " + json.dumps(c["bad"][:6]))
        pg.evaluate("() => [...document.querySelectorAll('#camp button')].find(b => b.textContent.includes('Responsive')).click()")
        pg.click("#go")
        pg.wait_for_function("() => !window.__t.S.busy && window.__t.S.outs.length > 0", timeout=180000)
        pg.screenshot(path=str(ROOT / "test" / "panel.png"), full_page=False)
        ok(not errors, "console errors: " + "; ".join(errors[:5]))
        b.close()

    print(f"{checks - len(fails)}/{checks} checks passed")
    if fails:
        print("\nFAILED:")
        for f in fails:
            print(" -", f)
        sys.exit(1)
    print("panel OK")


if __name__ == "__main__":
    run()
