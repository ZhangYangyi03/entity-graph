"""HTTP with a cache, a timeout, and a UA that says who is asking.

SEC requires a User-Agent carrying a contact address; several of the other registries
throttle anonymous clients. One place sets that, so no caller can forget.
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import ssl
import urllib.error
import urllib.parse
import urllib.request

# Measured 2026-10-30 on this host: Python's default trust store here is a 57-cert bundle
# that rejects SIX (self-signed chain) and ECB (incomplete chain) with CERTIFICATE_VERIFY_FAILED,
# while certifi's 120-cert bundle accepts both. The failure is a property of the store, not
# of the servers, so the store is fixed once here instead of each caller disabling checks --
# turning verification off would be the same shape of mistake the SEC UA note warns about.
def _ssl_context() -> ssl.SSLContext:
    try:
        import certifi
    except ImportError:
        return ssl.create_default_context()
    return ssl.create_default_context(cafile=certifi.where())


SSL_CONTEXT = _ssl_context()

# SEC rejects (403) any User-Agent without a contact address, and does so on the very
# first request, so the default must carry one. Override with ENTITYGRAPH_UA, or set
# ENTITYGRAPH_CONTACT to put a different address in.
_CONTACT = os.environ.get("ENTITYGRAPH_CONTACT", "2936745@qq.com")
# Measured on 2026-10-23: SEC returns 403 for "entity-graph/0.1 (...; addr)" and for a
# browser UA, and 200 for "entity-graph/0.1 addr". It is the *shape* it rejects, not the
# presence of an address, so the default is the shape that works.
DEFAULT_UA = os.environ.get("ENTITYGRAPH_UA", f"entity-graph/0.1 {_CONTACT}")
CACHE_DIR = os.environ.get(
    "ENTITYGRAPH_CACHE",
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".cache"),
)


class FetchError(RuntimeError):
    pass


def _cache_path(url: str) -> str:
    h = hashlib.sha256(url.encode()).hexdigest()[:32]
    return os.path.join(CACHE_DIR, h + ".json")


def get(url: str, *, ttl: float = 86400.0, timeout: float = 30.0, headers: dict | None = None,
        raw: bool = False, retries: int = 2) -> str | dict:
    """GET with an on-disk cache.

    ttl seconds of freshness; a cache hit inside the window returns without touching the
    network. `raw=True` returns text (for HTML/CSV endpoints), otherwise JSON is parsed.
    """
    cp = _cache_path(url)
    if ttl > 0 and os.path.exists(cp) and time.time() - os.path.getmtime(cp) < ttl:
        with open(cp, encoding="utf-8") as f:
            blob = json.load(f)
        return blob["text"] if raw else blob["json"]

    h = {"User-Agent": DEFAULT_UA, "Accept": "*/*"}
    if headers:
        h.update(headers)

    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers=h)
            # SSL_CONTEXT must be passed explicitly: urlopen's default is Python's own
            # 57-cert store, which rejects NIH RePORTER with a self-signed-chain error.
            # Measured 2026-12-12: without this, POST /v2/projects/search fails and GET works;
            # with it, both work. Test stubs therefore have to accept **kw.
            with urllib.request.urlopen(req, timeout=timeout, context=SSL_CONTEXT) as r:
                text = r.read().decode("utf-8", "ignore")
            break
        except urllib.error.HTTPError as e:
            if e.code in (403, 404) or attempt == retries:
                raise FetchError(f"{e.code} {url}") from e
            last = e
        except Exception as e:  # timeouts, TLS resets
            if attempt == retries:
                raise FetchError(f"{type(e).__name__}: {e} <- {url}") from e
            last = e
        time.sleep(1.5 * (attempt + 1))
    else:  # pragma: no cover
        raise FetchError(str(last))

    parsed = None
    if not raw:
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError as e:
            raise FetchError(f"not JSON from {url}: {text[:120]!r}") from e

    if ttl > 0:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(cp, "w", encoding="utf-8") as f:
            json.dump({"url": url, "at": time.time(), "text": text, "json": parsed}, f,
                      ensure_ascii=False)
    return text if raw else parsed


def q(s: str) -> str:
    return urllib.parse.quote(s, safe="")



def post(url: str, payload: dict | list, *, ttl: float = 0.0, timeout: float = 30.0,
         headers: dict | None = None, retries: int = 1) -> dict:
    """POST JSON and parse the reply, under the same cache/UA/TLS rules as get().

    Several of the sources added for the BCI/biomedical graphs (OpenNeuro's GraphQL
    endpoint, NIH RePORTER, RCSB search) answer only to POST and reject a GET with 400.
    The cache key is url+body, so a repeat inside the TTL does not re-post.
    """
    body = json.dumps(payload).encode()
    cp = _cache_path(url + "|" + hashlib.sha256(body).hexdigest()[:16])
    if ttl > 0 and os.path.exists(cp) and time.time() - os.path.getmtime(cp) < ttl:
        with open(cp, encoding="utf-8") as f:
            return json.load(f)["json"]

    h = {"User-Agent": DEFAULT_UA, "Accept": "application/json",
         "Content-Type": "application/json"}
    if headers:
        h.update(headers)

    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, data=body, headers=h, method="POST")
            with urllib.request.urlopen(req, timeout=timeout, context=SSL_CONTEXT) as r:
                text = r.read().decode("utf-8", "ignore")
            break
        except urllib.error.HTTPError as e:
            if e.code in (400, 403, 404) or attempt == retries:
                raise FetchError("%d %s" % (e.code, url)) from e
            last = e
        except Exception as e:
            if attempt == retries:
                raise FetchError("%s: %s <- %s" % (type(e).__name__, e, url)) from e
            last = e
        time.sleep(1.5 * (attempt + 1))
    else:  # pragma: no cover
        raise FetchError(str(last))

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as e:
        raise FetchError("not JSON from %s: %r" % (url, text[:120])) from e

    if ttl > 0:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(cp, "w", encoding="utf-8") as f:
            json.dump({"url": url, "at": time.time(), "text": text, "json": parsed}, f,
                      ensure_ascii=False)
    return parsed
