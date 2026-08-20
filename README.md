# Google Ads Image Sizer

Turn any pile of images into the exact image assets Google Ads Editor accepts — in the browser,
or in bulk from the command line.

- **Panel:** `index.html` — drop 5–6 creatives or a whole folder and get them back at the Google
  size each one fits best, with your filenames and folder name intact. Download individually, as a
  ZIP, or straight back into the folder you picked. Runs entirely in the browser; no upload, no
  server, no build step. Works offline from a saved file.
- **CLI:** `gads_resize.py` — same logic for a folder of hundreds.
- **Reference:** `specs.html` — the exact sizes, quoted from Google, plus why Editor posts a
  campaign and an ad group and then no ads.

## The sizes

Every number here was read from Google Ads Help on 20 August 2026 and is stored once in
`specs.json`.

| Campaign | Asset | Ratio | Recommended | Minimum | Required |
|---|---|---|---|---|---|
| **Responsive Display** | Horizontal image | 1.91:1 | 1200 × 628 | 600 × 314 | yes |
| | Square image | 1:1 | 1200 × 1200 | 300 × 300 | yes |
| | Vertical image | 9:16 | 900 × 1600 | 600 × 1067 | no |
| | Square logo | 1:1 | 1200 × 1200 | 128 × 128 | no |
| | Horizontal logo | 4:1 | 1200 × 300 | 512 × 128 | no |
| **Performance Max** | Horizontal image | 1.91:1 | 1200 × 628 | 600 × 314 | yes |
| | Square image | 1:1 | 1200 × 1200 | 300 × 300 | yes |
| | Vertical image | 4:5 | 960 × 1200 | 480 × 600 | no |
| | Square logo | 1:1 | 1200 × 1200 | 128 × 128 | yes |
| | Horizontal logo | 4:1 | 1200 × 300 | 512 × 128 | no |
| **Demand Gen** | Horizontal image | 1.91:1 | 1200 × 628 | 600 × 314 | yes |
| | Square image | 1:1 | 1200 × 1200 | 300 × 300 | yes |
| | Vertical image | 4:5 | 960 × 1200 | 480 × 600 | no |
| | Vertical image (Shorts) | 9:16 | 1080 × 1920 | 600 × 1067 | no |
| | Square logo | 1:1 | 1200 × 1200 | 144 × 144 | yes |

Max file size **5120 KB**; upload **.jpg or .png**.

**"Vertical" is a different ratio in every campaign type.** Responsive display means **9:16**,
Performance Max means **4:5**, Demand Gen takes **both**. A vertical asset built for one is the
wrong file for another — feed a 4:5 image to a responsive display ad and you get
*"Invalid Image. To post, use a different image."*, and the ad fails to post while the campaign and
ad group go up without it.

Two places where Google contradicts itself, both handled here:

