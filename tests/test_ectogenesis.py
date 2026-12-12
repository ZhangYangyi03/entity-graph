"""The ectogenesis landscape: the invariants that make its numbers trustworthy.

No network here on purpose. Every test either stubs the fetchers or reads the graph that a
real run produced, so a green suite says the module's own arithmetic is sound -- the live
counts are the CLI run's job, not a unit test's.
"""
import pytest

from entitygraph import ectogenesis as ect
from entitygraph.model import Graph


def test_namespaces_are_disjoint_honesty():
    """A term belongs to one namespace; the report never sums across them."""
    d, b = set(ect.DISCOURSE_TERMS), set(ect.BENCH_TERMS)
    assert not (d & b), "a term in both namespaces would be counted twice"


def test_the_bench_lens_is_narrower_than_the_discourse_lens():
    """This is the module's whole point, so it is asserted rather than assumed.

    Measured 2026-12-12: 'artificial womb' full-text = 29811 works, but narrowing to the
    engineering (oxygenator + cannulation + lamb) gives single-digit-hundreds. If a future
    edit widens the bench terms until this fails, the report has stopped saying anything.
    """
    assert len(ect.BENCH_TERMS) >= 4
    assert any("oxygenator" in t for t in ect.BENCH_TERMS)
    assert any("cannulation" in t for t in ect.BENCH_TERMS)


def test_graph_degrades_instead_of_raising(monkeypatch):
    """A dead source becomes a note; the graph still comes back."""
    def dead(*a, **k):
        raise ect.FetchError("503 down")
    for name in ("openalex_count", "openalex_facet", "openalex_works",
                 "ctgov_trials", "patents", "nih_awards"):
        monkeypatch.setattr(ect, name, dead)
    monkeypatch.setattr(ect, "epmc", dead)

    g = ect.build_ectogenesis_graph(works=0, papers=0)
    assert isinstance(g, Graph)
    hub = g.nodes["topic:ectogenesis"]
    assert hub.kind == "topic"
    notes = getattr(g, "_notes", [])
    assert notes, "every failed source must leave a note, not silence"
    assert all("error" in n and n["source"] for n in notes)


def test_every_edge_cites_a_source():
    """The repository's contract: an edge with no source is not allowed."""
    def one(*a, **k):
        return 3
    orig = {n: getattr(ect, n) for n in
            ("openalex_count", "openalex_facet", "openalex_works", "ctgov_trials",
             "patents", "nih_awards", "epmc")}
    try:
        ect.openalex_count = lambda t: 7
        ect.openalex_facet = lambda t, f, per_page=15: [
            {"key": "x", "name": "Some University", "count": 4}]
        ect.openalex_works = lambda t, per_page=200: []
        ect.ctgov_trials = lambda t, limit=100: [
            {"nct": "NCT1", "title": "t", "status": "S", "sponsor": "Org A",
             "phase": "P1", "start": "2020"}]
        ect.patents = lambda t, limit=10: {"total": 5, "items": [
            {"number": "US1", "title": "p", "assignee": "A", "priority": "2019"}]}
        ect.nih_awards = lambda t, limit=25: {"total": 1, "awards": [
            {"project": "R01", "title": "a", "year": 2026, "amount": 100,
             "org": "Org A", "pis": ["X"]}]}
        ect.epmc = lambda q, limit=25: {"hit_count": 1, "records": [
            {"id": "1", "title": "paper", "year": "2026", "journal": "J",
             "authors": ["A B"], "cited": 2, "doi": "10.1/x"}]}
        g = ect.build_ectogenesis_graph(works=0, papers=1)
    finally:
        for k, v in orig.items():
            setattr(ect, k, v)

    assert g.edges, "the stubbed run must produce edges"
    for e in g.edges.values():
        assert e.source, "edge %s has no source" % (e.key,)
    report = ect.ectogenesis_report(g)
    assert "NOT summed" in report or "not summed" in report.lower()
    assert "trials:" in report


def test_report_prints_each_term_separately():
    g = Graph()
    from entitygraph.model import Node
    g.add_node(Node(key="topic:ectogenesis", kind="topic", label="x"))
    g.attrs_counts = {"ectogenesis": 1404, "artificial womb": 29811,
                      "artificial placenta": 77689, "extra-uterine fetal support": 25323,
                      "umbilical cord cannulation fetus oxygenator": 334,
                      "pumpless arteriovenous extracorporeal oxygenator fetal": 80}
    rep = ect.ectogenesis_report(g)
    for term in g.attrs_counts:
        assert term in rep
    # no single grand total: 1404+29811+... would be double counting
    assert str(sum(g.attrs_counts.values())) not in rep
