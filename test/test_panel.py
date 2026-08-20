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
  await window.__t.addFiles(files);
  return window.__t.S.files.map(f => ({ name: f.name, w: f.w, h: f.h,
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
               src:o.file.name, soft:o.soft });
    bmp.close();
  }
  return out;
}
"""

ZIP_B64 = """
async () => {
  const files = [];
  const seen = new Set();
  for (const o of window.__t.S.outs) {
    let n = o.folder + "/" + o.name, k = 2;
    while (seen.has(n)) n = o.folder + "/" + o.name.replace(/(\\.\\w+)$/, "-" + (k++) + "$1");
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
        payload.append({"name": name,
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

        # ---- run ------------------------------------------------------
        pg.click("#go")
        pg.wait_for_function("() => !window.__t.S.busy && window.__t.S.outs.length > 0",
                             timeout=120000)
        outs = pg.evaluate(READ_OUTS)

        # 5 image files x 3 RDA image assets + 1 logo x 2 RDA logo assets
        ok(len(outs) == 17, f"responsive display should produce 17 files, got {len(outs)}")
        for o in outs:
            ok(o["aw"] == o["tw"] and o["ah"] == o["th"],
               f'{o["name"]}: asked for {o["tw"]}x{o["th"]}, the actual file is {o["aw"]}x{o["ah"]}')
            ok((o["aw"], o["ah"]) == (o["want_w"], o["want_h"]),
               f'{o["name"]}: {o["aw"]}x{o["ah"]} is not the spec size {o["want_w"]}x{o["want_h"]}')
            ok(o["bytes"] <= 5242880, f'{o["name"]} is {o["bytes"]} bytes, over the 5120 KB ceiling')
            ok(o["ext"] in ("png", "jpg"), f'{o["name"]} is a .{o["ext"]}, Google takes jpg and png only')
        made = {(o["src"], o["key"]) for o in outs}
        ok(("brand-logo.png", "logo_horizontal") in made, "no 4:1 logo was made from brand-logo.png")
        ok(("brand-logo.png", "horizontal") not in made,
           "brand-logo.png should not have produced an image asset under Detect")
        rverts = [o for o in outs if o["key"] == "vertical"]
        ok(len(rverts) == 5 and all((o["aw"], o["ah"]) == (900, 1600) for o in rverts),
           "the responsive-display 9:16 vertical (900x1600) was not produced for every image")
        blank = pg.evaluate("() => [window.__t.blankFraction(1122,1402,1200,628,'pad'),"
                            "window.__t.blankFraction(1122,1402,1200,628,'blur'),"
                            "window.__t.blankFraction(600,600,1200,300,'pad')]")
        ok([round(b, 2) for b in blank] == [0.58, 0, 0.75],
           f"blank-space maths disagrees with the CLI: {blank}")

        soft = [o for o in outs if o["src"] == "tiny.png" and o["soft"]]
        ok(len(soft) == 3, f"tiny.png should be flagged soft on all three assets, got {len(soft)}")

        # the portrait creative must not be silently cropped to a letterbox
        horiz = next(o for o in outs if o["src"] == "referrer-analysis.png" and o["key"] == "horizontal")
        ok(horiz["mode"] == "blur",
           f'a 0.80:1 source into 1.91:1 should not crop; Auto chose {horiz["mode"]}')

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
        ok(any("logo_horizontal_1200x300/" in n for n in zf.namelist()),
           "the ZIP has no folder per asset slot")
        ok(any("về" in n for n in zf.namelist()),
           "the non-ASCII filename did not survive the ZIP")

        # ---- writing back into the chosen folder ----------------------
        res = pg.evaluate(SAVE_TO_FOLDER)
        w = res["written"]
        ok(len(w) == len(outs), f"saved {len(w)} files to the folder, expected {len(outs)}")
        ok(all(k.startswith("MyPictures/google-ready/") for k in w),
           f"files were not written into <folder>/google-ready/: {list(w)[:3]}")
        ok(any("/google-ready/logo_horizontal_1200x300/" in k for k in w),
           "the folder write did not create one subfolder per asset slot")
        ok(all(v > 0 for v in w.values()), "a zero-byte file was written")
        ok("google-ready" in res["status"], f'status line after saving reads "{res["status"]}"')

        # ---- performance max adds the vertical ------------------------
        pg.evaluate("() => [...document.querySelectorAll('#camp button')]"
                    ".find(b => b.textContent.includes('Performance Max')).click()")
        ok(pg.evaluate("() => window.__t.S.outs.length") == 0,
           "switching campaign type left stale results on screen")
        pg.click("#go")
        pg.wait_for_function("() => !window.__t.S.busy && window.__t.S.outs.length > 0",
                             timeout=120000)
        pouts = pg.evaluate(READ_OUTS)
        vert = [o for o in pouts if o["key"] == "vertical"]
        ok(len(vert) == 5, f"Performance Max should make 5 vertical images, got {len(vert)}")
        ok(all((o["aw"], o["ah"]) == (960, 1200) for o in vert),
           "a Performance Max vertical is not 960x1200")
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
        ok(("vertical_916", 1080, 1920) in sizes, "Demand Gen is missing the 9:16 Shorts vertical")

        # ---- contrast + errors ---------------------------------------
        c = pg.evaluate(CONTRAST)
        ok(c["examined"] > 25, f'the contrast walker only examined {c["examined"]} elements')
        ok(not c["skipped"], "contrast walker could not read: " + json.dumps(c["skipped"][:5]))
        ok(not c["bad"], "text below WCAG AA: " + json.dumps(c["bad"][:6]))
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
