"""Command line: `python -m entitygraph.cli chain "Berkshire Hathaway"`."""
from __future__ import annotations

import argparse
import json
import os
import math
import sys

from .build import build
from .resolve import Resolver



def _history(args) -> int:
    from .history import SideTable
    from .model import Edge, Graph, Node
    from .timeline import Timeline, from_graph

    raw = json.load(open(args.graph, encoding="utf-8"))
    g = Graph()
    for n in raw["nodes"]:
        g.add_node(Node(**n))
    if raw["edges"]:
        st, notes = _date_raw(raw, g)      # already dated, already versioned
    else:
        dated, notes = from_graph(g)
        st = SideTable.from_graph(dated)

    if args.check:
        chk = Timeline(_collapse(st, g)).check()
        print(f"edges {chk['edges']}  undated {len(chk['undated'])}  inverted {len(chk['inverted'])}")
        for n in notes[:10]:
            print(f"  undated  {n['source']}  {n['key'][0]} -{n['key'][1]}-> {n['key'][2]}")
        return 0

    if args.as_of:
        return _emit(st.as_of(args.as_of, graph=g), args.format)
    if args.between:
        start, end = args.between
        for b, nxt, sub in Timeline(_collapse(st, g)).segment(start, end):
            print(f"{b} .. {nxt}   edges {len(sub.edges):>4}  nodes {len(sub.nodes):>4}")
        return 0
    ap_err = "pass --as-of, --between or --check"
    print(ap_err)
    return 2


def _date_raw(raw: dict, g: Graph) -> tuple[Graph, list[dict]]:
    """Load the edges with their dates straight out of the JSON.

    A Graph keys edges by (src, rel, dst), so loading a four-year history into one throws
    away every version but the last. The history commands therefore date the *raw* records
    and hand the side table the versions, using the graph only for nodes.
    """
    from .history import SideTable
    from .model import Edge, Graph
    from .timeline import DEFAULT_MAPS, _date_of

    by_triple: dict[tuple[str, str, str], list[Edge]] = {}
    notes: list[dict] = []
    for rec in raw["edges"]:
        e = Edge(**rec)
        # A date the edge already carries wins over the source's default attribute: the
        # satellite catalogue writes valid_from per edge (the launch date) while the default
        # map for its source expects `date`, and using the default would have silently
        # dropped all 29,488 of them.
        if (e.attrs.get("valid_from") or e.attrs.get("date")
                or (e.attrs.get("valid_to") is not None)):
            by_triple.setdefault(e.key, []).append(e)
            continue
        m = DEFAULT_MAPS.get(e.source)
        if not m:
            notes.append({"what": "undated", "source": e.source, "key": list(e.key),
                          "why": "no date attribute mapped for this source"})
            continue
        by_triple.setdefault(e.key, []).append(e)

    out = Graph()
    for n in g.nodes.values():
        out.add_node(n)
    st = SideTable()
    def _start(e) -> str:
        return _date_of(str(e.attrs.get("valid_from") or e.attrs.get("date") or ""))

    for key, edges in by_triple.items():
        edges = sorted(edges, key=_start)
        for i, e in enumerate(edges):
            start = _start(e)
            end = (_date_of(str(edges[i + 1].attrs.get("valid_from")
                                or edges[i + 1].attrs.get("date") or ""))
                   if i + 1 < len(edges) else "")
            attrs = {**e.attrs, "valid_from": start}
            if end and end > start:
                attrs["valid_to"] = end
            st.add(Edge(src=e.src, dst=e.dst, rel=e.rel, attrs=attrs,
                        source=e.source, url=e.url, fetched_at=e.fetched_at),
                   supersedes=(edges[i + 1].url if i + 1 < len(edges) else ""))
    return st, notes


def _collapse(st, g) -> object:
    """A dated Graph for segment walking: nodes from g, edges as of the latest start."""
    from .model import Graph
    out = Graph()
    for n in g.nodes.values():
        out.add_node(n)
    for e in st.collapse().edges.values():
        out.edges[e.key] = e
    return out


def _emit(sub: Graph, fmt: str) -> int:
    if fmt == "json":
        print(sub.to_json())
    elif fmt == "lines":
        print(sub.dumps_lines())
    else:
        d = sub.stats()
        print(f"nodes {d['nodes']}  edges {d['edges']}")
        print("kinds: " + " ".join(f"{k}={v}" for k, v in sorted(d["by_kind"].items())))
        print("rels:  " + " ".join(f"{k}={v}" for k, v in sorted(d["by_rel"].items())))
    return 0


