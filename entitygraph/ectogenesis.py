"""Ectogenesis / artificial-womb research landscape, as facts rather than opinion.

Every endpoint below was measured from this host on 2026-12-12 and needs no API key:

    source              access      what it contributes
    OpenAlex            REST        works, institution facet, country facet, year facet
    Europe PMC          REST        title-level hit counts, author lists, journals
    ClinicalTrials.gov  REST v2     trials (and, importantly, the ABSENCE of them)
    Google Patents      xhr JSON    patent families by phrase
    NIH RePORTER        REST v2     awards, amounts, recipients (needs certifi's store)

The point of this module is the distinction it keeps. A single keyword is not the field:
"artificial womb" as a full-text search returns 2231 works, most of them about endometrial
cancer and AI gynaecology. Three namespaces are therefore reported separately and never
summed into one number:

    discourse   the ethics/law/fiction conversation -- large, old, and it saturates
    bench       the engineering -- oxygenators, cannulation, lamb models
    clinic      trials and regulatory records -- this one is EMPTY, and that is a finding

Refused on measurement, so nobody re-tries them and calls it a bug:

    OpenAlex grants.funder / grants.funder_display_name facets  -> HTTP 400, not a facet
    OpenAlex authorships.author.lineage facet                   -> HTTP 400
    Europe PMC with a bare `TITLE:` prefix on some queries      -> hitCount 0 (query shape)
    ClinicalTrials.gov "artificial womb" / "artificial placenta" -> 0 studies (real: none)
"""
from __future__ import annotations

import datetime as _dt
import json
import re
import urllib.parse

from .fetch import FetchError, get, post
from .model import Edge, Graph, Node

NOW = lambda: _dt.datetime.now(_dt.timezone.utc).isoformat(timespec="seconds")

OA = "https://api.openalex.org/works"
EPMC = "https://www.ebi.ac.uk/europepmc/webservices/rest/search"
CTGOV = "https://clinicaltrials.gov/api/v2/studies"
GPAT = "https://patents.google.com/xhr/query"

# Three namespaces. A term belongs to exactly one, and the report never adds them up.
DISCOURSE_TERMS = ("ectogenesis", "artificial womb")
BENCH_TERMS = ("artificial placenta", "extra-uterine fetal support",
               "umbilical cord cannulation fetus oxygenator",
               "pumpless arteriovenous extracorporeal oxygenator fetal")
PATENT_TERMS = ('"artificial womb"', '"artificial placenta"', '"artificial uterus"')
TRIAL_TERMS = ("artificial womb", "artificial placenta", "ectogenesis",
               "extra-uterine", "artificial uterus", "EXTEND")


