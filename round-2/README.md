# OAuth App Setup Guides

Look up an app and see how long it will take before **your users** can connect it to your AI agent, what the provider will ask for, which approvals are required and which are optional, and what an agent can do for you. If the app isn't in the library, an agent researches it and writes a guide live.

- **Library (static, shareable):** https://inward17.github.io/toolkit-research-100/round-2/docs/
- **Live generation:** run locally (below). The hosted copy is read-only because it has no server to hold API keys.

## What a guide gives you

- **Three times:** your hands-on time, time to a first test connection, and time until *any* user can connect, including review waits.
- **Difficulty:**
  - easy: self-serve, no review;
  - moderate: short review or admin consent;
  - hard: mandatory review lasting days to weeks;
  - very hard: security assessment, partner program or paid tier.
- **Approval gates**, each marked *required* or *optional*. Treating an optional marketplace listing as a required review was the most common mistake.
- **Steps:**
  - each step is tagged with who does it: **you**, **an agent can do it**, or **provider review**;
  - every step, requirement and gate can be ticked off, and progress is saved in the browser.
- **Content, sourced:**
  - what the provider will ask for, blockers and how to get past them, gotchas, and scopes;
  - each fact links to its source and its exact quote.
- **Composio status:** whether Composio already ships a managed OAuth app for the app (you can launch today), and the redirect URI to register if you bring your own.
- **What was checked:**
  - automatic quote checks and endpoint probes;
  - hands-on setup attempts and corrections a person made;
  - what is still uncertain.
- **Sharing:** copy a link, copy as Markdown, download JSON, or print.

## Run it

```bash
pip install -r requirements.txt
cp .env.example .env          # FIRECRAWL_API_KEY, GEMINI_API_KEY (or ANTHROPIC_API_KEY), optional COMPOSIO_API_KEY
python server.py              # http://localhost:8000: library + live generation
python agent/guide_agent.py "Linear"      # or a website: python agent/guide_agent.py linear.app
```

Typing an app that isn't in the library and pressing **Find or generate** streams the agent's progress, then opens the finished guide, which is saved to `docs/guides/`.

Check accuracy and apply reviews:
```bash
python agent/score.py data/v1 data/v2     # agent versions vs hand-checked labels (data/gold.json)
python agent/apply_review.py              # apply human corrections + hands-on logs (data/reviews.json)
```

## How it works

`agent/guide_agent.py`, about 1–3 minutes per app:
1. **Search:** 5 Firecrawl web searches covering registration, review, scopes, distribution limits and reported wait times.
2. **Read:** up to 5 official pages and at most 2 third-party pages.
3. **Composio check:** the toolkit API's `composio_managed_auth_schemes` field says whether Composio manages an OAuth app for it.
4. **Writer:** Gemini writes the guide in a fixed schema (`prompts/guide.md`), with a source and exact quote for every fact.
5. **Critic** (`prompts/critic.md`) fixes the known failure modes and logs each change:
   - optional listings treated as required;
   - missing caps or gates;
   - inconsistent times;
   - numbers with no source.
6. **Probes:** fetches the developer portal, calls the authorize endpoint with a fake client ID, and checks OpenID discovery.
7. **Quote check:** with no model involved, each quote is looked for on its cited page; anything not found shows as `[unverified]`.

## Key decisions

- **Focus on the path to approval, not console screenshots.** Registering takes minutes; the wait and the gates are what developers can't predict. Composio's existing per-app pages already cover the clicks.
- **Required vs optional is the core judgment.** It decides whether "production" means today or six weeks. Every gate carries the flag, and the critic step exists mainly to get it right.
- **16 apps: 11 chosen for different challenges, plus 5 held out to test the agent:**
  - no review: GitHub, Notion, Slack (with its 2025 rate-limit catch);
  - admin consent: Microsoft;
  - security assessment: Gmail;
  - required review: Zoom, QuickBooks;
  - install cap: HubSpot;
  - per-org packaging: Salesforce;
  - paid API: X.
- **Evidence over confidence.** Every claim cites a source. Human fixes go on top of the agent's output and are shown as corrections, and accuracy is scored before they're applied.
- **Free-tier friendly.** Firecrawl handles search and reading, and Gemini's free tier handles writing. The live agent falls back across models when one runs out of quota or stalls.

## What was tested, and what it found

The page at `#/method` has the full write-up.

- **Gold labels:** 11 apps checked against official vendor docs (`data/gold.json`), with ambiguous cases ruled on by a person and the reason recorded.
- **Agent accuracy** on difficulty, required gate and time to production (3 judgments per app), scored before any human fix:

  | Version | 11 apps used for tuning | 5 held-out apps |
  |---|---|---|
  | v1: writer only | 21% | – |
  | v2: + critic step, more searches | **48%** | – |
  | v3: + one page per search, recency searches | 42% | 20% (clean) |
  | v4: critic must prove a gate is optional (live default) | 42% (required gate: 8/11) | 33% (1 run lost to a Gemini outage) |

  The agent swings between two failures. v3 called install caps optional and rated HubSpot, Shopify and Discord "easy". v4 is too cautious and turns Slack and Notion into "weeks". Prompt changes moved the errors around without removing them.
- **Decision:** v4 is the live default. Its errors run conservative: over-estimating a wait costs a developer less than promising "same day" and then hitting an install cap. It also gets the required-gate call right most often. Every library guide then gets a human review that records each correction ("agent said X → now Y", with the vendor source). Live-generated guides are labelled "agent-generated, not yet checked by a person".
- **Hands-on setup attempts** (`data/reviews.json`), in throwaway apps that were never published, with no payment:
  - **GitHub:**
    - The OAuth app was registered in about 2 minutes and the consent screen worked immediately, with no review.
    - The form rejects an empty extra redirect-URI row.
    - New apps show users "Created less than a day ago / Fewer than 10 GitHub users".
  - **Google:**
    - Setting up the consent screen and client took about 15 minutes. "Internal" isn't available outside a Workspace org.
    - Google classified gmail.readonly as restricted and gmail.send as sensitive.
    - Unverified apps are capped at 100 users over the app's lifetime.
    - A non-test user got **"Access blocked: composio.dev has not completed the Google verification process"**, because Google names the app after the *redirect domain*. Using your own domain for the redirect is a prerequisite for verifying under your brand.
- **The main lesson:** version 1 had almost every quote matching its page and still got only 21% of judgments right. A quote check proves a quote exists on the page, not that the conclusion is right. That's why there's a critic step, hand-checked labels and hands-on attempts.

## Limits

- No app was submitted for review, so review turnaround times come from vendor statements and developer reports.
- Hands-on attempts covered GitHub and Google only. The rest were checked against docs.
- Live-generated guides are agent-only and carry the measured error rate above (roughly 1 in 2 judgments wrong). Treat their difficulty and timeline as a draft and use the source links and gates list; the steps, requirements and gotchas are more reliable than the overall verdict.
- Held-out labels for Shopify and Xero lean partly on forum and third-party docs (noted in `data/gold_holdout.json`).
- Provider rules change often, so each guide shows its research date.
- Live generation depends on Firecrawl credits and Gemini free-tier quotas, which are a few dozen guides a day.
- The test apps created during hands-on attempts ("Guide test (delete me)" on GitHub, and Google Cloud project `oauth-guide-test`) can be deleted.

No credentials are in this repository: keys go only in `.env`, which is gitignored.
