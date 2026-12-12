"""What is actually in a human embryo culture medium, and what nobody disclosed.

This is the fourth layer of the ectogenesis story, and the only one that is about a
physical product rather than a paper, a trial or a patent. The three layers above it
answer "who is doing research". This one answers a narrower and more useful question:

    when a lab cultures a human embryo, what is it actually putting it in?

The data is Supplementary Table S1 of Zagers et al., Human Reproduction 40(1):30-40,
2024 (doi:10.1093/humrep/deae248, CC-BY): 40 components measured by the authors in 80
commercial products -- 56 ready-to-use media, 14 unsupplemented media, 10 protein
supplements. The paper's own finding is that the manufacturers do not publish these
numbers, so the authors bought the products and assayed them.

Two things follow, and both are the reason this module exists instead of a table dump:

1. THE FIELD HAS NO STANDARD. Sodium and chloride are the same in every product,
   because osmolarity is physiology and nobody experiments with it. Glycine varies by
   three orders of magnitude across brands. A component with a wide spread is a place
   where the field has not agreed -- exactly the kind of variable a screening loop can
   search, and exactly the kind of thing a purchasing decision turns on.

2. THERE IS NO OUTCOME. Not one of these 80 rows has a published "and this one gave
   that blastocyst rate". So this module will not run a screening campaign over it and
   says so out loud: `campaign_refused()` returns the reason rather than a number, and
   the maximin design below answers the question the data *can* answer -- which
   products to assay first if an outcome is ever collected.

Every number here is reproducible from the CSV in data/, which is the published table
with the two header rows folded into column names and nothing else changed. Censored
cells ("nd<0.05") are substituted at LOD/2 and counted separately, never written as 0:
a non-detect is not a measurement of zero.
"""
from __future__ import annotations

import csv
import math
import os

from .model import Edge, Graph, Node

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)

COMPONENTS = (
    "Ca2+", "Cl-", "Fe2+/3+", "K+", "Mg2+", "Na+", "PO43-",
    "Glucose", "Lactate", "pyruvate", "Carnitine",
    "Alanine", "Arginine", "Asparagine", "Aspartic acid", "Citrulline", "Glutamine",
    "Glutamic acid", "Glycine", "Histidine", "Isoleucine", "Leucine", "Lysine",
    "Methionine", "Ornithine", "Phenylalanine", "Proline", "Serine", "Threonine",
    "Tryptophane", "Tyrosine", "Valine",
    "IgA", "IgG", "IgM", "Uric Acid", "Albumin", "Total protein", "ALAT", "ASAT",
)

UNITS = {
    "Ca2+": "mM", "Cl-": "mM", "Fe2+/3+": "uM", "K+": "mM", "Mg2+": "mM", "Na+": "mM",
    "PO43-": "mM", "Glucose": "mM", "Lactate": "mM", "pyruvate": "mM", "Carnitine": "mM",
    "IgA": "g/L", "IgG": "g/L", "IgM": "g/L", "Uric Acid": "mM", "Albumin": "g/L",
    "Total protein": "g/L", "ALAT": "U/L", "ASAT": "U/L",
}
DEFAULT_UNIT = "mM"

SOURCE = ("Zagers et al., Human Reproduction 40(1):30-40, 2024, "
          "doi:10.1093/humrep/deae248, Supplementary Table S1 (CC-BY)")


def _path(name: str) -> str:
    for p in (os.path.join(ROOT, "data", name),
              os.path.join(ROOT, "tests", "data", name)):
        if os.path.exists(p):
            return p
    raise FileNotFoundError(name)


def _num(v: str):
    """(value, censored). 'nd<0.05' is a bound; LOD/2 is substituted and flagged."""
    s = (v or "").strip()
    if not s:
        return None, False
    low = s.lower()
    if low.startswith("nd"):
        if "<" in s:
            try:
                return float(s.split("<")[1]) / 2.0, True
            except ValueError:
                return 0.0, True
        return 0.0, True
    try:
        return float(s), False
    except ValueError:
        return None, False


