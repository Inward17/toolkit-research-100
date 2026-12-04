# Live smoke run: `agent/research.py` on Gemini (2026-11-24)

Proves the standalone agent runs end to end with real keys: the LLM calls `web_search` / `read_page` (Firecrawl), returns schema records, a verifier pass challenges them, and the result is scored against the gold labels.

| Stage | Model | Apps | Tool calls | Result vs gold (18 field judgments) |
|---|---|---|---|---|
| Pass 2 research | gemini-2.5-flash | HubSpot, Front, Shopify | 6 / 8 / 9 | 13/18 = **72.2%** |
| Pass 3 verifier | gemini-3-flash-preview | same 3 | 4 / 6 / 6 | 14/18 = **77.8%** |
| Loop 1 evidence check | (no LLM) | same 3 | – | 14/14 quotes found on the cited page |

The verifier's changes:
- HubSpot auth: `api_key` (legacy, retired in 2022) changed to `bearer_token` (private app token). Correct fix.
- Front: `official_mcp` changed from beta to yes.
- Shopify: MCP note rewritten (Dev MCP is official; the merchant MCP is "coming soon").

Still wrong after verification: HubSpot MCP (still `beta`, citing an old beta changelog), Front verdict/blocker (marked app review, but its free developer environment needs none), and Shopify auth (includes `api_key`).

## Limits hit
- On the Gemini free tier, `gemini-2.5-flash` allows **20 requests per day**. Pass 2 for Amazon SP-API, Xero and YouTube Transcript hit `429 RESOURCE_EXHAUSTED`. The runner logged the failure and moved on, and those batches will resume on re-run. Pro models have a free-tier quota of 0.
- 3 apps is a smoke test, not an accuracy estimate. The published 97% (`data/accuracy.json`) comes from the full 100-app Claude Code run; this Gemini Flash run is cheaper and less accurate.

Every output file has a `.trace.json` next to it listing every search query and page read. Reproduce with:
```
python agent/research.py pass2 --ids 2,14,41 --out runs/smoke
python agent/research.py pass3 --ids 2,14,41 --out runs/smoke
python agent/check_evidence.py runs/smoke/pass3 runs/smoke/check.json
python agent/score.py runs/smoke
```