def _slug(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", (s or "").lower()).strip("-")[:60] or "unknown"


def _num(d: dict, *path, default=None):
    cur = d
    for p in path:
        if not isinstance(cur, dict) or p not in cur:
            return default
        cur = cur[p]
    return cur


# ----------------------------------------------------------------- openalex
def openalex_count(term: str) -> int:
    """How many works OpenAlex returns for this term. A count, not a judgement."""
    d = get("%s?search=%s&per-page=1" % (OA, urllib.parse.quote(term)), ttl=86400.0)
    return int(_num(d, "meta", "count", default=0) or 0)


def openalex_facet(term: str, facet: str, per_page: int = 25) -> list[dict]:
    """Group-by facet. Not every facet name is valid; a 400 is a real answer here."""
    url = "%s?search=%s&group_by=%s&per-page=%d" % (
        OA, urllib.parse.quote(term), urllib.parse.quote(facet), int(per_page))
    d = get(url, ttl=86400.0)
    return [{"key": g.get("key"), "name": g.get("key_display_name"),
             "count": g.get("count")} for g in (d.get("group_by") or [])]


def openalex_works(term: str, per_page: int = 200) -> list[dict]:
    url = ("%s?search=%s&per-page=%d&select=id,title,publication_year,cited_by_count,authorships"
           % (OA, urllib.parse.quote(term), int(per_page)))
    d = get(url, ttl=86400.0)
    return d.get("results") or []


# ---------------------------------------------------------------- europepmc
def epmc(query: str, limit: int = 25) -> dict:
    """Title-level search. Europe PMC is slow from here; the timeout reflects that."""
    url = "%s?query=%s&format=json&pageSize=%d&resultType=core" % (
        EPMC, urllib.parse.quote(query), int(limit))
    d = get(url, ttl=86400.0, timeout=70.0)
    out = []
    for r in _num(d, "resultList", "result", default=[]) or []:
        out.append({
            "id": r.get("id") or r.get("pmid") or r.get("doi"),
            "title": (r.get("title") or "").strip(),
            "year": r.get("pubYear"),
            "journal": _num(r, "journalInfo", "journal", "title", default="") or "",
            "authors": [a.get("fullName") for a in
                        (_num(r, "authorList", "author", default=[]) or [])][:6],
            "cited": r.get("citedByCount"),
            "doi": r.get("doi"),
        })
    return {"hit_count": int(d.get("hitCount") or 0), "records": out}


def epmc_title(phrase: str, limit: int = 25) -> dict:
    return epmc('TITLE:"%s"' % phrase, limit)


# --------------------------------------------------------------- ctgov v2
def ctgov_trials(term: str, limit: int = 100) -> list[dict]:
    """Trials whose text contains the phrase. Zero is a legitimate and interesting answer."""
    url = ("%s?query.term=%s&pageSize=%d&fields=NCTId,BriefTitle,OverallStatus,"
           "LeadSponsorName,Phase,StartDate" % (CTGOV, urllib.parse.quote('"%s"' % term), limit))
    d = get(url, ttl=86400.0, timeout=45.0)
    out = []
    for s in d.get("studies") or []:
        p = s.get("protocolSection") or {}
        out.append({
            "nct": _num(p, "identificationModule", "nctId"),
            "title": _num(p, "identificationModule", "briefTitle"),
            "status": _num(p, "statusModule", "overallStatus"),
            "sponsor": _num(p, "sponsorCollaboratorsModule", "leadSponsor", "name"),
            "phase": (_num(p, "designModule", "phases") or [None])[0],
            "start": _num(p, "statusModule", "startDateStruct", "date"),
        })
    return out


# ------------------------------------------------------------ google patents
def patents(phrase: str, limit: int = 10) -> dict:
    url = "%s?url=%s" % (GPAT, urllib.parse.quote("q=%s&num=%d" % (phrase, int(limit)), safe=""))
    d = get(url, ttl=86400.0, timeout=40.0)
    res = _num(d, "results", default={}) or {}
    items = []
    for cl in res.get("cluster") or []:
        for c in cl.get("result") or []:
            p = c.get("patent") or {}
            items.append({"number": p.get("publication_number"), "title": (p.get("title") or "")[:120],
                          "assignee": p.get("assignee"), "priority": p.get("priority_date")})
    return {"total": res.get("total_num_results"), "items": items[:limit]}


# ------------------------------------------------------------- nih reporter
def nih_awards(text: str, limit: int = 25) -> dict:
    """NIH RePORTER v2. Served by a chain the default trust store rejects; fetch.py's
    certifi store is what makes this reachable at all."""
    body = {
        "criteria": {"advanced_text_search": {"operator": "and",
                                             "search_field": "projecttitle,abstracttext,terms",
                                             "search_text": text}},
        "include_fields": ["ProjectTitle", "FiscalYear", "AwardAmount", "Organization",
                           "PrincipalInvestigators", "ProjectNum"],
        "limit": int(limit), "offset": 0,
    }
    d = post("https://api.reporter.nih.gov/v2/projects/search", body, ttl=86400.0, timeout=45.0)
    out = []
    for p in d.get("results") or []:
        out.append({
            "project": p.get("project_num"),
            "title": p.get("project_title"),
            "year": p.get("fiscal_year"),
            "amount": p.get("award_amount"),
            "org": _num(p, "organization", "org_name", default=""),
            "pis": [i.get("full_name") for i in (p.get("principal_investigators") or [])],
        })
    return {"total": int(_num(d, "meta", "total", default=0) or 0), "awards": out}


# ------------------------------------------------------------------- graph
def build_ectogenesis_graph(*, works: int = 200, papers: int = 25,
                            graph: Graph | None = None) -> Graph:
    """The landscape as one graph. A source that fails becomes a note, never an exception."""
    g = graph or Graph()
    notes: list[dict] = []

    def note(source, what, err):
        notes.append({"source": source, "what": what, "error": str(err)[:200]})

    hub = g.add_node(Node(key="topic:ectogenesis", kind="topic",
                          label="ectogenesis / artificial womb technology",
                          attrs={"discourse_terms": list(DISCOURSE_TERMS),
                                 "bench_terms": list(BENCH_TERMS)},
                          source="operator query", url="", fetched_at=NOW()))

    def link(node_key, source, url, rel="relevant_to"):
        g.add_edge(Edge(src=node_key, dst=hub.key, rel=rel, attrs={},
                        source=source, url=url, fetched_at=NOW()))

    counts: dict[str, int] = {}
    for t in DISCOURSE_TERMS + BENCH_TERMS:
        try:
            counts[t] = openalex_count(t)
            nk = "term:" + _slug(t)
            g.add_node(Node(key=nk, kind="search_term", label=t,
                            attrs={"openalex_works": counts[t]},
                            source="OpenAlex", url="%s?search=%s" % (OA, urllib.parse.quote(t)),
                            fetched_at=NOW()))
            link(nk, "OpenAlex", "%s?search=%s" % (OA, urllib.parse.quote(t)))
        except FetchError as e:
            note("OpenAlex", "count %s" % t, e)

    # institutions: four lenses, merged into one organisation node per name
    for lens in ('"artificial womb"', '"artificial placenta"',
                 'oxygenator AND "artificial placenta"'):
        try:
            for row in openalex_facet(lens, "authorships.institutions.lineage", 15):
                if not row["name"]:
                    continue
                ok = "org:" + _slug(row["name"])
                g.add_node(Node(key=ok, kind="organization", label=row["name"],
                                attrs={"lens": lens, "works": row["count"]},
                                source="OpenAlex", url="%s?search=%s&group_by=authorships.institutions.lineage"
                                % (OA, urllib.parse.quote(lens)), fetched_at=NOW()))
                g.add_edge(Edge(src=ok, dst=hub.key, rel="researches",
                                attrs={"lens": lens, "works": row["count"]},
                                source="OpenAlex",
                                url="%s?search=%s" % (OA, urllib.parse.quote(lens)),
                                fetched_at=NOW()))
        except FetchError as e:
            note("OpenAlex", "institutions %s" % lens, e)

    try:
        for row in openalex_facet("ectogenesis", "authorships.countries", 25):
            if not row["name"]:
                continue
            ck = "country:" + _slug(row["name"])
            g.add_node(Node(key=ck, kind="country", label=row["name"],
                            attrs={"works": row["count"]}, source="OpenAlex",
                            url="%s?search=ectogenesis&group_by=authorships.countries" % OA,
                            fetched_at=NOW()))
            g.add_edge(Edge(src=ck, dst=hub.key, rel="researches",
                            attrs={"works": row["count"]}, source="OpenAlex",
                            url="%s?search=ectogenesis" % OA, fetched_at=NOW()))
    except FetchError as e:
        note("OpenAlex", "countries", e)

    # authors: the names that recur across the discourse corpus
    try:
        from collections import Counter
        ac: Counter = Counter()
        for w in openalex_works("artificial womb", per_page=works):
            for a in w.get("authorships") or []:
                nm = _num(a, "author", "display_name")
                if nm:
                    ac[nm] += 1
        for nm, c in ac.most_common(20):
            ak = "author:" + _slug(nm)
            g.add_node(Node(key=ak, kind="person", label=nm, attrs={"works": c},
                            source="OpenAlex", url="%s?search=artificial+womb" % OA,
                            fetched_at=NOW()))
            g.add_edge(Edge(src=ak, dst=hub.key, rel="writes_on", attrs={"works": c},
                            source="OpenAlex", url="%s?search=artificial+womb" % OA,
                            fetched_at=NOW()))
    except FetchError as e:
        note("OpenAlex", "authors", e)

    # publications: the engineering half, which is where the actual difficulty lives
    try:
        r = epmc('TITLE:"artificial placenta" AND (TITLE:oxygenator OR TITLE:cannulation '
                 'OR TITLE:lamb OR TITLE:fetal)', papers)
        for rec in r["records"]:
            pk = "pub:%s" % (rec["id"] or _slug(rec["title"])[:40])
            g.add_node(Node(key=pk, kind="publication", label=rec["title"] or rec["id"],
                            attrs={"year": rec["year"], "journal": rec["journal"],
                                   "authors": rec["authors"], "doi": rec["doi"],
                                   "cited": rec["cited"]},
                            source="Europe PMC", url="https://europepmc.org/article/MED/%s" % rec["id"]
                            if rec["id"] else "", fetched_at=NOW()))
            g.add_edge(Edge(src=pk, dst=hub.key, rel="relevant_to", attrs={"namespace": "bench"},
                            source="Europe PMC", url="https://europepmc.org", fetched_at=NOW()))
            for a in rec["authors"][:3]:
                ak = "author:" + _slug(a)
                g.add_node(Node(key=ak, kind="person", label=a, source="Europe PMC",
                                url="https://europepmc.org", fetched_at=NOW()))
                g.add_edge(Edge(src=ak, dst=pk, rel="authored", attrs={},
                                source="Europe PMC", url="https://europepmc.org", fetched_at=NOW()))
    except FetchError as e:
        note("Europe PMC", "bench papers", e)

    # trials: reported even when empty, because empty is the finding
    for t in TRIAL_TERMS:
        try:
            rows = ctgov_trials(t, limit=100)
            g.add_node(Node(key="ctgov:" + _slug(t), kind="query", label='CT.gov "%s"' % t,
                            attrs={"studies": len(rows)}, source="ClinicalTrials.gov",
                            url="%s?query.term=%s" % (CTGOV, urllib.parse.quote('"%s"' % t)),
                            fetched_at=NOW()))
            for r in rows[:40]:
                k = "nct:%s" % r["nct"]
                g.add_node(Node(key=k, kind="trial", label=r["title"] or r["nct"],
                                attrs={"nct": r["nct"], "status": r["status"],
                                       "phase": r["phase"], "sponsor": r["sponsor"],
                                       "query_term": t},
                                source="ClinicalTrials.gov",
                                url="https://clinicaltrials.gov/study/%s" % r["nct"],
                                fetched_at=NOW()))
                g.add_edge(Edge(src=k, dst=hub.key, rel="matched_query",
                                attrs={"term": t}, source="ClinicalTrials.gov", url="", fetched_at=NOW()))
        except FetchError as e:
            note("ClinicalTrials.gov", "term %s" % t, e)

    # patents
    for t in PATENT_TERMS:
        try:
            p = patents(t)
            pk = "patentq:" + _slug(t)
            g.add_node(Node(key=pk, kind="query", label='patents "%s"' % t,
                            attrs={"total": p["total"]}, source="Google Patents",
                            url="%s?url=%s" % (GPAT, urllib.parse.quote("q=%s" % t, safe="")),
                            fetched_at=NOW()))
            for it in p["items"]:
                k = "patent:%s" % it["number"]
                g.add_node(Node(key=k, kind="patent", label=it["title"] or it["number"],
                                attrs={"number": it["number"], "assignee": it["assignee"],
                                       "priority": it["priority"]},
                                source="Google Patents",
                                url="https://patents.google.com/patent/%s" % it["number"],
                                fetched_at=NOW()))
                g.add_edge(Edge(src=k, dst=hub.key, rel="relevant_to", attrs={"term": t},
                                source="Google Patents", url="", fetched_at=NOW()))
        except FetchError as e:
            note("Google Patents", "term %s" % t, e)

    # money: NIH awards, the one place a dollar figure can be read rather than guessed
    try:
        r = nih_awards("artificial placenta oxygenator", limit=25)
        for a in r["awards"]:
            k = "nih:%s" % (a["project"] or _slug(a["title"] or "")[:40])
            g.add_node(Node(key=k, kind="award", label=a["title"] or k,
                            attrs={"project": a["project"], "year": a["year"],
                                   "amount": a["amount"], "pis": a["pis"]},
                            source="NIH RePORTER", url="https://reporter.nih.gov/project-details/%s" % a["project"],
                            fetched_at=NOW()))
            g.add_edge(Edge(src=k, dst=hub.key, rel="funds_research", attrs={"amount": a["amount"]},
                            source="NIH RePORTER", url="", fetched_at=NOW()))
            if a["org"]:
                ok = "org:" + _slug(a["org"])
                g.add_node(Node(key=ok, kind="organization", label=a["org"],
                                source="NIH RePORTER", url="", fetched_at=NOW()))
                g.add_edge(Edge(src=ok, dst=k, rel="receives", attrs={"amount": a["amount"]},
                                source="NIH RePORTER", url="", fetched_at=NOW()))
    except FetchError as e:
        note("NIH RePORTER", "awards", e)

    g.attrs_counts = counts  # type: ignore[attr-defined]
    g._notes = notes       # type: ignore[attr-defined]
    return g


def ectogenesis_report(g: Graph) -> str:
    """The three namespaces, printed separately. Never one summed number."""
    counts = getattr(g, "attrs_counts", {}) or {}
    lines = ["ectogenesis / artificial womb — three namespaces, kept apart", ""]
    if counts:
        lines.append("  OpenAlex full-text counts, one line per term (NOT summed: the same")
        lines.append("  paper is returned by several terms, so a total would be double counting):")
        for t in DISCOURSE_TERMS:
            lines.append("    discourse  %7d  %s" % (counts.get(t, 0), t))
        for t in BENCH_TERMS:
            lines.append("    bench      %7d  %s" % (counts.get(t, 0), t))
        lines.append("  read the bench line as the honest one: as these narrow the term to the")
        lines.append("  engineering that actually exists, the count drops by three orders of")
        lines.append("  magnitude. The wide numbers are full-text noise (endometrial cancer, AI")
        lines.append("  gynaecology); a single keyword is not the field.")
    kinds: dict[str, int] = {}
    for n in g.nodes.values():
        kinds[n.kind] = kinds.get(n.kind, 0) + 1
    lines.append("")
    lines.append("  nodes: " + ", ".join("%s=%d" % (k, v) for k, v in sorted(kinds.items())))
    trials = [n for n in g.nodes.values() if n.kind == "trial"]
    lines.append("  trials: %d" % len(trials))
    awards = [n for n in g.nodes.values() if n.kind == "award"]
    if awards:
        tot = sum((a.attrs.get("amount") or 0) for a in awards)
        lines.append("  NIH awards: %d, summing $%s (federal, one query)" % (len(awards), f"{tot:,}"))
    q = [n for n in g.nodes.values() if n.kind == "query"]
    for n in sorted(q, key=lambda x: x.label):
        lines.append("  %-42s %s" % (n.label, n.attrs.get("total", n.attrs.get("studies"))))
    notes = getattr(g, "_notes", []) or []
    if notes:
        lines.append("")
        lines.append("  notes (a dead source degrades the answer, it does not erase it):")
        for n in notes:
            lines.append("    %s / %s: %s" % (n["source"], n["what"], n["error"][:110]))
    return "\n".join(lines)