- The responsive-display **vertical** is listed on the
  [best-practices page](https://support.google.com/google-ads/answer/9823397) (9:16, 900 × 1600,
  minimum 0 images) and is **absent** from the
  [specs page](https://support.google.com/google-ads/answer/17090561).
  **Editor sides with the specs page** — a 900 × 1600 file uploaded to a responsive display ad on
  2026-08-20 came back with *"Your image dimensions appear to violate Google Ads Editorial
  Guidelines"*. The slot is therefore **off by default**; `--include-916` turns it back on.
- The responsive-display **square** is 600 × 600 on the specs page and 1200 × 1200 on two others.
  Recommended is not a ceiling, so this writes 1200 × 1200.

Google publishes **no ratio tolerance** anywhere, so always output exact pixel dimensions rather
than something close.

## What it does with a set of images

**One image in, one image out.** Each creative is converted to the single Google size it fits
closest, so nothing is duplicated across three folders. Across the set every slot gets filled —
required slots get first pick, so the ad always has its 1.91:1 and its 1:1 even when none of your
images is naturally square.

- **Filenames are kept exactly.** A size is appended only when one image has to fill two slots
  (which happens if you hand it fewer images than Google requires), because otherwise two files
  would overwrite each other. The extension becomes `.png` when the output carries transparency.
- **The folder tree comes back exactly as it went in.** Drop 20 folders and you get 20 folders back,
  same names, same nesting, each file where it started. Loose files stay at the top level.
- **Each folder is planned on its own**, because each one is its own ad. Pooling them would let one
  folder's square stand in for another's, and the second ad would go up without one.
- **Sides are transparent by default** — the image is scaled to fit and the leftover space is left
  clear. Nothing is cropped, nothing is boxed in.
- **No metadata is written.** No EXIF, no ICC profile, no PNG text chunks, no dpi — proved by a test
  that feeds in a file stuffed with all of it and reads the output back.
- An **optional** slot is skipped rather than filled past Google's own *"Blank space shouldn't take
  up more than 80% of the image"* line. Required slots are always filled, with a warning if they end
  up mostly empty.

`--every-size` restores the old behaviour: every size from every image.

## Command line

```
pip install Pillow
python3 gads_resize.py ./my-ads
```

Output lands in `./my-ads/my-ads/`, mirroring whatever tree you handed it, with your own filenames.
Subfolders are always walked.

| Flag | Default | What it does |
|---|---|---|
| `--type rda\|pmax\|demandgen` | `rda` | which campaign's asset list to fill |
| `--mode fit\|crop\|blur\|auto` | `fit` | `fit` scales the whole image in and pads the rest |
| `--pad transparent\|auto\|white\|black\|#rrggbb` | `transparent` | `auto` samples the image's own edge colour |
| `--format auto\|png\|jpg` | `auto` | `auto` writes PNG, which transparency needs |
| `--only detect\|image\|logo\|all` | `detect` | `detect` sends files named `*logo*` to the logo slots |
| `--include-916` | off | also build the responsive-display 9:16 vertical (see below) |
| `--every-size` | off | every size from every image, size appended to each name |
| `--no-upscale` | off | never enlarge; write the biggest valid size that fits honestly |
| `--out DIR` | `<folder>/<folder name>` | somewhere else |
| `--check` | — | report what Editor would say, write nothing |

`--check` first, always:

```
$ python3 gads_resize.py ./my-ads --check
FAIL hero.png     1122x1402  matches no Responsive Display Ad image slot
OK   promo.png    1200x628   Horizontal
```

A run reads like this — each image sorted into the size that suits it:

```
$ python3 gads_resize.py ./my-ads
brand-logo.png   -> Square logo   1200x1200 pad   83 KB  brand-logo.png
hero.png         -> Square        1200x1200 pad    8 KB  hero.png
promo.jpg        -> Horizontal    1200x628  pad    4 KB  promo.png
proof.png        -> Vertical       900x1600 pad    7 KB  proof.png
trust.png        -> Horizontal    1200x628  pad    4 KB  trust.png
```

## How a shape change is handled

`fit`, the default, scales the whole image down to fit and leaves the rest transparent. Nothing is
cropped and nothing is stretched.

`auto` compares how much of the source survives a crop: above 62% it crops, below that it keeps the
whole picture on a blurred blow-up of itself. `crop` and `blur` force either one, and per-image
overrides sit on each result card in the panel.

Google's own guidance says *"Blank space shouldn't take up more than 80% of the image"*, so both
tools report the padding percentage whenever flat colour takes over a frame.

Nothing is ever stretched. Output is always the exact pixel dimensions in the table above.

## Tests

```
python3 test/test_spec_sync.py    # the spec is identical in all three places
python3 test/test_resize.py       # CLI, checked by reading the files it wrote
python3 test/test_panel.py        # real browser, decodes every image it produces
python3 test/test_specs_page.py   # contrast, overflow, dead links, console errors
```

The spec lives in `specs.json`, `gads_resize.py` and `index.html`. `test_spec_sync.py` fails if any
of the three drifts — a number that is right in one and wrong in another is worse than no tool,
because the two halves would disagree about what Google accepts.