def _orbit_compare(elements, args) -> int:
    """How far apart do the two propagators drift on the same objects?

    This is why SGP4 is the default. The closed-form version is correct at its own epoch and
    diverges afterwards; the question the comparison answers is how fast, on real elements,
    and it prints the number rather than asserting it.
    """
    import json as _json
    from . import orbit as _o
    from ._sgp4.model import WGS72, Satrec

    rows = []
    for el in elements:
        if not el.line1:
            line1, line2 = _o._gp_to_tle(el)
        else:
            line1, line2 = el.line1, el.line2
        satrec = Satrec.twoline2rv(line1, line2)
        for days in (0.0, 0.25, 1.0, 3.0, 7.0):
            t = el.epoch_ts + days * 86400.0
            error, position, _velocity = satrec.sgp4_tsince(days * 1440.0)
            if error:
                continue
            j2 = _o.eci(el, t)
            rows.append({"name": el.name, "days": days,
                         "km": math.dist(position, j2),
                         "altitude": el.altitude})

    if args.format == "json":
        print(_json.dumps(rows, ensure_ascii=False, indent=2))
        return 0

    print(f"{len(rows)} samples over {len(elements)} objects: how far SGP4 and the J2 "
          f"closed form disagree.")
    print("At 0.00d the two are already ~11.7 km apart: that is the short-period J2 terms "
          "the closed form omits, mostly along-track.")
    print()
    print("elapsed   median km   p90 km   max km")
    by_day = {}
    for r in rows:
        by_day.setdefault(r["days"], []).append(r["km"])
    for days in sorted(by_day):
        values = sorted(by_day[days])
        median = values[len(values) // 2]
        p90 = values[min(len(values) - 1, int(len(values) * 0.9))]
        print(f"{days:>6.2f}d  {median:>9.2f}  {p90:>7.2f}  {max(values):>7.2f}")
    return 0


def _orbit(args) -> int:
    """Where things are, and which two of them are close. Reads files, never the network."""
    import json as _json
    from . import orbit as _o

    # `military` reads only the catalogue; the element files are not needed for it.
    elements = []
    for path in (args.elements or []):
        for rec in _json.load(open(path, encoding="utf-8")):
            elements.append(_o.from_gp(rec))
    if not elements and args.what != "military":
        print("need at least one --elements file (CelesTrak GP JSON)", file=sys.stderr)
        return 2
    t0 = max((e.epoch_ts for e in elements), default=0.0)

    if args.what == "catalog":
        import collections as _c
        alts = [e.altitude for e in elements]
        bands = _c.Counter("LEO" if h < 2000 else ("MEO" if h < 30000 else "GEO+") for h in alts)
        out = {
            "objects": len(elements),
            "epoch": max(e.epoch for e in elements),
            "altitude_km": {"min": min(alts), "median": sorted(alts)[len(alts) // 2],
                            "max": max(alts)},
            "bands": dict(bands),
        }
        if args.satcat:
            from . import satcat as _sat
            rows = _sat.parse_rows(_json.load(open(args.satcat, encoding="utf-8")))
            out["catalogue"] = _sat.summary(rows)
        if args.format == "json":
            print(_json.dumps(out, ensure_ascii=False, indent=2))
        else:
            print(f"objects {out['objects']}  epoch {out['epoch'][:19]}")
            print(f"altitude_km  min {out['altitude_km']['min']:.0f}  "
                  f"median {out['altitude_km']['median']:.0f}  max {out['altitude_km']['max']:.0f}")
            print("bands: " + " ".join(f"{k}={v}" for k, v in sorted(bands.items())))
            cat = out.get("catalogue")
            if cat:
                print(f"on orbit {cat['on_orbit']}  types: " +
                      " ".join(f"{k}={v}" for k, v in cat["by_object_type"].items()))
                print("top owners:   " + "  ".join(
                    f"{k}={v}" for k, v in list(cat["by_owner"].items())[:8]))
                print("top operators:" + "  ".join(
                    f"{k}={v}" for k, v in list(cat["by_operator"].items())[:8]))
        return 0

    if args.what == "military":
        from . import satcat as _sat
        if not args.satcat:
            print("military needs --satcat", file=sys.stderr)
            return 2
        rows = [r for r in _sat.parse_rows(_json.load(open(args.satcat, encoding="utf-8")))
                if not r.decay_date]
        a = _sat.mission_audit(rows)
        if args.format == "json":
            out = dict(a)
            out["launch_timeline"] = _sat.launch_timeline(rows)
            print(_json.dumps(out, ensure_ascii=False, indent=2))
            return 0
        no_orbit = sum(1 for r in rows
                       if _sat.military_series_of(r.name)[0] and _sat.band_of(r) == "?")
        print(f"declared military / dual-use objects: {a['declared_objects']}"
              f"   (no orbit stated: {no_orbit})")
        print()
        print("role                     count   bands")
        for role, v in a["by_role"].items():
            b = " ".join(f"{k}={n}" for k, n in sorted(v["bands"].items()))
            print(f"{role:<24} {v['count']:>5}   {b}")
        tl = _sat.launch_timeline(rows)
        cum = {"PRC": 0, "US": 0, "CIS": 0, "other": 0}
        print()
        print("declared military / dual-use, still on orbit, by launch year")
        print("year   new   PRC    US   CIS  other   cumulative PRC / US")
        for y, d in tl.items():
            for k in cum:
                cum[k] += d[k]
            print(f"{y}  {d['total']:>4}  {d['PRC']:>4}  {d['US']:>4}  {d['CIS']:>4}  "
                  f"{d['other']:>5}   {sum(cum.values()):>5}  ({cum['PRC']} / {cum['US']})")
        print()
        print(f"orbit disagrees with declared role: {len(a['mismatches'])}")
        for m in a["mismatches"]:
            print(f"  {m['name'][:28]:<28} {m['role']:<22} {m['band']:<4} "
                  f"expected {'/'.join(m['expected'])}")
        return 0

    if args.what == "compare":
        return _orbit_compare(elements, args)

    # close approaches
    pairs = _o.candidate_pairs(elements)
    real = [(a, b) for a, b in pairs if not _o.is_duplicate_geometry(a, b)]
    # Centre the window on the freshest element epoch rather than running forward from it:
    # element sets of different ages all describe the same instant well at their own epoch,
    # and a forward window spends its time extrapolating the oldest ones.
    t_start = t0 - args.window_min * 60.0
    hours = (args.window_min * 2) / 60.0
    # screen() already collapses consecutive samples of one approach into a single event and
    # then refines it to the true minimum, so there is nothing left to dedupe here.
    ranked = _o.screen(real, t_start, hours=hours, step_s=args.step,
                       threshold_km=args.threshold,
                       propagator=args.propagator)[:args.top]
    best = ranked

    if args.format == "json":
        print(_json.dumps([{"a": h.a, "b": h.b, "km": round(h.km, 3), "t": h.iso}
                           for h in ranked], ensure_ascii=False, indent=2))
        return 0

    print(f"objects {len(elements)}  candidates {len(pairs)} "
          f"(identical geometry {len(pairs) - len(real)})  "
          f"window +/-{args.window_min:g}min  step {args.step:g}s  "
          f"threshold {args.threshold:g}km  propagator {args.propagator}")
    print(f"close approaches: {len(best)}  (each sampled minimum refined to the real minimum)")
    if not ranked:
        print("none at this sampling. That is not the same as none at all: the minimum "
              "between two samples is lower than anything reported here.")
        return 0
    for h in ranked:
        drift = h.sampled_km - h.km
        print(f"{h.km:9.3f} km  (step said {h.sampled_km:.3f}, {drift:+.3f})  "
              f"{h.iso}  {h.a[:26]:<26} <-> {h.b[:26]}")
    return 0


def _finish_graph(g, args, what: str) -> int:
    """Write a built graph and print what it really contains, gaps included."""
    with open(args.out, "w", encoding="utf-8") as f:
        f.write(g.dumps_lines() if args.format == "lines" else g.to_json())
    st = g.stats()
    print("%s: nodes %d  edges %d" % (what, st["nodes"], st["edges"]))
    print("kinds: " + "  ".join("%s=%d" % kv for kv in sorted(st["by_kind"].items())))
    print("rels:  " + "  ".join("%s=%d" % kv for kv in sorted(st["by_rel"].items())))
    extra = getattr(g, "summary_text", "")
    if extra:
        print(extra)
    notes = getattr(g, "_notes", [])
    if notes:
        print("gaps (a dead source is reported, not hidden):")
        for n in notes:
            print("  ! %-24s %-18s %s" % (n.get("source", "?"), n.get("what", "?"),
                                          (n.get("error") or "")[:90]))
    print("wrote " + args.out)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="entitygraph")
    sub = ap.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("build", help="build a graph and print it")
    b.add_argument("--name")
    b.add_argument("--lei")
    b.add_argument("--cik")
    b.add_argument("--country", action="append",
                   help="restrict registry lookup to one or more ISO codes (FR, NO, DK, FI, CH, CZ, BR)")
    b.add_argument("--registry-id", metavar="ID",
                   help="look up by national id instead of name (needs --country)")
    b.add_argument("--no-officers", action="store_true", help="skip officer/director expansion")
    b.add_argument("--format", choices=["json", "lines", "summary"], default="summary")
    b.add_argument("--out")

    s = sub.add_parser("search", help="resolve a name against an existing graph file")
    s.add_argument("query")
    s.add_argument("--graph", required=True)


    bk = sub.add_parser("banking", help="the currency-and-banking graph (currencies, products, rates, banks)")
    bk.add_argument("--out", default="banking.graph.json")
    bk.add_argument("--limit", type=int, default=10000, help="max FDIC banks")
    bk.add_argument("--no-rates", action="store_true", help="skip ECB/World Bank rates")
    bk.add_argument("--no-banks", action="store_true", help="skip FDIC banks")
    bk.add_argument("--no-products", action="store_true", help="skip product feeds")
    bk.add_argument("--format", choices=["summary", "lines"], default="summary")

    q = sub.add_parser("query", help="ask a built banking graph a question")
    q.add_argument("--graph", default="banking.graph.json")
    q.add_argument("--top", type=int, default=10)
    q.add_argument("what", choices=["banks", "products", "currencies", "countries", "rates"])
    q.add_argument("--country", help="ISO-ish country key, e.g. united-states")

    h = sub.add_parser("history", help="ask a graph what it looked like on a date")
    h.add_argument("--graph", required=True, help="graph JSON built earlier (e.g. apple.graph.json)")
    h.add_argument("--as-of", metavar="YYYY-MM-DD", help="slice on this date")
    h.add_argument("--between", nargs=2, metavar=("START", "END"),
                   help="walk every segment between two dates")
    h.add_argument("--check", action="store_true", help="only report which edges carry no date")
    h.add_argument("--format", choices=["summary", "lines", "json"], default="summary")

    orb = sub.add_parser("orbit", help="positions and close approaches from CelesTrak elements")
    orb.add_argument("what", choices=["catalog", "close", "military", "compare"])
    orb.add_argument("--elements", action="append",
                     help="GP JSON file(s) from CelesTrak; repeatable")
    orb.add_argument("--satcat", help="satcat JSON file, for owner/operator joins")
    orb.add_argument("--hours", type=float, default=2.0, help="window length for `close`")
    orb.add_argument("--step", type=float, default=60.0, help="sampling step in seconds")
    orb.add_argument("--threshold", type=float, default=25.0, help="report pairs within this many km")
    orb.add_argument("--window-min", type=float, default=30.0,
                     help="minutes before and after the epoch to sample")
    orb.add_argument("--top", type=int, default=15)
    orb.add_argument("--propagator", choices=["sgp4", "j2"], default="sgp4",
                     help="sgp4 (the real thing, default) or j2 (the hand-written closed form)")
    orb.add_argument("--format", choices=["summary", "json"], default="summary")

    w = sub.add_parser("web", help="crawl arbitrary pages into cited webpage/website nodes")
    w.add_argument("url", nargs="*", help="zero or more http(s) URLs (or pass --file)")
    w.add_argument("--file", help="text file with one URL per line (or pass URLs as args)")
    w.add_argument("--mode", choices=["fast", "stealth", "render"], default="fast")
    w.add_argument("--concurrency", type=int, default=12)
    w.add_argument("--timeout", type=float, default=10.0)
    w.add_argument("--max-links", type=int, default=24, help="out-host edges per page")
    w.add_argument("--out", default="web.graph.json")
    w.add_argument("--merge", help="existing graph JSON to extend instead of starting fresh")
    w.add_argument("--no-text", action="store_true", help="skip the trafilatura markdown pass")

    bci = sub.add_parser("bci", help="brain-computer-interface datasets, trials, papers, devices")
    bci.add_argument("--term", default="brain-computer interface")
    bci.add_argument("--limit", type=int, default=5, help="rows per source")
    bci.add_argument("--no-datasets", action="store_true")
    bci.add_argument("--no-trials", action="store_true")
    bci.add_argument("--no-papers", action="store_true")
    bci.add_argument("--no-devices", action="store_true")
    bci.add_argument("--no-neurovault", action="store_true")
    bci.add_argument("--out", default="bci.graph.json")
    bci.add_argument("--format", choices=["summary", "json", "lines"], default="summary")

    ect = sub.add_parser("ectogenesis", help="artificial womb landscape: discourse vs bench vs clinic")
    ect.add_argument("--works", type=int, default=200, help="OpenAlex works scanned for authors")
    ect.add_argument("--papers", type=int, default=25, help="Europe PMC bench papers")
    ect.add_argument("--out", default="ectogenesis.graph.json")
    ect.add_argument("--format", choices=["summary", "json", "lines"], default="summary")

    bm = sub.add_parser("biomed", help="target -> disease -> compound -> drug -> label graph")
    bm.add_argument("--symbol", default="EGFR", help="gene symbol, e.g. EGFR")
    bm.add_argument("--drug", help="drug name for the compound/label half, e.g. imatinib")
    bm.add_argument("--diseases", type=int, default=8)
    bm.add_argument("--drugs", type=int, default=8)
    bm.add_argument("--papers", type=int, default=4)
    bm.add_argument("--out", default="biomed.graph.json")
    bm.add_argument("--format", choices=["summary", "json", "lines"], default="summary")

    ind = sub.add_parser("industry", help="the 6+1 BCI + bio-manufacturing industry map")
    ind.add_argument("--term", default="brain-computer interface")
    ind.add_argument("--limit", type=int, default=4, help="rows per source")
    ind.add_argument("--bio-symbol", default="EGFR", help="gene symbol for the bio half")
    ind.add_argument("--no-bio", action="store_true", help="skip the bio-manufacturing half")
    ind.add_argument("--no-market", action="store_true",
                     help="skip the 商业价值 layer (同花顺板块/腾讯市值/巨潮公告)")
    ind.add_argument("--out", default="industry.graph.json")
    ind.add_argument("--format", choices=["summary", "json", "lines"], default="summary")

    br = sub.add_parser("brief", help="turn a written graph into the one-page 价值快照")
    br.add_argument("--graph", default="industry.graph.json")
    br.add_argument("--out", default="产业图谱价值快照.md")
    br.add_argument("--top", type=int, default=20)

    dv = sub.add_parser("deliverables", help="7 条路线各自的可转让成果清单")
    dv.add_argument("--graph", default="industry.graph.json")
    dv.add_argument("--out-md", default="可转让成果清单.md")
    dv.add_argument("--out-json", default="成果清单.json")
    dv.add_argument("--top", type=int, default=6)

    ml = sub.add_parser("multilingual", help="德语/法语的 BCI 数据源与多语言标签")
    ml.add_argument("--term", default="brain-computer interface")
    ml.add_argument("--rows", type=int, default=8)
    ml.add_argument("--no-fr-companies", action="store_true")
    ml.add_argument("--no-cjk", action="store_true", help="跳过 日文 J-STAGE / CiNii")
    ml.add_argument("--out", default="multilingual.graph.json")
    ml.add_argument("--format", choices=["summary", "json", "lines"], default="summary")

    gp = sub.add_parser("geo", help="商业/政治/金融三层国家间关系（并回 all.graph.json）")
    gp.add_argument("--into", default="all.graph.json", help="在这张图上叠加，缺就用 world")
    gp.add_argument("--layers", default="trade,diplomatic,unvotes,market,gleif,bis")
    gp.add_argument("--fetch-trade", action="store_true",
                    help="联网补取 Comtrade（限额内）；不加则只用缓存，避免整张图被限流卡死")
    gp.add_argument("--out", default="")
    gp.add_argument("--format", choices=["summary", "json", "lines"], default="summary")

    mg = sub.add_parser("merge", help="把五张图并成一张（按 key 并集 + 补上缺的连线）")
    mg.add_argument("--out", default="all.graph.json")
    mg.add_argument("--format", choices=["summary", "json", "lines"], default="summary")

    pl = sub.add_parser("pipeline", help="爬 -> 清洗 -> 地理补全（一条命令；涉及坐标的走 earthexplorer 专用服务）")
    pl.add_argument("--graphs", default="satcat,geo,cn_market,political_economy,industry,institutions,banking")
    pl.add_argument("--urls", default="", help="要爬的网址，逗号分隔；交给 autoforge 爬虫")
    pl.add_argument("--mode", default="fast", choices=["fast", "stealth", "render"])
    pl.add_argument("--tle", default="https://celestrak.org/NORAD/elements/gp.php?GROUP=stations&FORMAT=tle",
                    help="星下点用的 TLE；空字符串跳过")
    pl.add_argument("--no-geocode", action="store_true")
    pl.add_argument("--geotag", action="store_true",
                    help="对已有坐标的节点查最近 Sentinel-2 景（走 earthexplorer，每点约 90 秒）")
    pl.add_argument("--geotag-limit", type=int, default=25)
    pl.add_argument("--out", default="clean/clean.graph.json")
    pl.add_argument("--refused", default="clean/clean_refused.json")

    cl = sub.add_parser("clean", help="合并多图并做地理补全；宁缺勿猜，拒猜的写进 --refused")
    cl.add_argument("--graphs", default="satcat,geo,cn_market,political_economy,industry,institutions,banking",
                    help="要合并的图（逗号分隔，自动补 .graph.json）")
    cl.add_argument("--tle", default="https://celestrak.org/NORAD/elements/gp.php?GROUP=stations&FORMAT=tle",
                    help="用于算星下点的 TLE 源（URL 或本地文件）；空则跳过")
    cl.add_argument("--no-geocode", action="store_true", help="不给城市补坐标")
    cl.add_argument("--gazetteer", default="", help="自然地球地名表 geojson 路径；空则用 .cache 或联网下载")
    cl.add_argument("--refused", default="clean/clean_refused.json")
    cl.add_argument("--out", default="clean/clean.graph.json")
    cl.add_argument("--format", choices=["summary", "json", "lines"], default="summary")

    ask = sub.add_parser("ask", help="问这张图一句话：按国家数卫星 / 板块成分 / 实体档案 / 两点路径")
    ask.add_argument("what", choices=["per-country", "per-operator", "banks", "board", "profile",
                                      "path", "issuer", "media", "medium"])
    ask.add_argument("args", nargs="*", help="board/profile/path 的参数")
    ask.add_argument("--graph", default="clean/clean.connected.graph.json")
    ask.add_argument("--top", type=int, default=10)
    ask.add_argument("--format", choices=["summary", "json"], default="summary")

    cn = sub.add_parser("connect", help="连岛：补上四个建造者已经写出事实、却没连的结构边")
    cn.add_argument("--graph", default="clean/clean.graph.json", help="要连的图")
    cn.add_argument("--out", default="", help="写回路径；空则就地覆盖 --graph")
    cn.add_argument("--no-satellites", action="store_true", help="跳过 卫星->国家")
    cn.add_argument("--no-operators", action="store_true", help="跳过 卫星->运营商")
    cn.add_argument("--no-countries", action="store_true", help="跳过 国家身份归一")
    cn.add_argument("--no-listings", action="store_true", help="跳过 A股->上市地国家")
    cn.add_argument("--format", choices=["summary", "json"], default="summary")

    md = sub.add_parser("media", help="人造子宫第四层：56 种商用人类胚胎培养基实测成分（谁在标准化、谁没有）")
    md.add_argument("--block", default="ready_to_use",
                    choices=["ready_to_use", "unsupplemented", "protein_supplement", "all"])
    md.add_argument("--k", type=int, default=8, help="maximin 设计取几个样品先测")
    md.add_argument("--out", default="media.graph.json")
    md.add_argument("--format", choices=["summary", "json", "lines"], default="summary")

    ig = sub.add_parser("institutions", help="机构（ROR）与跨国临床试验（字段级证据）")
    ig.add_argument("--term", default='"brain-computer interface"')
    ig.add_argument("--out", default="institutions.graph.json")
    ig.add_argument("--format", choices=["summary", "json", "lines"], default="summary")

    wd = sub.add_parser("world", help="全球 249 国全量（ISO-3166 一个不落）")
    wd.add_argument("--gleif-term", default="brain,neuro")
    wd.add_argument("--no-epmc", action="store_true")
    wd.add_argument("--no-gleif", action="store_true")
    wd.add_argument("--limit", type=int, default=None, help="只跑前 N 国（调试用）")
    wd.add_argument("--out", default="world.graph.json")
    wd.add_argument("--format", choices=["summary", "json", "lines"], default="summary")

    nd = sub.add_parser("nordic", help="瑞典/丹麦/芬兰/斯洛文尼亚 的 BCI 数据源")
    nd.add_argument("--term", default="brain-computer interface")
    nd.add_argument("--rows", type=int, default=6)
    nd.add_argument("--countries", default="SE,DK,FI,SI")
    nd.add_argument("--out", default="nordic.graph.json")
    nd.add_argument("--format", choices=["summary", "json", "lines"], default="summary")

    args = ap.parse_args(argv)

    if args.cmd == "bci":
        from .bci import build_bci_graph
        g = build_bci_graph(args.term, limit=args.limit,
                            datasets=not args.no_datasets, trials=not args.no_trials,
                            papers=not args.no_papers, devices=not args.no_devices,
                            neurovault_search=not args.no_neurovault)
        return _finish_graph(g, args, "bci")

    if args.cmd == "media":
        from .media import build_media_graph, load_rows, media_report
        blk = None if args.block == "all" else args.block
        rows = load_rows(block=blk)
        g = build_media_graph(rows)
        if args.format in ("summary", "lines"):
            g.summary_text = media_report(rows, k=args.k)
        return _finish_graph(g, args, "media")

    if args.cmd == "ectogenesis":
        from .ectogenesis import build_ectogenesis_graph, ectogenesis_report
        g = build_ectogenesis_graph(works=args.works, papers=args.papers)
        if args.format == "summary":
            g.summary_text = ectogenesis_report(g)
        elif args.format == "lines":
            g.summary_text = g.dumps_lines()
        return _finish_graph(g, args, "ectogenesis")

    if args.cmd == "biomed":
        from .biomed import build_biomed_graph
        g = build_biomed_graph(args.symbol, drug=args.drug, diseases=args.diseases,
                               drugs=args.drugs, papers=args.papers)
        return _finish_graph(g, args, "biomed")

    if args.cmd == "geo":
        from .geopolitics import attach_all, attach_trade, geo_report, strip_geo
        from .merge_world import load_graph, merge
        import os as _os
        src = args.into if _os.path.exists(args.into) else None
        g = load_graph(src) if src else merge()
        n = strip_geo(g)                         # 幂等：不把上一轮的边再叠一遍
        if n:
            print("  摘掉上一轮的 %d 条 geo 边，重新构建" % n)
        layers = tuple(x for x in args.layers.split(",") if x)
        if getattr(args, "fetch_trade", False) and "trade" in layers:
            attach_trade(g)                  # explicit: pull what the quota still allows
        attach_all(g, layers)
        if args.format == "summary":
            g.summary_text = geo_report(g)
        elif args.format == "lines":
            g.summary_text = g.dumps_lines()
        return _finish_graph(g, args, "geo")

    if args.cmd == "merge":
        from .merge_world import merge, merge_report
        g = merge()
        if args.format == "summary":
            g.summary_text = merge_report(g)
        elif args.format == "lines":
            g.summary_text = g.dumps_lines()
        return _finish_graph(g, args, "merge")

    if args.cmd == "institutions":
        from .institutions import build_institution_graph, institution_report
        g = build_institution_graph(args.term)
        if args.format == "summary":
            g.summary_text = institution_report(g)
        elif args.format == "lines":
            g.summary_text = g.dumps_lines()
        return _finish_graph(g, args, "institutions")

    if args.cmd == "world":
        from .world import build_world_graph, world_report
        g = build_world_graph(
                              gleif_terms=tuple(t.strip() for t in args.gleif_term.split(",") if t.strip()),
                              with_epmc=not args.no_epmc,
                              with_gleif=not args.no_gleif,
                              limit=args.limit)
        if args.format == "summary":
            g.summary_text = world_report(g)
        return _finish_graph(g, args, "world")

    if args.cmd == "nordic":
        from .nordic import build_nordic_graph, nordic_report
        cs_ = tuple(x.strip().upper() for x in args.countries.split(",") if x.strip())
        g = build_nordic_graph(args.term, rows=args.rows, countries=cs_)
        if args.format == "summary":
            g.summary_text = nordic_report(g)
        return _finish_graph(g, args, "nordic")

    if args.cmd == "multilingual":
        from .multilingual import build_multilingual_graph, language_report
        g = build_multilingual_graph(args.term, rows=args.rows,
                                     with_fr_companies=not args.no_fr_companies)
        if not args.no_cjk:
            from .multilingual import build_cjk_graph
            g = build_cjk_graph(args.term, count=args.rows, graph=g)
        if args.format == "summary":
            g.summary_text = language_report(g)
        return _finish_graph(g, args, "multilingual")

    if args.cmd == "deliverables":
        from .deliverables import build_deliverables, render_markdown
        bundle = build_deliverables(args.graph)
        md = render_markdown(bundle, top_items=args.top)
        with open(args.out_md, "w", encoding="utf-8", newline="\n") as f:
            f.write(md)
        with open(args.out_json, "w", encoding="utf-8", newline="\n") as f:
            json.dump(bundle, f, ensure_ascii=False, indent=1)
        print("routes %d  (证据空白 %d 条)"
              % (len(bundle["routes"]), sum(1 for r in bundle["routes"] if r["empty"])))
        print("    排名  路线                  得分  占比   证据类型数")
        for i, r in enumerate(bundle["routes"], 1):
            print("    %4d  %-20s %5d %5.1f%%   %d"
                  % (i, r["name"], r["score"], r["share"], len(r["evidence_kinds"])))
        print("wrote %s / %s" % (args.out_md, args.out_json))
        return 0

    if args.cmd == "brief":
        from .market import value_brief
        txt = value_brief(args.graph, args.out, top=args.top)
        print("wrote %s (%d lines, %d chars)" % (args.out, txt.count("\n"), len(txt)))
        return 0

    if args.cmd == "industry":
        from .industry import build_industry_map
        g = build_industry_map(args.term, limit=args.limit, bio_symbol=args.bio_symbol,
                              with_bio=not args.no_bio, market=not args.no_market)
        summary = getattr(g, "_market_summary", None)
        if summary and args.format == "summary":
            from .market import value_report
            g.summary_text = value_report(summary)
        return _finish_graph(g, args, "industry")

    if args.cmd == "web":
        from .web import build_web, to_dict
        from .model import Edge, Graph, Node

        urls = list(args.url) if args.url else []
        if args.file:
            with open(args.file, encoding="utf-8") as f:
                urls += [ln.strip() for ln in f
                         if ln.strip() and not ln.lstrip().startswith("#")]
        g = Graph()
        if args.merge and os.path.exists(args.merge):
            prev = json.load(open(args.merge, encoding="utf-8"))
            for n in prev.get("nodes", []):
                g.add_node(Node(**n))
            for e in prev.get("edges", []):
                g.add_edge(Edge(**e))
        g, meta = build_web(urls, graph=g, mode=args.mode,
                            concurrency=args.concurrency, timeout=args.timeout,
                            with_text=not args.no_text, max_links=args.max_links)
        with open(args.out, "w", encoding="utf-8") as f:
            json.dump(to_dict(g, meta), f, ensure_ascii=False, indent=1)
        st = g.stats()
        print("wrote %s" % args.out)
        print("nodes %d  edges %d  engine %s  %.1fs  %.1f req/s" % (
            st["nodes"], st["edges"], meta["engine"], meta.get("elapsed") or 0,
            meta.get("rps") or 0))
        print("kinds: " + " ".join("%s=%d" % kv for kv in sorted(st["by_kind"].items())))
        print("pages %d  hosts %d  covered %d/%d" % (
            meta["pages"], meta["hosts"], meta["pages"], meta["requested"]))
        for c in meta["caveats"][:12]:
            print("  ! %s  %s: %s" % (c["url"], c["why"], str(c["detail"])[:90]))
        if len(meta["caveats"]) > 12:
            print("  ... %d more" % (len(meta["caveats"]) - 12))
        return 0

    if args.cmd == "orbit":
        return _orbit(args)

    if args.cmd == "build":
        g = build(name=args.name, lei=args.lei, cik=args.cik, countries=args.country,
                  registry_id=args.registry_id, registry_country=args.country[0] if args.country else None,
                  officers=not args.no_officers)
        if args.format == "json":
            out = g.to_json()
        elif args.format == "lines":
            out = g.dumps_lines()
        else:
            st = g.stats()
            lines = [f"nodes {st['nodes']}  edges {st['edges']}",
                     "kinds: " + ", ".join(f"{k}={v}" for k, v in st["by_kind"].items()),
                     "rels:  " + ", ".join(f"{k}={v}" for k, v in st["by_rel"].items())]
            for n in list(g.nodes.values())[:12]:
                lines.append(f"  [{n.kind}] {n.label}  ({n.source})")
            notes = getattr(g, "_notes", [])
            if notes:
                lines.append("gaps:")
                lines += [f"  ! {x['source']} {x['what']}: {x['error'][:90]}" for x in notes]
            out = "\n".join(lines)
        if args.out:
            open(args.out, "w", encoding="utf-8").write(out)
            print(f"wrote {args.out}")
        else:
            print(out)
        return 0


    if args.cmd == "pipeline":
        from .pipeline import run_clean
        rep = run_clean(
            graphs=[x.strip() for x in args.graphs.split(",") if x.strip()],
            urls=[x.strip() for x in args.urls.split(",") if x.strip()],
            tle=args.tle, geocode=not args.no_geocode, geotag=args.geotag,
            out=args.out, refused=args.refused, geotag_limit=args.geotag_limit)
        for src, c in rep["sources"].items():
            print("  %-28s nodes %6d  edges %6d" % (src, c["nodes"], c["edges"]))
        if rep["missing_graphs"]:
            print("  缺图，跳过：" + ", ".join(rep["missing_graphs"]))
        if rep.get("crawl"):
            c = rep["crawl"]
            print("  爬取（%s）：页面 %d，站点 %d，links_to 边 %d，失败 %d"
                  % (c["engine"], c["pages"], c["hosts"], c["edges"], len(c["caveats"])))
            for v in c["caveats"][:5]:
                print("     ! %s  %s  %s" % (v["why"], v["url"][:70], v["detail"][:60]))
        if rep.get("subpoints"):
            s = rep["subpoints"]
            print("  星下点：命中 %d 节点，TLE 未匹配 %d，传播失败 %d"
                  % (s["matched_nodes"], s["tle_unmatched"], s["propagation_errors"]))
        if rep.get("geocode"):
            s = rep["geocode"]
            print("  城市坐标：唯一命中 %d，按行政区 %d，拒猜 %d，地名表没有 %d"
                  % (s["unique"], s["by_region"], s["refused_ambiguous"], s["not_in_gazetteer"]))
        s = rep["geotag"]
        if s["locator"] == "none":
            print("  地理场景：未做（没接 earthexplorer；加 --geotag 且本机可 import autoforge）")
        else:
            print("  地理场景：%s 打标 %d 个点，候选 %d，失败 %d，已无坐标 %d，超出 --geotag-limit 跳过 %d"
                  % (s["locator"], s["geotagged"], s["candidates"], s["failed"],
                     s["no_coordinate"], s["skipped_by_limit"]))
        print("  拒猜 %d 组 -> %s" % (rep["refusals"], rep["refused_out"]))
        print("pipeline: nodes %d  edges %d" % (rep["nodes"], rep["edges"]))
        print("wrote %s (%.1f MB, streamed)" % (rep["out"], rep["bytes_written"] / 1e6))
        return 0

    if args.cmd == "clean":
        from . import clean as _clean
        import os as _os
        names = [x.strip() for x in args.graphs.split(",") if x.strip()]
        paths, missing = [], []
        for n in names:
            q = n if n.endswith(".json") else n + ".graph.json"
            (paths if _os.path.exists(q) else missing).append(q)
        if missing:
            print("  缺图，跳过：" + ", ".join(missing))
        g, refused, per = _clean.merge_graphs(paths)
        for src, c in per.items():
            print("  %-28s nodes %6d  edges %6d" % (src, c["nodes"], c["edges"]))
        dead = _clean.strip_symbol_labels(g)
        if dead:
            print("  剔除纯符号标签节点 %d 个" % len(dead))
        if args.tle:
            if "://" in args.tle:
                import urllib.request
                req = urllib.request.Request(args.tle, headers={"User-Agent": "entitygraph"})
                txt = urllib.request.urlopen(req, timeout=60).read().decode("utf-8", "ignore")
            else:
                txt = open(args.tle, encoding="utf-8", errors="ignore").read()
            st = _clean.attach_subpoints(g, txt)
            print("  星下点：命中 %d 节点，TLE 未匹配 %d，传播失败 %d"
                  % (st["matched_nodes"], st["tle_unmatched"], st["propagation_errors"]))
        if not args.no_geocode:
            gz = _clean.load_gazetteer(args.gazetteer or None)
            st = _clean.geocode_cities(g, gz)
            print("  城市坐标：唯一命中 %d，按行政区 %d，拒猜 %d，地名表没有 %d"
                  % (st["unique"], st["by_region"], st["refused_ambiguous"],
                     st["not_in_gazetteer"]))
        for q in (args.refused, args.out):
            d = _os.path.dirname(q)
            if d:
                _os.makedirs(d, exist_ok=True)
        with open(args.refused, "w", encoding="utf-8") as f:
            json.dump({"refusals": refused}, f, ensure_ascii=False, indent=1)
        print("  拒猜 %d 组写入 %s" % (len(refused), args.refused))
        st = g.stats()
        print("clean: nodes %d  edges %d" % (st["nodes"], st["edges"]))
        print("kinds: " + "  ".join("%s=%d" % kv for kv in sorted(st["by_kind"].items())))
        print("rels: " + "  ".join("%s=%d" % kv for kv in sorted(st["by_rel"].items())))
        for n in getattr(g, "_notes", []):
            print("  ! %-24s %-16s %s" % (n.get("source", "?"), n.get("what", "?"),
                                           (n.get("error") or "")[:90]))
        size = _clean.dump_graph(g, args.out)
        print("wrote %s (%.1f MB, streamed)" % (args.out, size / 1e6))
        return 0

    if args.cmd == "ask":
        from . import clean as _clean
        from . import query as _q
        g = _clean.load_graph(args.graph)
        a = args.args or []
        if args.what == "per-country":
            rep = _q.satellites_by_country(g, top=args.top)
        elif args.what == "per-operator":
            rep = _q.satellites_by_operator(g, top=args.top)
        elif args.what == "banks":
            rep = _q.banks_by_state(g, top=args.top)
        elif args.what == "board":
            rep = _q.board_members(g, a[0] if a else "脑机接口")
        elif args.what == "issuer":
            rep = _q.issuer_evidence(g, a[0] if a else "脑机接口", limit=args.top)
        elif args.what == "profile":
            rep = _q.profile(g, a[0] if a else "")
        elif args.what == "media":
            from . import media as _media
            rep = _media.media_report(k=args.top)
            print(rep)
            return 0
        elif args.what == "medium":
            from . import media as _media
            from . import query as _q2
            rep = _q2.medium_profile(g, a[0] if a else "", limit=args.top)
        else:
            rep = _q.path(g, a[0] if a else "", a[1] if len(a) > 1 else "",
                          int(a[2]) if len(a) > 2 else 6)
        if args.format == "json":
            print(json.dumps(rep, ensure_ascii=False, indent=1, default=str))
            return 0
        if "error" in rep:
            print(rep["error"]);
            return 1
        if "with_announcements" in rep:
            print(rep["question"])
            print("  成分 %d，有市值 %d，有公告证据 %d，合计市值 %.1f 亿"
                  % (rep["population"], rep["with_figures"], rep["with_announcements"],
                     rep["total_mcap_yi"]))
            for r in rep["rows"]:
                print("   %-14s %-7s 市值 %8s 亿 PE %8s 公告 %d 条"
                      % (str(r["label"])[:14], r["code"], r["mcap_yi"], r["pe_ttm"],
                         r["announcement_count"]))
                for tx in r["announcements"]:
                    print("        · " + str(tx)[:88])
            print("  注：" + rep["note"])
        elif "board" in rep:
            print(rep["question"] + "：成分 %d，其中有市值 %d，合计 %.1f 亿"
                  % (rep["population"], rep["with_figures"], rep["total_mcap_yi"]))
            for lab, code, mcap, pe, flow in rep["rows"][:15]:
                print("   %-16s %-8s 市值 %8s 亿  PE %7s  主力净流入 %s"
                      % (str(lab)[:16], str(code), mcap, pe, flow if flow is not None else "-"))
            print("  注：" + rep["note"])
        elif "rows" in rep:
            print(rep.get("question", ""))
            print("  分母：%s 个实体，已归类 %s，未归类 %s"
                  % (rep["population"], rep["classified"], rep["unclassified"]))
            for row in rep["rows"]:
                print("   " + "  ".join(str(x) for x in row))
            for k in ("total_assets_thousand_usd", "total_mcap_yi", "note"):
                if k in rep:
                    print("  %s: %s" % (k, rep[k]))
        elif rep.get("connected") is not None:
            if not rep.get("connected"):
                print("不连通（上限 %s 跳）：%s -> %s" % (rep["hop_limit"], rep["a"], rep["b"]))
            else:
                print("%d 跳：" % rep["hops"] + " -> ".join(rep["chain"]))
        else:
            print("[%s] %s  度数 %d" % (rep["kind"], rep["label"], rep["degree"]))
            for grp, items in rep["groups"].items():
                print("  %-26s %s" % (grp, ", ".join(str(x) for x in items[:8])))
        return 0


    if args.cmd == "connect":
        from . import bridge as _bridge
        from . import clean as _clean
        g = _clean.load_graph(args.graph)
        names = _bridge.iso_name_index(_bridge.load_iso_rows())
        rep = _bridge.connect(g, iso_names=names,
                              satellites=not args.no_satellites,
                              operators=not args.no_operators,
                              countries=not args.no_countries,
                              listings=not args.no_listings)
        if args.format == "json":
            print(json.dumps(rep, ensure_ascii=False, indent=1, default=str))
            return 0
        b, a = rep["before"], rep["after"]
        print("连岛前：分量 %d，最大分量 %d（%.1f%%），孤立点 %d，边 %d"
              % (b["components"], b["largest"], b["largest_share"], b["isolated"], rep["edges_before"]))
        for name, key in (("国家身份归一", "country_identity"), ("卫星->国家", "satellite_country"),
                          ("卫星->运营商", "satellite_operator"), ("A股->上市地", "listed_country"), ("同代码发行人归一", "issuer_identity")):
            if key in rep:
                print("  %-14s %s" % (name, json.dumps(rep[key], ensure_ascii=False)))
        print("连岛后：分量 %d，最大分量 %d（%.1f%%），孤立点 %d"
              % (a["components"], a["largest"], a["largest_share"], a["isolated"]))
        print("  最大分量构成 %s" % (a["top"],))
        print("  新增边 %d（%d -> %d），密度 %.3e"
              % (rep["edges_added"], rep["edges_before"], rep["edges_after"], rep["density_after"]))
        out = args.out or args.graph
        size = _clean.dump_graph(g, out)
        print("wrote %s (%.1f MB, streamed)" % (out, size / 1e6))
        return 0

    if args.cmd == "banking":
        from .banking import build_currency_graph
        g = build_currency_graph(limit=args.limit, rates=not args.no_rates,
                                 banks=not args.no_banks, products=not args.no_products)
        if args.format == "lines":
            out = g.dumps_lines()
        else:
            st = g.stats()
            lines = [f"nodes {st['nodes']}  edges {st['edges']}",
                     "kinds: " + ", ".join(f"{k}={v}" for k, v in
                                           sorted(st["by_kind"].items(), key=lambda x: -x[1])),
                     "rels:  " + ", ".join(f"{k}={v}" for k, v in
                                           sorted(st["by_rel"].items(), key=lambda x: -x[1])),
                     "sources:"]
            lines += [f"  {n['source']:<24} {n['what']:<6} {n['error'][:70]}"
                      for n in getattr(g, "_notes", [])]
            out = "\n".join(lines)
        open(args.out, "w", encoding="utf-8").write(g.to_json() if hasattr(g, "to_json") else json.dumps(g.to_dict(), ensure_ascii=False))
        print(out)
        print(f"wrote {args.out}")
        return 0

    if args.cmd == "query":
        blob = json.load(open(args.graph, encoding="utf-8"))
        nodes = {n["key"]: n for n in blob["nodes"]}
        edges = blob["edges"]
        if args.what == "banks":
            rows = [(n["attrs"].get("asset") or 0, n) for n in blob["nodes"] if n["kind"] == "bank"]
            rows.sort(key=lambda r: -r[0])
            print("asset (thousand USD)  name  state  holding company")
            parent = {e["src"]: e["attrs"].get("name") or e["dst"]
                      for e in edges if e["rel"] == "subsidiary_of"}
            for a, n in rows[:args.top]:
                hc = (parent.get(n["key"]) or "")[:26]
                print(f"{a:>20,}  {n['label'][:38]:<38}  {n['attrs'].get('stalp',''):<3} {hc}")
        elif args.what == "products":
            for n in [x for x in blob["nodes"] if x["kind"] == "bank_product"][:args.top]:
                print(f"{n['key'][:46]:<46} {str(n['attrs'].get('segment'))[:20]:<20} {n['label'][:56]}")
        elif args.what == "currencies":
            for n in [x for x in blob["nodes"] if x["kind"] == "currency"][:args.top]:
                cs = n["attrs"].get("countries") or []
                print(f"{n['attrs'].get('alpha_code',''):<4} {n['label'][:38]:<38} minor={n['attrs'].get('minor_units')} countries={len(cs)}")
        elif args.what == "countries":
            for n in [x for x in blob["nodes"] if x["kind"] == "country"][:args.top]:
                print(f"{n['key'][:40]:<40} {n['label'][:40]}")
        elif args.what == "rates":
            want = args.country
            shown = 0
            for e in edges:
                if e["rel"] != "offered_in" or "rate" not in e["attrs"]:
                    continue
                if want and want not in e["dst"]:
                    continue
                src = nodes.get(e["src"], {})
                print(f"{e['attrs']['rate']:>7}%  {e['attrs'].get('period','')}  {src.get('label','')[:58]} @ {e['dst']}")
                shown += 1
                if shown >= args.top:
                    break
        return 0

    if args.cmd == "history":
        return _history(args)

    if args.cmd == "search":
        from .model import Graph, Node, Edge
        blob = json.load(open(args.graph, encoding="utf-8"))
        g = Graph()
        for n in blob["nodes"]:
            g.add_node(Node(**n))
        for e in blob["edges"]:
            g.add_edge(Edge(**e))
        for m in Resolver(g).candidates(args.query, threshold=0.3):
            print(f"{m.score:.2f}  {m.key}  {m.label}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
