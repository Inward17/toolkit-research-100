"""OAuth setup-guide agent.

Given an app name or website, it:
  1. searches the web (Firecrawl) for the provider's OAuth-app, review and scope docs
  2. reads the best pages (official docs first, at most 2 third-party pages)
  3. checks Composio: is there a managed OAuth app for this toolkit?
  4. asks an LLM to write a guide in a fixed schema, with a source + exact quote per fact
  5. probes the provider: developer portal reachable? authorize endpoint live? OIDC discovery?
  6. checks every quote against the page it cites; unmatched facts are marked unverified
and saves docs/guides/<slug>.json.

CLI:  python agent/guide_agent.py "Notion"            (or a URL: https://www.notion.so)
Env:  FIRECRAWL_API_KEY, GEMINI_API_KEY (or ANTHROPIC_API_KEY), optional COMPOSIO_API_KEY
"""
import datetime, json, os, re, sys, time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlparse, urlencode
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
GUIDES = os.path.join(ROOT, "docs", "guides")
FC = "https://api.firecrawl.dev/v2"
UA = {"User-Agent": "Mozilla/5.0 (oauth-guide-agent)"}
COMPOSIO_CALLBACK = "https://backend.composio.dev/api/v3/toolkits/auth/callback"
THIRD_PARTY_OK = ("nango.dev", "composio.dev", "stackoverflow.com", "medium.com", "dev.to", "reddit.com")
SKIP_HOSTS = ("youtube.com", "facebook.com", "linkedin.com/posts", "x.com", "twitter.com", "pinterest.")
PAGE_CHARS = 14000
GEMINI_MODELS = [m for m in [os.environ.get("RESEARCH_MODEL"), "gemini-3-flash-preview",
                             "gemini-2.5-flash", "gemini-flash-lite-latest"] if m]


def slugify(s):
    return re.sub(r"[^a-z0-9]+", "-", s.lower()).strip("-")


def words(s):
    return re.findall(r"[a-z0-9]+", (s or "").lower())


# ---------------------------------------------------------------- web
def fc(path, body, timeout=60):
    for attempt in range(4):   # free Firecrawl plans cap concurrency: back off on 429
        r = requests.post(f"{FC}/{path}", json=body, timeout=timeout,
                          headers={"Authorization": f"Bearer {os.environ['FIRECRAWL_API_KEY']}"})
        if r.status_code != 429:
            break
        time.sleep(3 * (attempt + 1))
    r.raise_for_status()
    return r.json().get("data", {})


def search(q, limit=6):
    try:
        return fc("search", {"query": q, "limit": limit}).get("web", [])
    except requests.RequestException:
        return []


def scrape(url):
    try:
        d = fc("scrape", {"url": url, "formats": ["markdown"], "onlyMainContent": True}, timeout=90)
        return d.get("markdown", ""), d.get("metadata", {}).get("title", url)
    except requests.RequestException as e:
        return "", f"error: {type(e).__name__}"


def pick_sources(name, results, domain=None, n_official=6, n_third=2):
    tokens = [t for t in words(name) if len(t) >= 3] or words(name)
    if not domain:   # brand host != app name (Outlook -> microsoft.com): use the commonest non-third-party host
        hosts = [".".join(urlparse(r["url"]).netloc.lower().split(".")[-2:]) for r in results]
        hosts = [h for h in hosts if not any(t in h for t in THIRD_PARTY_OK + SKIP_HOSTS)]
        if hosts and not any(t in h for h in hosts for t in tokens):
            domain = max(set(hosts), key=hosts.count)
    seen, official, third = set(), [], []
    for r in results:
        url = r["url"].split("#")[0]
        host = urlparse(url).netloc.lower()
        if url in seen or any(s in url for s in SKIP_HOSTS):
            continue
        seen.add(url)
        hit = (domain and domain in host) or any(t in host.replace("-", "") for t in tokens)
        score = sum(k in url.lower() for k in ("oauth", "auth", "app", "review", "publish", "verif", "scope"))
        key = (r.get("rank", 0), -score)   # round-robin: each search's best page before any second-best
        if hit:
            official.append((key, url))
        elif any(h in host for h in THIRD_PARTY_OK):
            third.append((key, url))
    official = [u for _, u in sorted(official)][:n_official]
    third = [u for _, u in sorted(third)][:n_third]
    return official, third


