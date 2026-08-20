#!/usr/bin/env python3
"""QA on the reference page: contrast, overflow, dead links, console errors."""
import os, re, sys
from pathlib import Path
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parent.parent
fails, checks = [], 0
def ok(c, m):
    global checks; checks += 1
    if not c: fails.append(m)

# Import it, do not scrape it out of the source: reading the file as text hands
# JS the *escaped* source of the regex, and the walker then silently matches
# nothing and reports a clean bill of health on every page.
sys.path.insert(0, str(ROOT / "test"))
from test_panel import CONTRAST

with sync_playwright() as pw:
    b = pw.chromium.launch()
    errors = []
    for page_name in ["specs.html", "index.html"]:
        pg = b.new_page(viewport={"width": 1680, "height": 1000})
        pg.on("console", lambda m: errors.append(f"{m.type}: {m.text}") if m.type == "error" else None)
        pg.on("pageerror", lambda e: errors.append(str(e)))
        pg.goto(os.environ.get("SIZER_BASE", "file://" + str(ROOT) + "/") + page_name)
        pg.wait_for_load_state("networkidle")
        c = pg.evaluate(CONTRAST)
        ok(c["examined"] > 25, f'{page_name}: contrast walker examined only {c["examined"]} elements')
        ok(not c["skipped"], f'{page_name}: walker could not read {c["skipped"][:5]}')
        ok(not c["bad"], f'{page_name} text below WCAG AA: {c["bad"][:5]}')
        ovf = pg.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
        ok(ovf <= 0, f"{page_name} scrolls horizontally by {ovf}px at 1680 wide")
        for w in (1280, 900):
            pg.set_viewport_size({"width": w, "height": 900})
            ovf = pg.evaluate("() => document.documentElement.scrollWidth - document.documentElement.clientWidth")
            ok(ovf <= 1, f"{page_name} scrolls horizontally by {ovf}px at {w} wide")
        pg.set_viewport_size({"width": 1680, "height": 1000})
        # internal links must resolve to a file that exists
        for href in pg.eval_on_selector_all("a[href]", "els => els.map(e => e.getAttribute('href'))"):
            if href.startswith("http") or href.startswith("#"): continue
            if os.environ.get("SIZER_BASE", "").startswith("http"):
                st = pg.request.get(os.environ["SIZER_BASE"] + href).status
                ok(st == 200, f"{page_name} links to {href} which returns {st}")
            else:
                ok((ROOT / href).exists(), f"{page_name} links to missing {href}")
        pg.screenshot(path=str(ROOT / "test" / page_name.replace(".html", "-full.png")), full_page=True)
        pg.close()
    ok(not errors, "console errors: " + "; ".join(errors[:5]))
    b.close()

# every external source link must be one we actually fetched
html = (ROOT / "specs.html").read_text()
ids = set(re.findall(r'support\.google\.com/google-ads/answer/(\d+)', html))
known = {"17090561", "7005917", "17091269", "17091672", "9823397", "17140672"}
ok(ids == known, f"specs.html cites {sorted(ids)}, expected {sorted(known)}")

# the corrected verdict must not regress to the old, wrong one
ok("invented" not in html.lower(), "specs.html still calls the 9:16 row invented")
ok("900 × 1600" in html and "600 × 1067" in html, "specs.html lost the RDA 9:16 numbers")
ok("1080 × 1920" in html, "specs.html lost the Demand Gen 9:16 recommended size")

print(f"{checks - len(fails)}/{checks} checks passed")
if fails:
    print("\nFAILED:")
    for f in fails: print(" -", f)
    sys.exit(1)
print("pages OK")