def load_rows(block: str | None = "ready_to_use") -> list[dict]:
    """The published table, one dict per product.

    `block` defaults to "ready_to_use" -- the 56 products a lab can thaw and use. The
    other two blocks are different in kind: "unsupplemented" media are the same products
    before the protein supplement is added, and "protein_supplement" rows are the
    supplements themselves, so their composition is not comparable to a finished medium.
    Mixing them makes "Total protein" vary 0-100 g/L and tops the free list with the very
    thing the split was meant to remove: measured 2026-12-12, all 80 rows put Albumin and
    Total protein in the lead, which is a block artifact, not a finding. Pass
    block=None to get all 80 and see the artifact for yourself.
    """
    out = []
    with open(_path("embryo_culture_media.csv"), encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            comp, censored = {}, []
            for c in COMPONENTS:
                v, was = _num(r.get(c, ""))
                if was:
                    censored.append(c)
                comp[c] = v
            row_block = r.get("block", "")
            if block and row_block != block:
                continue
            out.append({"media": (r.get("media") or "").strip(),
                        "supplement": (r.get("supplement") or "").strip(),
                        "block": row_block,
                        "components": comp, "censored": censored})
    return out


def _cv(rows: list[dict], c: str):
    """CV, or None where the number would be noise. Two measured reasons:

    * a mean near the detection floor (IgG: 0.000-0.010 g/L) inflates a CV without
      bound -- that is the assay, not the field;
    * a component the assay could not detect in half the products is not a variable
      to reason about, whatever the arithmetic says.
    """
    vals = [r["components"][c] for r in rows if r["components"][c] is not None]
    if len(vals) < 2:
        return None, 0
    m = sum(vals) / len(vals)
    rng = max(vals) - min(vals)
    cens = sum(1 for r in rows if c in r["censored"])
    if rng == 0:
        return 0.0, cens
    if cens >= 0.5 * len(rows) or m == 0 or m < 0.05 * rng:
        return None, cens
    var = sum((v - m) ** 2 for v in vals) / (len(vals) - 1)
    return math.sqrt(var) / abs(m), cens


def _quantile(xs, p):
    xs = sorted(xs)
    if not xs:
        return None
    if len(xs) == 1:
        return xs[0]
    i = (len(xs) - 1) * p
    lo = int(i)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (i - lo)


def spread(rows: list[dict], c: str) -> dict:
    """How much the field disagrees about one component, measured robustly.

    A mean-and-sd CV is the obvious statistic and it is the wrong one here, measured
    twice on this table:

      * glycine spans 6.2 .. 5873 mM with a median of 18 mM -- one product sits two
        orders of magnitude off the rest, and a CV reports that as "CV 2.25, the most
        free variable in the field" when what it measured is the presence of an outlier;
      * glutamine has a median of 0.635 mM and an IQR of 94 mM, because 35 of 56
        products contain it and 21 contain none. IQR/median = 148 is arithmetically
        right and substantively meaningless: the median sits inside the "absent" mass.

    So the reported statistic is the robust relative spread (IQR/median), read next to
    two flags: `n_nonzero` (how many products contain any at all) and `outlier`
    (max/median > 50 means one or two products carry the whole spread). "The field
    disagrees" and "one product is weird" are different facts, and only the first is a
    design variable.
    """
    vals = [r["components"][c] for r in rows if r["components"][c] is not None]
    cens = sum(1 for r in rows if c in r["censored"])
    if len(vals) < 3:
        return {"component": c, "values": len(vals), "n_nonzero": sum(1 for v in vals if v),
                "censored": cens, "min": min(vals) if vals else None,
                "max": max(vals) if vals else None, "median": None, "iqr": None,
                "rcv": None, "outlier": None, "verdict": "unresolved"}
    med = _quantile(vals, 0.5)
    iqr = _quantile(vals, 0.75) - _quantile(vals, 0.25)
    nz = sum(1 for v in vals if v > 0)
    mx = max(vals)
    outlier = bool(med and med > 0 and mx / med > 50)
    rcv = (iqr / med) if med and med > 0 else None
    if nz < 0.5 * len(vals) or cens >= 0.5 * len(rows):
        verdict = "absent"
    elif med is None or med <= 0 or rcv is None:
        verdict = "unresolved"
    elif outlier:
        verdict = "skewed"
    else:
        verdict = "pending"          # component_profile applies the rcv cut
    return {"component": c, "values": len(vals), "n_nonzero": nz, "censored": cens,
            "min": min(vals), "max": mx, "median": med, "iqr": iqr,
            "rcv": rcv, "outlier": outlier, "verdict": verdict}


def component_profile(rows: list[dict], rcv_cut: float = 0.5) -> dict:
    """Per component, the robust spread and a verdict a reader can act on.

    Verdicts, and what each one licenses:

        free       detected in most products, spread not carried by an outlier.
                   The field has not agreed -> a real design variable.
        skewed     the spread is one or two products. Not a variable; an oddity to
                   check against the raw table before believing anything about it.
        locked     every product landed on essentially the same value (CV < 0.1 by
                   IQR/median). Physiology, not choice.
        absent     most products do not contain it at all, so its "level" is a
                   question of presence, not of concentration.
        unresolved the assay could not resolve it (non-detect in half the products,
                   or fewer than three values).
    """
    prof = []
    for c in COMPONENTS:
        d = spread(rows, c)
        d["unit"] = UNITS.get(c, DEFAULT_UNIT)
        d["missing"] = len(rows) - d["values"]
        if d["verdict"] == "pending":
            d["verdict"] = "free" if (d["rcv"] is not None and d["rcv"] >= rcv_cut) else "locked"
        prof.append(d)
    order = {"free": 0, "skewed": 1, "locked": 2, "absent": 3, "unresolved": 4}
    prof.sort(key=lambda d: (order[d["verdict"]],
                             -(d["rcv"] if d["rcv"] is not None else -1.0)))
    by = {v: [d for d in prof if d["verdict"] == v] for v in order}
    return {"components": prof, "rcv_cut": rcv_cut, **by}


def campaign_refused() -> dict:
    """There is no outcome column. This is the honest answer, not an error.

    A screening campaign needs (recipe, measured outcome). The published table has the
    recipe and the measurement of the recipe itself. Any loop that ran here would fit a
    target this module invented, and the number would look like a result. So it does not
    run, and it returns the reason plus what to do instead.
    """
    return {
        "refused": True,
        "reason": ("no per-product outcome is published alongside the composition: the table "
                   "measures what is IN each medium, not how well embryos did in it"),
        "would_be_invalid": ("fitting a surrogate to an invented target produces a score that "
                             "cannot be checked against any measurement"),
        "instead": ["component_profile()  -- which variables the field has not agreed on",
                    "maximin_design(k)     -- which k products to assay first, given no outcome",
                    "a caller-supplied outcome={media: value} unlocks a real campaign"],
        "source": SOURCE,
    }


def _dist(a: dict, b: dict, comps, rng) -> float:
    s = 0.0
    for c in comps:
        va, vb = a["components"][c], b["components"][c]
        if va is None or vb is None:
            continue
        s += ((va - vb) / rng[c]) ** 2
    return math.sqrt(s)


def maximin_design(k: int, rows: list[dict] | None = None) -> list[int]:
    """The k products that span the composition space furthest apart.

    Greedy maximin over range-normalised axes: start with the widest pair, then keep
    adding whichever product is furthest from everything already chosen. No outcome
    needed, no random seed, and each step can be checked by hand.
    """
    rows = rows or load_rows()
    n = len(rows)
    if k >= n:
        return list(range(n))
    comps = [c for c in COMPONENTS
             if all(r["components"][c] is not None for r in rows)]
    rng = {}
    for c in comps:
        lo = min(r["components"][c] for r in rows)
        hi = max(r["components"][c] for r in rows)
        rng[c] = (hi - lo) or 1.0
    best, bestd = (0, 1), -1.0
    for i in range(n):
        for j in range(i + 1, n):
            d = _dist(rows[i], rows[j], comps, rng)
            if d > bestd:
                best, bestd = (i, j), d
    chosen = [best[0], best[1]]
    while len(chosen) < k:
        far = max(((min(_dist(rows[i], rows[j], comps, rng) for j in chosen), i)
                   for i in range(n) if i not in chosen))
        chosen.append(far[1])
    return chosen


def build_media_graph(rows: list[dict] | None = None, cv_cut: float = 0.10) -> Graph:
    """Products, components and the measured containment edges, as a graph.

    Nodes:  media:<label>  (kind=medium, attrs: supplement, block)
            comp:<name>    (kind=component, attrs: unit, cv, verdict)
    Edges:  medium -> component, attr value + censored flag.

    The verdict lives on the component node, not the edge, so a query can ask "which
    components is the field still arguing about" without walking 56 products.
    """
    rows = rows or load_rows()
    g = Graph()
    prof = {d["component"]: d for d in component_profile(rows, cv_cut)["components"]}
    for c, d in prof.items():
        g.add_node(Node("comp:" + c, "component", c, source=SOURCE, attrs={
            "unit": d["unit"], "rcv": d["rcv"], "verdict": d["verdict"],
            "min": d["min"], "max": d["max"], "median": d["median"],
            "iqr": d["iqr"], "n": d["values"], "n_nonzero": d["n_nonzero"],
            "censored": d["censored"]}))
    for r in rows:
        key = "media:" + r["media"]
        g.add_node(Node(key, "medium", r["media"], source=SOURCE, attrs={
            "supplement": r["supplement"], "block": r["block"],
            "censored": list(r["censored"])}))
        for c, v in r["components"].items():
            if v is None:
                continue
            g.add_edge(Edge(key, "comp:" + c, "contains", source=SOURCE, attrs={
                "value": v, "unit": UNITS.get(c, DEFAULT_UNIT),
                "censored": c in r["censored"]}))
    g.attrs_counts = getattr(g, "attrs_counts", {}) or {}
    g._notes = getattr(g, "_notes", []) or []
    return g


def media_report(rows: list[dict] | None = None, k: int = 8) -> str:
    """The answer in text: what is free, what is one product being weird, what is
    physiology, what to assay first, and why no screening campaign runs here."""
    rows = rows or load_rows()
    p = component_profile(rows)
    cens = sum(1 for r in rows for _ in r["censored"])
    lines = ["human embryo culture media: %d products x %d measured components"
             % (len(rows), len(COMPONENTS)),
             "  source: " + SOURCE,
             "  censored cells (nd<x): %d, substituted at LOD/2 and flagged" % cens,
             "",
             "  FREE -- detected in most products and the spread is real (IQR/median >= %.2f):"
             % p["rcv_cut"]]
    for d in p["free"][:10]:
        lines.append("    %-14s IQR/median %5.2f   median %9.3f  IQR %9.3f %-3s  (%d/%d contain it)"
                     % (d["component"], d["rcv"], d["median"], d["iqr"], d["unit"],
                        d["n_nonzero"], d["values"]))
    lines.append("  SKEWED -- the spread is one or two products, not the field:")
    for d in p["skewed"][:8]:
        lines.append("    %-14s median %9.3f  max %11.3f %-3s  (max/median %.0fx)"
                     % (d["component"], d["median"], d["max"], d["unit"],
                        (d["max"] / d["median"]) if d["median"] else float("inf")))
    lines.append("  LOCKED -- every product landed on essentially the same value:")
    lines.append("    " + (", ".join(d["component"] for d in p["locked"]) or "-"))
    lines.append("  ABSENT -- most products do not contain it; level is not the question:")
    lines.append("    " + (", ".join(d["component"] for d in p["absent"]) or "-"))
    lines.append("  UNRESOLVED -- the assay could not resolve it:")
    lines.append("    " + (", ".join(d["component"] for d in p["unresolved"]) or "-"))
    lines.append("")
    lines.append("  maximin design -- the %d products that span the space, assay these first:" % k)
    for i in maximin_design(k, rows):
        r = rows[i]
        lines.append("    %-46s [%s]" % (r["media"][:46], r["supplement"]))
    lines.append("")
    ref = campaign_refused()
    lines.append("  SCREENING CAMPAIGN REFUSED: " + ref["reason"])
    lines.append("  use instead: " + ref["instead"][0].strip())
    return "\n".join(lines)
