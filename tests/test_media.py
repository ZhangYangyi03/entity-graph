"""The fourth ectogenesis layer: what is in a commercial embryo culture medium.

Two kinds of claim are tested, and they are different in kind.

  The extraction is faithful. 56 ready-to-use products, 40 components, and a value
  that can be checked against the published article by eye (G-IVF PLUS: Na+ 140.7 mM,
  glucose 2.56 mM, lactate 10.09 mM) -- all from Zagers et al. 2024, Suppl. Table S1.

  The analysis refuses to overreach. There is no outcome column in that table, so no
  screening campaign may run; a component the assay could not detect is not a design
  variable however wide its arithmetic looks; and a spread carried by one product is
  not "the field disagreeing". Each of those is asserted, because each of them was
  measured wrong once before it was written down here.
"""
import pytest

from entitygraph import media as M


def test_the_table_is_the_published_one():
    rows = M.load_rows()
    assert len(rows) == 56, "56 ready-to-use media in table a"
    assert len(M.COMPONENTS) == 40
    assert "deae248" in M.SOURCE
    # the other two blocks are different in kind, and separately reachable
    assert len(M.load_rows(block="unsupplemented")) == 14
    assert len(M.load_rows(block="protein_supplement")) == 10
    assert len(M.load_rows(block=None)) == 80


def test_a_value_sits_where_the_article_puts_it():
    rows = M.load_rows()
    r = rows[0]
    assert "G-IVF" in r["media"]
    assert abs(r["components"]["Na+"] - 140.7) < 0.05
    assert abs(r["components"]["Glucose"] - 2.56) < 0.01
    assert abs(r["components"]["Lactate"] - 10.09) < 0.01


def test_censored_cells_are_not_zeros():
    rows = M.load_rows()
    assert sum(len(r["censored"]) for r in rows) > 0, "the table really does say nd<x"
    car = [r["components"]["Carnitine"] for r in rows if r["components"]["Carnitine"] is not None]
    assert any(abs(v - 0.025) < 1e-9 for v in car), "nd<0.05 becomes LOD/2, and is flagged"


def test_no_campaign_without_an_outcome():
    """The gate. This is the module's most important function."""
    ref = M.campaign_refused()
    assert ref["refused"] is True
    assert "no per-product outcome" in ref["reason"]
    assert ref["instead"], "a refusal must say what to do instead"


def test_blocks_are_not_mixed():
    """Mixing the three blocks makes protein content the top 'design variable'.

    Measured 2026-12-12: over all 80 rows, Albumin and Total protein lead the free list,
    because supplement rows are 0-100 g/L on their own scale. That is an artifact of the
    join, not a finding about media, so the default must exclude those rows.
    """
    rows = M.load_rows()
    assert {r["block"] for r in rows} == {"ready_to_use"}
    names = {d["component"] for d in M.component_profile(rows)["free"]}
    assert "Albumin" not in names
    assert "Total protein" not in names


def test_a_single_outlier_is_not_the_field():
    """Glycine spans 6 .. 5874 mM; that is one product, so it is skewed, not free."""
    p = M.component_profile(M.load_rows())
    v = {d["component"]: d for d in p["components"]}
    assert v["Glycine"]["verdict"] == "skewed"
    assert v["Glycine"]["outlier"] is True
    assert "Glycine" not in {d["component"] for d in p["free"]}


def test_absent_components_are_not_scored_by_level():
    """21 of 56 media contain no glutamine; IQR/median there is meaningless."""
    p = M.component_profile(M.load_rows())
    verdict = {d["component"]: d["verdict"] for d in p["components"]}
    assert verdict["Carnitine"] in ("absent", "unresolved")
    assert verdict["Uric Acid"] in ("absent", "unresolved")


def test_sodium_and_chloride_are_locked_by_osmolarity():
    p = M.component_profile(M.load_rows())
    locked = {d["component"] for d in p["locked"]}
    assert "Na+" in locked
    assert "Cl-" in locked


def test_maximin_returns_distinct_rows():
    idx = M.maximin_design(6)
    assert len(idx) == 6 == len(set(idx))
    assert all(0 <= i < 56 for i in idx)
    assert len(M.maximin_design(999)) == 56


def test_graph_edges_carry_a_source():
    """Every edge must cite where it came from -- the repo's own rule."""
    g = M.build_media_graph()
    assert g.edges
    for e in g.edges.values():
        assert e.source, "edge %s has no source" % (e.key,)
        assert "value" in e.attrs


def test_report_states_the_refusal():
    rep = M.media_report(k=4)
    assert "REFUSED" in rep
    assert "Zagers" in rep
    assert "maximin" in rep