# ---------------------------------------------------------------- composio
def composio_status(name):
    """Does Composio ship a managed OAuth app for this toolkit? (SDK when a key is set)
    Tries the joined name, then the last and first word: 'Google Gmail' -> googlegmail, gmail, google."""
    w = [x for x in words(name) if x]
    slugs = list(dict.fromkeys(["".join(w)] + ([w[-1], w[0]] if len(w) > 1 else [])))
    out = {"toolkit": slugs[0], "checked": False}
    if not os.environ.get("COMPOSIO_API_KEY"):
        return out
    from composio import Composio
    client = Composio(api_key=os.environ["COMPOSIO_API_KEY"])
    for slug in slugs:
        try:
            tk = client.toolkits.get(slug=slug)
        except Exception:                        # NotFoundError when no toolkit has that slug
            continue
        schemes = [str(s) for s in (getattr(tk, "composio_managed_auth_schemes", None) or [])]
        return {"toolkit": slug, "checked": True, "exists": True, "managed_schemes": schemes,
                "managed_oauth": any("OAUTH" in s.upper() for s in schemes)}
    return out | {"checked": True, "exists": False, "managed_oauth": False}


# ---------------------------------------------------------------- llm
def call_llm(prompt, on_retry=lambda msg: None):
    if os.environ.get("GEMINI_API_KEY"):
        os.environ.pop("GOOGLE_API_KEY", None)
        from google import genai
        from google.genai import types
        client = genai.Client(api_key=os.environ["GEMINI_API_KEY"],
                              http_options=types.HttpOptions(timeout=150_000))   # ms; a hung call falls through to the next model
        last = None
        for rnd in range(3):                     # Gemini 503s come in waves: cycle the models, waiting longer each round
            for model in GEMINI_MODELS:
                try:
                    r = client.models.generate_content(
                        model=model, contents=prompt,
                        config=types.GenerateContentConfig(response_mime_type="application/json", temperature=0.2,
                                                           max_output_tokens=16000))   # stops runaway output
                    return json.loads(r.text), model
                except json.JSONDecodeError as e:
                    last = e
                except Exception as e:           # 429 quota / 503 overload / timeout: next model
                    last = e
                    on_retry(f"{model} unavailable ({str(e)[:40]}), trying the next model")
            if rnd < 2:
                on_retry(f"All models busy; waiting {20 * (rnd + 1)}s before retrying")
                time.sleep(20 * (rnd + 1))
        raise RuntimeError(f"all Gemini models failed: {str(last)[:200]}")
    import anthropic
    model = os.environ.get("RESEARCH_MODEL", "claude-sonnet-5-5")
    r = anthropic.Anthropic().messages.create(model=model, max_tokens=8000,
                                              messages=[{"role": "user", "content": prompt}])
    text = r.content[0].text
    return json.loads(text[text.find("{"): text.rfind("}") + 1]), model


# ---------------------------------------------------------------- probes
def probe_portal(url):
    if not url:
        return None
    try:
        r = requests.get(url, headers=UA, timeout=20, allow_redirects=True)
        final = r.url
        login = bool(re.search(r"login|signin|sign-in|sign_in|auth|account", urlparse(final).path + urlparse(final).netloc))
        return {"check": "Developer portal reachable", "url": url, "status": r.status_code, "final_url": final,
                "result": "pass" if r.status_code < 400 else "fail",
                "detail": ("redirects to sign-in: you need an account" if login and final != url
                           else f"HTTP {r.status_code}")}
    except requests.RequestException as e:
        return {"check": "Developer portal reachable", "url": url, "result": "fail", "detail": type(e).__name__}


def probe_authorize(url):
    """Call the authorize endpoint with a fake client_id. A provider error page (not a 404/5xx) shows the endpoint is live."""
    if not url or not url.startswith("http"):
        return None
    q = urlencode({"client_id": "guide-agent-probe", "response_type": "code",
                   "redirect_uri": COMPOSIO_CALLBACK, "state": "probe"})
    full = url + ("&" if "?" in url else "?") + q
    try:
        r = requests.get(full, headers=UA, timeout=20, allow_redirects=False)
        live = r.status_code < 500 and r.status_code != 404
        loc = r.headers.get("Location", "")
        return {"check": "Authorize endpoint answers", "url": url, "status": r.status_code,
                "result": "pass" if live else "fail",
                "detail": f"HTTP {r.status_code}" + (f", redirects to {urlparse(loc).netloc or loc[:60]}" if loc else "")
                          + " for a fake client_id (expected: an error or sign-in, not a 404)"}
    except requests.RequestException as e:
        return {"check": "Authorize endpoint answers", "url": url, "result": "fail", "detail": type(e).__name__}


