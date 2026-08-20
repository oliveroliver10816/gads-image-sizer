#!/usr/bin/env python3
"""The spec lives in three places.  This is what stops them drifting.

specs.json   - the written record, with the source URLs
gads_resize.py - the bulk CLI
index.html   - the browser panel

A number that is right in one and wrong in another is worse than no tool at
all, because the two halves would disagree about what Google accepts.
"""
import json, subprocess, sys, textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import gads_resize as G

FIELDS = ("key", "group", "label", "ratio", "w", "h", "minW", "minH", "required")
# Slots Google documents but that we do not build unless asked.
OFF = {("rda", "vertical")}
fails = []


def norm(assets):
    return [{k: a[k] for k in FIELDS} for a in assets]


def from_json():
    d = json.loads((ROOT / "specs.json").read_text())
    return d["maxFileBytes"], {k: norm(v["assets"]) for k, v in d["campaigns"].items()}


def from_python():
    return G.MAX_FILE_BYTES, {k: norm(G.assets_for(k, include_all=True)) for k in G.SPEC}


def from_html_raw():
    html = (ROOT / "index.html").read_text()
    start = html.index("const SPEC = {")
    end = html.index("\n};", start) + 3
    src = html[start:end] + "\nconsole.log(JSON.stringify({spec:SPEC}));"
    return json.loads(subprocess.run(["node", "-e", src], capture_output=True,
                                     text=True, check=True).stdout)


def from_html():
    """Pull the SPEC literal out of index.html and let node hand it back as JSON."""
    html = (ROOT / "index.html").read_text()
    start = html.index("const SPEC = {")
    end = html.index("\n};", start) + 3
    literal = html[start:end]
    maxb = html.index("const MAX_BYTES = ")
    maxline = html[maxb:html.index(";", maxb)]
    src = literal + "\n" + maxline + ";\n" + \
        "console.log(JSON.stringify({max:MAX_BYTES,spec:SPEC}));"
    out = subprocess.run(["node", "-e", src], capture_output=True, text=True, check=True)
    d = json.loads(out.stdout)
    return d["max"], {k: norm(v["assets"]) for k, v in d["spec"].items()}


def compare(name_a, a, name_b, b):
    maxa, speca = a
    maxb, specb = b
    if maxa != maxb:
        fails.append(f"{name_a} max file bytes {maxa} != {name_b} {maxb}")
    if set(speca) != set(specb):
        fails.append(f"{name_a} campaigns {sorted(speca)} != {name_b} {sorted(specb)}")
        return
    for camp in speca:
        if speca[camp] != specb[camp]:
            for i, (x, y) in enumerate(zip(speca[camp], specb[camp])):
                if x != y:
                    fails.append(f"{camp}[{i}] {name_a}={x} {name_b}={y}")
            if len(speca[camp]) != len(specb[camp]):
                fails.append(f"{camp}: {name_a} has {len(speca[camp])} assets, "
                             f"{name_b} has {len(specb[camp])}")


def sanity(spec):
    """The numbers must also agree with themselves."""
    _, campaigns = spec
    for camp, assets in campaigns.items():
        for a in assets:
            rw, rh = (float(x) for x in a["ratio"].replace(":", " ").split())
            if abs(a["w"] / a["h"] - rw / rh) > 0.005 * (rw / rh):
                fails.append(f'{camp}/{a["key"]}: {a["w"]}x{a["h"]} is not {a["ratio"]}')
            if abs(a["minW"] / a["minH"] - rw / rh) > 0.02 * (rw / rh):
                fails.append(f'{camp}/{a["key"]}: minimum {a["minW"]}x{a["minH"]} is not {a["ratio"]}')
            if a["minW"] > a["w"] or a["minH"] > a["h"]:
                fails.append(f'{camp}/{a["key"]}: minimum is larger than the recommended size')


def main():
    j, p, h = from_json(), from_python(), from_html()
    compare("specs.json", j, "gads_resize.py", p)
    compare("specs.json", j, "index.html", h)
    sanity(j)

    # The two known-good anchors, spelled out so a silent edit cannot pass.
    rda = dict((a["key"], a) for a in j[1]["rda"])
    if (rda["horizontal"]["w"], rda["horizontal"]["h"]) != (1200, 628):
        fails.append("RDA horizontal is not 1200x628")
    if (rda["vertical"]["w"], rda["vertical"]["h"]) != (900, 1600):
        fails.append("RDA vertical is not 900x1600 (best-practices page answer/9823397)")
    if rda["vertical"]["required"]:
        fails.append("RDA vertical is optional - minimum 0 images")
    dg = dict((a["key"], a) for a in j[1]["demandgen"])
    if (dg["vertical"]["w"], dg["vertical_916"]["w"]) != (960, 1080):
        fails.append("Demand Gen must carry both a 4:5 and a 9:16 vertical")
    if dict((a["key"], a) for a in j[1]["pmax"]).get("vertical", {}).get("ratio") != "4:5":
        fails.append("Performance Max vertical must be 4:5, it has no 9:16 image asset")
    if j[0] != 5242880:
        fails.append("max file size is not 5120 KB")

    # The off-by-default set has to agree in all three places, or the CLI and the
    # panel would build different sets of files from the same spec.
    jd = json.loads((ROOT / "specs.json").read_text())
    json_off = {(c, a["key"]) for c, v in jd["campaigns"].items()
                for a in v["assets"] if a.get("offByDefault")}
    if json_off != OFF:
        fails.append(f"specs.json off-by-default is {sorted(json_off)}, expected {sorted(OFF)}")
    if G.OFF_BY_DEFAULT != OFF:
        fails.append(f"gads_resize.py off-by-default is {sorted(G.OFF_BY_DEFAULT)}")
    html_off = set()
    for c, v in from_html_raw()["spec"].items():
        for a in v["assets"]:
            if a.get("offByDefault"):
                html_off.add((c, a["key"]))
    if html_off != OFF:
        fails.append(f"index.html off-by-default is {sorted(html_off)}, expected {sorted(OFF)}")
    if [a["key"] for a in G.assets_for("rda")] == [a["key"] for a in G.assets_for("rda", True)]:
        fails.append("assets_for() is not actually filtering the off-by-default slot")

    if fails:
        print("SPEC SYNC FAILED")
        for f in fails:
            print(" -", f)
        sys.exit(1)
    n = sum(len(v) for v in j[1].values())
    print(f"spec sync OK - 3 sources, {len(j[1])} campaigns, {n} assets, ratios self-consistent")


if __name__ == "__main__":
    main()
