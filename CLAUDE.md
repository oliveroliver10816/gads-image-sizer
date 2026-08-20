# gads-image-sizer — Google Ads image assets, in bulk

**Status: BUILT + LIVE 2026-08-20.** Nothing uploaded to any ad account, $0 spent.

**LIVE:** https://oliveroliver10816.github.io/gads-image-sizer/
**Reference page:** https://oliveroliver10816.github.io/gads-image-sizer/specs.html
**Repo:** oliveroliver10816/gads-image-sizer (public, Pages from `main` root)

## Why it exists

Bob's Google Ads Editor posted a campaign and an ad group and **zero ads**. Screenshot
(`prnt.sc/RvqsYg_iUrlN`) shows `referrer-analysis.png`, **1122 × 1402**, refused with
*"Invalid Image. To post, use a different image."* plus a yellow *"your image dimensions appear to
violate Google Ads Editorial Guidelines"*.

⭐ **Diagnosis: 1122 × 1402 is exactly 4:5, and a responsive display ad has NO vertical image
slot** — only 1.91:1 and 1:1 (plus 1:1 and 4:1 logos). The image asset is required, so the ad
could not post; the campaign and ad group had no fault of their own and went up alone. The same
file would be **valid untouched** as a Performance Max / Demand Gen vertical asset.

⚠️ **The ChatGPT table he was working from has one invented row:** *"Vertical image 9:16
900 × 1600, min 600 × 1067"*. **No Google Ads campaign type takes a 9:16 image asset** — 9:16 is a
*video* ratio. The vertical *image* is **4:5 at 960 × 1200**, min 480 × 600. The other four rows
of his table are correct.

## The verified spec (fetched 2026-08-20, verbatim)

`specs.json` holds it, with the source URLs. Max file **5120 KB**, **.jpg / .png only**, all three.

- **RDA** (`answer/17090561`): Horizontal 1.91:1 1200×628 (min 600×314) REQ · Square 1:1 1200×1200
  (min 300×300) REQ · Square logo 1:1 1200×1200 (min 128×128) · Horizontal logo 4:1 1200×300
  (min 512×128). **No vertical.**
- **PMax** (`answer/17091269`): adds Vertical 4:5 960×1200 (min 480×600); square logo REQUIRED.
- **Demand Gen** (`answer/17091672`): same as PMax minus the 4:1 logo; ⚠️ **square logo minimum is
  144×144, not 128×128.**

⚠️ **Google's own docs contradict each other on the RDA square**: `answer/17090561` recommends
**600 × 600**, while `answer/7005917` and the master specs page say **1200 × 1200**. Recommended is
not a ceiling, so we write 1200 × 1200, which satisfies both. Recorded on the page.

## What was built

- **`index.html`** — the panel. One self-contained file, no server, no build, works offline.
  Drop files or a folder → per-file verdict ("already valid · Horizontal" / "matches no … slot") →
  Resize everything → per-image download or a ZIP with **one folder per asset slot** (which is what
  Editor's picker wants). Campaign-type switch, four fit modes, padding colour, format, no-upscale.
  Per-card crop/pad/blur override so a bad crop is one click to fix.
- **`gads_resize.py`** — same logic for a folder. `--check` reports what Editor would say and
  writes nothing. Output to `<folder>/google-ready/<asset>_<size>/`.
- **`specs.html`** — the diagnosis, the three spec tables with source links, the corrected ChatGPT
  row, the creative-policy quotes, and how to prompt an image model so the output is resizable.

## Decisions worth keeping

- ⭐ **`auto` fit uses a 62% retention floor.** Above it, crop. Below it, cropping is destroying the
  creative rather than reframing it, so keep the whole picture: **blurred blow-up bed** for images,
  **flat pad** for logos (a logo must sit on a clean field). His 1122×1402 → 1.91:1 retains 41.9%,
  so it never crops.
- ⭐ **Google's own line: *"Blank space shouldn't take up more than 80% of the image."*** Both tools
  report the padding percentage when flat colour takes over a frame. A square logo padded to 4:1 is
  **75% blank** — which is the real reason to skip the 4:1 logo unless you have a wide lockup.
- ⭐ **PNG by default, not JPEG.** These are text-heavy graphics; JPEG rings on type. Falls back to
  JPEG only when PNG breaks 5120 KB. (The opposite of `ad-generator`, which is photographic.)
- **Never stretch.** Output is always exact spec pixels.
- **EXIF orientation is applied on read** (`exif_transpose` / `imageOrientation:"from-image"`), or a
  phone photo is not the size it claims.

## Traps hit and fixed (do not regress)

- 🛑 **The contrast walker in `test_specs_page.py` was scraping the JS out of `test_panel.py` as
  TEXT**, which handed the browser the *escaped* source of `/[\d.]+/g`. It matched nothing, skipped
  every element, and reported a clean bill of health. It now **imports** the constant, and asserts
  `examined > 25` and `skipped == []` so a silent no-op cannot pass again.
- ⚠️ **ZIP needs general-purpose bit 11 (0x0800) set** for UTF-8 filenames. Bob's own folder is
  Vietnamese (`17/8 - 6 . về`); without the flag Windows mangles the names and Python's `zipfile`
  refuses the entry outright. A fixture with a non-ASCII name is in the browser test.
- ⚠️ **`--check` and the resize run must skip the output folder**, or a `--recursive` rerun eats its
  own output. Tested.
- ⚠️ Two test expectations of mine were wrong and the code was right: a 600×600 logo IS a valid
  square asset (min 300×300), and under `auto` a 1.91:1 source into the 1:1 slot lands on a blurred
  bed at **scale 1.0**, so `--no-upscale` correctly leaves it at 1200×1200. Crop is the mode that
  would enlarge it.

## Creative policy that applies to that specific image (verbatim, verified)

His creative has a drawn **LEARN MORE** button, an arrow icon, three headlines and the logo painted
on. None of it blocked the upload — the dimension did — but it is all named:

- *"Don't add buttons to your image as they aren't a clickable element."* (`answer/9823397`)
- *"Non-functional elements that resemble buttons… Misleading icons or arrows that imply a function
  the ad doesn't perform."* (`adspolicy/answer/6020955`, Misleading ad design)
- *"Avoid inserting text on top of an image."* / *"Don't overlay a logo on top of an image."*
  (`answer/9823397`)

See memory [[google-ads-image-creative-rules]] — the button ruling was already established there on
2026-08-06 and is re-confirmed here against the live page.

## Tests

`test_spec_sync.py` (3-way spec identity + ratio self-consistency) · `test_resize.py` 65 checks ·
`test_panel.py` 101 checks in a real browser, decoding every produced image and unzipping the ZIP ·
`test_specs_page.py` 16 checks (contrast, overflow at 3 widths, dead links, console errors).
**All four green.** Every one was proved to fail by deliberately breaking the thing it guards.

## Open

- Nothing is pending on us. Bob's next step is to re-post the ad with the resized images, or move
  that creative to a campaign type that has a vertical slot.
- Not built: focal-point / face-aware cropping. Centre crop plus the per-card override covers it for
  now; a saliency pass is the obvious next feature if he asks.