def probe_oidc(authorize_url, token_url):
    if not authorize_url:
        return None
    p = urlparse(authorize_url)
    candidates = [f"{p.scheme}://{p.netloc}/.well-known/openid-configuration"]
    for u in candidates:
        try:
            r = requests.get(u, headers=UA, timeout=15)
            if r.status_code == 200 and "authorization_endpoint" in r.text:
                d = r.json()
                same = token_url and d.get("token_endpoint", "").rstrip("/") == token_url.rstrip("/")
                return {"check": "OIDC discovery document", "url": u, "result": "pass",
                        "detail": f"token_endpoint {d.get('token_endpoint')}" +
                                  (" matches the guide" if same else " (differs from the guide's token URL: check it)"),
                        "scopes_supported": (d.get("scopes_supported") or [])[:20]}
        except (requests.RequestException, ValueError):
            pass
    return {"check": "OIDC discovery document", "url": candidates[0], "result": "none",
            "detail": "no OpenID discovery document (normal for plain OAuth 2.0 providers)"}


# ---------------------------------------------------------------- verification
def overlap(quote, text):
    q = words(quote)
    if len(q) < 3:
        return 0.0
    t = set(words(text))
    return sum(w in t for w in q) / len(q)


def verify(guide, sources):
    """Mark each fact verified if its quote appears (>=80% of words) on the cited page, else on any page."""
    texts = {s["id"]: s["text"] for s in sources}
    tally = {"verified": 0, "other_source": 0, "unverified": 0}
    for key in ("stages", "requirements", "gates", "blockers", "nuances", "scopes"):
        for item in guide.get(key, []) or []:
            if not isinstance(item, dict):
                continue
            src, quote = item.get("src", ""), item.get("quote", "")
            if overlap(quote, texts.get(src, "")) >= 0.8:
                item["check"] = "verified"
            elif any(overlap(quote, t) >= 0.8 for t in texts.values()):
                item["check"] = "other_source"
            else:
                item["check"] = "unverified"
            tally[item["check"]] += 1
    return tally


