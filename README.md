# Google Ads Image Sizer

Turn any pile of images into the exact image assets Google Ads Editor accepts — in the browser,
or in bulk from the command line.

- **Panel:** `index.html` — drop images or a whole folder, get every valid size, download one at a
  time or as a ZIP with one folder per asset slot. Runs entirely in the browser; no upload, no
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
  [specs page](https://support.google.com/google-ads/answer/17090561). It is optional either way.
- The responsive-display **square** is 600 × 600 on the specs page and 1200 × 1200 on two others.
  Recommended is not a ceiling, so this writes 1200 × 1200.

Google publishes **no ratio tolerance** anywhere, so always output exact pixel dimensions rather
than something close.

## Command line

```
pip install Pillow
python3 gads_resize.py ./my-images
```

Output lands in `./my-images/google-ready/<asset>_<size>/`, one folder per asset slot, so Editor's
image picker can be pointed straight at the folder it needs.

| Flag | Default | What it does |
|---|---|---|
| `--type rda\|pmax\|demandgen` | `rda` | which campaign's asset list to build |
| `--mode auto\|crop\|pad\|blur` | `auto` | how a shape change is handled |
| `--pad auto\|white\|black\|transparent\|#rrggbb` | `auto` | `auto` samples the image's own edge colour |
| `--format auto\|png\|jpg` | `auto` | `auto` keeps PNG unless it breaks 5120 KB |
| `--only detect\|image\|logo\|all` | `detect` | `detect` sends files named `*logo*` down the logo path |
| `--no-upscale` | off | never enlarge; write the biggest valid size that fits honestly |
| `--recursive` | off | walk subfolders |
| `--out DIR` | `<folder>/google-ready` | somewhere else |
| `--check` | — | report what Editor would say, write nothing |

`--check` first, always:

```
$ python3 gads_resize.py ./creatives --check
FAIL referrer-analysis.png    1122x1402  matches no Responsive Display Ad image slot
OK   hero-wide.png            1200x628   Horizontal
```

## How a shape change is handled

`auto` compares how much of the source survives a crop. Above 62% it crops. Below that, cropping is
destroying the creative rather than reframing it, so it keeps the whole picture and fills the rest —
a blurred blow-up of the image for photographs, a flat colour for logos.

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
