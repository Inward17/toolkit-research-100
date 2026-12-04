"""Stage 0: which apps already have a Composio toolkit, and what does Composio say about their auth?

With COMPOSIO_API_KEY set, uses the Composio SDK (`toolkits.get(slug)`), which also returns
the toolkit's managed auth schemes and tool count, an independent cross-check on the
agent's auth findings. Without a key, falls back to probing composio.dev/toolkits/<slug>
(HTTP 200 = exists, 404 = not).

Writes data/composio_catalog.json: {app_id: slug | null}
       data/composio_sdk.json:     {app_id: {slug, tools_count, auth_schemes}}  (SDK mode only)
"""
import json, os, re, sys
from concurrent.futures import ThreadPoolExecutor
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
apps = json.load(open(os.path.join(ROOT, "data/apps.json")))

# Slug spellings that differ from the app name (found by checking the catalog).
EXTRA = {
    "WhatsApp Business": ["whatsapp"], "Meta Ads": ["metaads", "facebook"],
    "LinkedIn Ads": ["linkedin"], "Google Ads": ["googleads"], "Lark (Larksuite)": ["lark", "larksuite"],
    "Magento (Adobe Commerce)": ["magento"], "Amazon Selling Partner": ["amazon", "amazon_selling_partner"],
    "Salesforce Commerce Cloud": ["salesforce_commerce_cloud"], "Threads (Meta)": ["threads"],
    "Monday.com": ["monday"], "Zoho CRM": ["zoho", "zoho_crm"], "Zoho Cliq": ["zoho_cliq"],
    "MongoDB Atlas": ["mongodb", "mongodb_atlas"], "Otter AI": ["otter", "otter_ai"],
    "YouTube Transcript": ["youtube", "youtube_transcript"], "Mermaid CLI": ["mermaid"],
    "Help Scout": ["helpscout", "help_scout"], "Bright Data": ["brightdata", "bright_data"],
    "Waterfall.io": ["waterfall"], "systeme.io": ["systeme", "systeme_io"],
    "SE Ranking": ["seranking", "se_ranking"], "GoHighLevel": ["highlevel"], "Paygent Connect": ["paygent"],
}


def candidates(name):
    base = re.sub(r"\(.*?\)", "", name).strip().lower()
    out = EXTRA.get(name, []) + [re.sub(r"[^a-z0-9]", "", base), re.sub(r"[^a-z0-9]+", "_", base).strip("_")]
    return list(dict.fromkeys(out))


def check_http(app):
    for slug in candidates(app["name"]):
        try:
            if requests.get(f"https://composio.dev/toolkits/{slug}", timeout=20).status_code == 200:
                return app["id"], {"slug": slug}
        except requests.RequestException:
            pass
    return app["id"], None


def make_sdk_check(client):
    from composio_client import NotFoundError   # raised by toolkits.get for an unknown slug

    def check_sdk(app):
        for slug in candidates(app["name"]):
            try:
                t = client.toolkits.get(slug=slug)
            except NotFoundError:
                continue
            return app["id"], {"slug": t.slug, "tools_count": int(t.meta.tools_count or 0),
                               "auth_schemes": list(t.composio_managed_auth_schemes or [])}
        return app["id"], None
    return check_sdk


if __name__ == "__main__":
    key = os.environ.get("COMPOSIO_API_KEY")
    if key:
        from composio import Composio
        fn, mode = make_sdk_check(Composio(api_key=key)), "sdk"
    else:
        fn, mode = check_http, "http"
    with ThreadPoolExecutor(8) as ex:
        res = dict(ex.map(fn, apps))
    ids = sorted(res)
    json.dump({str(i): (res[i] or {}).get("slug") for i in ids},
              open(os.path.join(ROOT, "data/composio_catalog.json"), "w"), indent=1)
    if mode == "sdk":
        json.dump({str(i): res[i] for i in ids}, open(os.path.join(ROOT, "data/composio_sdk.json"), "w"), indent=1)
    print(f"[{mode}] {sum(v is not None for v in res.values())} of {len(res)} have a Composio toolkit", file=sys.stderr)