# ---------------------------------------------------------------- pipeline
def generate(query, emit=lambda kind, msg, **d: print(f"[{kind}] {msg}", flush=True)):
    t0 = time.time()
    domain = None
    if re.match(r"^(https?://)?[\w.-]+\.[a-z]{2,}(/.*)?$", query.strip()):
        domain = urlparse(query if "://" in query else "https://" + query).netloc.lower().removeprefix("www.")
        name = domain.split(".")[0].capitalize()
    else:
        name = query.strip()
    emit("start", f"Investigating {name}")

    queries = [f"{name} OAuth app create client ID redirect URI developer documentation",
               f"{name} OAuth app review approval verification publish production",
               f"{name} OAuth scopes access token expiry refresh token",
               f"{name} app distribute to other users workspaces without marketplace listing unverified app limit",
               f"{name} OAuth scopes that require verification security assessment or partner approval",
               f"{name} developer changelog 2026 OAuth apps changes deprecation install limit",
               f"{name} OAuth app review how long did approval take"]
    if domain:
        queries.insert(0, f"site:{domain} OAuth")
    with ThreadPoolExecutor(4) as ex:
        results = [r | {"rank": i} for rs in ex.map(search, queries) for i, r in enumerate(rs)]
    for q in queries:
        emit("search", f"Searched: {q}")
    official, third = pick_sources(name, results, domain)
    if not official and not third:
        raise RuntimeError("No usable sources found. Try the app's website instead of its name.")

    urls = official + third
    for u in urls:
        emit("read", f"Reading {u}")
    with ThreadPoolExecutor(6) as ex:
        pages = list(ex.map(scrape, urls))
    sources = [{"id": f"S{i + 1}", "url": u, "title": t, "official": u in official, "text": md[:PAGE_CHARS]}
               for i, (u, (md, t)) in enumerate(zip(urls, pages)) if md]
    if not sources:
        raise RuntimeError("Could not read any source page (search or scrape failed). Try again in a minute.")
    emit("read", f"Read {len(sources)} pages ({sum(s['official'] for s in sources)} official)")

    emit("check", "Checking Composio for a managed OAuth app")
    composio = composio_status(name)

    prompt = (open(os.path.join(ROOT, "prompts", "guide.md"), encoding="utf-8").read()
              .replace("{app}", name).replace("{callback}", COMPOSIO_CALLBACK))
    prompt += "\n\nSOURCES\n" + "\n\n".join(
        f"[{s['id']}] {s['url']} ({'official' if s['official'] else 'third-party'})\n{s['text']}" for s in sources)
    emit("write", "Writing the guide from the sources")
    retry = lambda m: emit("write", m)
    guide, model = call_llm(prompt, retry)
    draft = {"difficulty": guide.get("difficulty"), "time": guide.get("time")}

    emit("critic", "Reviewing the draft: optional listings vs required approval, missing gates, inconsistencies")
    critic = (open(os.path.join(ROOT, "prompts", "critic.md"), encoding="utf-8").read()
              .replace("{app}", name).replace("{draft}", json.dumps(guide, ensure_ascii=False)))
    critic += "\n\nSOURCES\n" + "\n\n".join(f"[{s['id']}] {s['url']}\n{s['text']}" for s in sources)
    changes = []
    try:
        out, _ = call_llm(critic, lambda m: emit("critic", m))
        if isinstance(out.get("guide"), dict) and out["guide"].get("stages"):
            guide, changes = out["guide"], out.get("changes") or []
    except Exception as e:
        emit("critic", f"Critic step failed, keeping the draft ({str(e)[:80]})")
    for c in changes:
        emit("critic", f"Changed {c.get('field')}: {str(c.get('from'))[:60]} -> {str(c.get('to'))[:60]}")
    if not changes:
        emit("critic", "No changes")

    emit("probe", "Probing the developer portal and OAuth endpoints")
    with ThreadPoolExecutor(3) as ex:
        tests = [t for t in ex.map(lambda f: f(), [
            lambda: probe_portal(guide.get("developer_portal")),
            lambda: probe_authorize(guide.get("authorize_url")),
            lambda: probe_oidc(guide.get("authorize_url"), guide.get("token_url"))]) if t]
    for t in tests:
        emit("probe", f"{t['check']}: {t['result']} ({t['detail']})")

    tally = verify(guide, sources)
    emit("verify", f"Quotes checked: {tally['verified']} on the cited page, {tally['other_source']} on another page, "
                   f"{tally['unverified']} not found (marked unverified)")

    guide.update({
        "slug": slugify(name), "query": query,
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "generator": {"model": model, "seconds": round(time.time() - t0, 1), "searches": queries},
        "composio": composio, "composio_callback": COMPOSIO_CALLBACK,
        "draft": draft, "critic_changes": changes,
        "tests": [{**t, "by": "agent probe"} for t in tests],
        "evidence": tally,
        "sources": [{k: s[k] for k in ("id", "url", "title", "official")} for s in sources],
        "review": guide.get("review", {"status": "agent_only"}),
    })
    save(guide)
    emit("done", f"Guide ready in {guide['generator']['seconds']}s", slug=guide["slug"])
    return guide


def save(guide):
    os.makedirs(GUIDES, exist_ok=True)
    path = os.path.join(GUIDES, guide["slug"] + ".json")
    old = json.load(open(path, encoding="utf-8")) if os.path.exists(path) else {}
    if old.get("review", {}).get("status") == "human_reviewed" and guide["review"].get("status") != "human_reviewed":
        path = os.path.join(GUIDES, guide["slug"] + ".live.json")   # never overwrite a reviewed guide
        guide["slug"] += ".live"
    json.dump(guide, open(path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    build_index()


def build_index():
    rows = []
    for f in sorted(os.listdir(GUIDES)):
        if f.endswith(".json") and f != "index.json":
            g = json.load(open(os.path.join(GUIDES, f), encoding="utf-8"))
            rows.append({k: g.get(k) for k in ("slug", "app", "summary", "difficulty", "time", "generated_at")}
                        | {"managed": g.get("composio", {}).get("managed_oauth"),
                           "review": g.get("review", {}).get("status"),
                           "evidence": g.get("evidence")})
    json.dump(rows, open(os.path.join(GUIDES, "index.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    if sys.argv[1] == "--index":
        build_index()
    else:
        generate(" ".join(sys.argv[1:]))
