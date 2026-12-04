"""Toolkit research agent: standalone, reproducible version of the pipeline.

    pass1  recall-only draft (no tools)          -> <out>/pass1/
    pass2  web-grounded research (Firecrawl)     -> <out>/pass2/
    pass3  adversarial verifier (Firecrawl)      -> <out>/pass3/

Every pass uses the prompt files in prompts/ verbatim: the same instructions the
published Claude Code run followed. The LLM is pluggable:
    GEMINI_API_KEY set     -> Google Gemini (google-genai SDK, automatic function calling)
    otherwise              -> Claude (anthropic SDK tool runner)
Tools given to the model: web_search + read_page (Firecrawl REST).

    pip install google-genai anthropic requests
    python agent/research.py pass2 --ids 2,14,41 --out runs/smoke
    python agent/research.py pass3 --ids 2,14,41 --out runs/smoke
"""
import argparse, json, os, re, sys, time
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FC = "https://api.firecrawl.dev/v2"
PROVIDER = "gemini" if os.environ.get("GEMINI_API_KEY") else "claude"
MODEL = os.environ.get("RESEARCH_MODEL", "gemini-flash-latest" if PROVIDER == "gemini" else "claude-opus-5-5")
TRACE = []   # tool calls made in the current batch, saved next to the output for auditing


def _fc(path, body):
    r = requests.post(f"{FC}/{path}", json=body, timeout=90,
                      headers={"Authorization": f"Bearer {os.environ['FIRECRAWL_API_KEY']}"})
    r.raise_for_status()
    return r.json().get("data", {})


def web_search(query: str) -> str:
    """Search the web. Returns the top results as a JSON list of {title, url, description}.

    Args:
        query: Search query, e.g. "Pipedrive API authentication OAuth".
    """
    TRACE.append({"tool": "web_search", "arg": query})
    try:
        data = _fc("search", {"query": query, "limit": 6})
    except requests.RequestException as e:
        return f"search failed: {e}"
    hits = data.get("web", []) if isinstance(data, dict) else data
    return json.dumps([{k: h.get(k) for k in ("title", "url", "description")} for h in hits][:6])


def read_page(url: str) -> str:
    """Fetch a page (JavaScript rendered) and return its main content as markdown, cut to 12k characters.

    Args:
        url: Absolute URL of the page to read.
    """
    TRACE.append({"tool": "read_page", "arg": url})
    try:
        md = _fc("scrape", {"url": url, "formats": ["markdown"], "onlyMainContent": True}).get("markdown", "")
    except requests.RequestException as e:
        return f"fetch failed: {e}"
    return md[:12000] or "(empty page)"


def prompt(name):
    return open(os.path.join(ROOT, "prompts", name), encoding="utf-8").read()


def extract_json(text):
    m = re.search(r"\[.*\]", text or "", re.S)
    if not m:
        raise ValueError("no JSON array in model output")
    return json.loads(m.group(0))


def call_gemini(system, user, use_tools):
    from google import genai
    from google.genai import types
    os.environ.pop("GOOGLE_API_KEY", None)   # SDK prefers it over the explicit key otherwise
    client = genai.Client(api_key=os.environ["GEMINI_API_KEY"])
    cfg = types.GenerateContentConfig(
        system_instruction=system,
        tools=[web_search, read_page] if use_tools else None,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(maximum_remote_calls=60),
    )
    for attempt in range(4):           # retry transient 429/5xx
        try:
            return client.models.generate_content(model=MODEL, contents=user, config=cfg).text
        except Exception as e:          # google-genai raises errors.APIError subclasses
            code = getattr(e, "code", None)
            if code in (429, 500, 503) and attempt < 3:
                time.sleep(20 * (attempt + 1))
                continue
            raise


def call_claude(system, user, use_tools):
    import anthropic
    from anthropic import beta_tool
    client = anthropic.Anthropic()
    if not use_tools:
        msg = client.messages.create(model=MODEL, max_tokens=16000, system=system,
                                     messages=[{"role": "user", "content": user}])
        return "".join(b.text for b in msg.content if b.type == "text")
    runner = client.beta.messages.tool_runner(
        model=MODEL, max_tokens=32000, system=system, max_iterations=60,
        tools=[beta_tool(web_search), beta_tool(read_page)],
        messages=[{"role": "user", "content": user}],
    )
    final = runner.until_done()
    return "".join(b.text for b in final.content if b.type == "text")


def run_pass(stage, items):
    system = prompt("schema.md") + "\n\n" + prompt({"pass1": "pass1_recall.md", "pass2": "pass2_grounded.md",
                                                    "pass3": "pass3_verify.md"}[stage])
    system += ("\n\nTool names in this harness: `web_search` (search) and `read_page` (scrape). "
               "Write nothing to disk: return the JSON array as your final message, with no other text.")
    call = call_gemini if PROVIDER == "gemini" else call_claude
    return extract_json(call(system, json.dumps(items, indent=1), use_tools=stage != "pass1"))


def parse_ids(spec, apps):
    if spec == "all":
        return [a["id"] for a in apps]
    out = []
    for part in spec.split(","):
        lo, _, hi = part.partition("-")
        out += range(int(lo), int(hi or lo) + 1)
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stage", choices=["pass1", "pass2", "pass3"])
    ap.add_argument("--ids", default="all")
    ap.add_argument("--batch", type=int, default=1, help="apps per model call")
    ap.add_argument("--out", default="runs/latest", help="output root (keeps published data/ untouched)")
    a = ap.parse_args()

    apps = json.load(open(os.path.join(ROOT, "data/apps.json")))
    ids = parse_ids(a.ids, apps)
    out_root = os.path.join(ROOT, a.out)
    if a.stage == "pass3":   # verifier consumes this run's pass-2 records
        src = {}
        d = os.path.join(out_root, "pass2")
        for f in sorted(os.listdir(d)):
            if f.endswith(".json") and not f.endswith(".trace.json"):
                for r in json.load(open(os.path.join(d, f), encoding="utf-8")):
                    src[r["id"]] = r
        items_all = [src[i] for i in ids if i in src]
    else:
        items_all = [x for x in apps if x["id"] in ids]

    out_dir = os.path.join(out_root, a.stage)
    os.makedirs(out_dir, exist_ok=True)
    print(f"provider={PROVIDER} model={MODEL} stage={a.stage} apps={len(items_all)}", file=sys.stderr)
    for k in range(0, len(items_all), a.batch):
        chunk = items_all[k:k + a.batch]
        lo, hi = chunk[0]["id"], chunk[-1]["id"]
        path = os.path.join(out_dir, f"run_{lo:03d}_{hi:03d}.json")
        if os.path.exists(path):          # resume: skip finished batches
            continue
        TRACE.clear()
        t0 = time.time()
        try:
            recs = run_pass(a.stage, chunk)
        except Exception as e:            # leave the batch for a re-run, keep going
            print(f"[{lo}-{hi}] failed: {type(e).__name__}: {e}", file=sys.stderr)
            continue
        json.dump(recs, open(path, "w", encoding="utf-8"), indent=1)
        json.dump({"model": MODEL, "seconds": round(time.time() - t0), "tool_calls": TRACE},
                  open(path.replace(".json", ".trace.json"), "w", encoding="utf-8"), indent=1)
        print(f"[{lo}-{hi}] {len(recs)} records, {len(TRACE)} tool calls, {time.time() - t0:.0f}s -> {path}",
              file=sys.stderr)


if __name__ == "__main__":
    main()
