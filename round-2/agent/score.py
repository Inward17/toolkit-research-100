"""Score agent guides against hand-checked gold labels (data/gold.json).

Fields judged per app:
  difficulty     exact match of easy|moderate|hard|very_hard
  gate           does the guide say a *required* review blocks external users? (v1 had no
                 required flag, so every gate it listed counts as required, which is how the page showed it)
  production     time-to-production bucket (gold buckets set by hand: data/gold.json production_bucket)
                : 0 same day, 1 under a week, 2 one to four weeks, 3 longer
Usage: python agent/score.py   -> table + data/accuracy.json + docs/accuracy.json
"""
import glob, json, os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def bucket(text):
    t = (text or "").lower()
    if re.search(r"minute|same day|instant|immediate|0 days|hours?\b|no wait|none", t) and not re.search(r"week|month", t):
        return 0
    nums = [float(n) for n in re.findall(r"\d+(?:\.\d+)?", t)]
    hi = max(nums) if nums else None
    if "month" in t:
        return 3
    if "week" in t:
        return 3 if hi and hi > 4 else 2
    if "day" in t:
        return 0 if hi is not None and hi <= 1 else 1 if (hi or 7) <= 7 else 2
    return None


def has_required_gate(g):
    return any(x.get("required", True) is not False for x in g.get("gates") or [])


def score(folder, gold):
    rows, hits = [], {"difficulty": 0, "gate": 0, "production": 0}
    for gd in gold:
        f = os.path.join(folder, gd["slug"] + ".json")
        g = json.load(open(f, encoding="utf-8")) if os.path.exists(f) else {}
        r = {"app": gd["app"],
             "difficulty": g.get("difficulty") == gd["difficulty"],
             "gate": has_required_gate(g) == gd["gate_required"],
             "production": bucket((g.get("time") or {}).get("production")) == gd["production_bucket"],
             "got": [g.get("difficulty"), (g.get("time") or {}).get("production")],
             "gold": [gd["difficulty"], gd["production_time"], gd["required_gate"]]}
        for k in hits:
            hits[k] += r[k]
        rows.append(r)
    n = len(gold)
    return {"folder": folder, "n": n, "per_field": {k: f"{v}/{n}" for k, v in hits.items()},
            "accuracy": round(sum(hits.values()) / (3 * n), 3), "rows": rows}


if __name__ == "__main__":
    # python agent/score.py            -> v1, v2, v3 on the 11 tuning apps + v3 on 5 held-out apps
    from guide_agent import slugify  # noqa: E402
    load = lambda f: json.load(open(os.path.join(ROOT, "data", f), encoding="utf-8"))
    tuned = load("gold.json")
    held = load("gold_holdout.json") if os.path.exists(os.path.join(ROOT, "data", "gold_holdout.json")) else []
    runs = [("data/v1", tuned, "v1: writer only (11 apps used for tuning)"),
            ("data/v2", tuned, "v2: + critic step, more searches (same 11)"),
            ("data/v3", tuned, "v3: + round-robin sources, recency searches (same 11)"),
            ("data/v4", tuned, "v4: critic must prove a gate is optional (same 11)"),
            ("data/v3", held, "v3 on 5 held-out apps (clean: never tuned on)"),
            ("data/v4", held, "v4 on the same 5 held-out apps (after seeing v3's held-out errors)")]
    out = []
    for folder, gold, label in runs:
        if not gold or not os.path.isdir(os.path.join(ROOT, folder)):
            continue
        for gd in gold:
            gd.setdefault("slug", slugify(gd["app"]))
        sc = score(os.path.join(ROOT, folder), gold) | {"label": label}
        out.append(sc)
        print(f"{label:58} {sc['accuracy']:.0%}  {sc['per_field']}")
        for r in sc["rows"]:
            bad = [k for k in ("difficulty", "gate", "production") if not r[k]]
            if bad:
                print(f"   {r['app'][:22]:22} wrong {bad}: got {r['got']} gold {r['gold'][:2]}")
    json.dump(out, open(os.path.join(ROOT, "data", "accuracy.json"), "w", encoding="utf-8"), indent=1, ensure_ascii=False)
    json.dump([{k: s[k] for k in ("label", "accuracy", "per_field")} for s in out],
              open(os.path.join(ROOT, "docs", "accuracy.json"), "w", encoding="utf-8"), indent=1)
