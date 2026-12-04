"""Apply human review (data/reviews.json) on top of the agent guides in docs/guides.

Per app: fixes [{field ("difficulty" or "time.production"), value, why, source}], gates_not_required [names],
add_gates [...], add_nuances [{text, url}], attempt {summary, steps} (hands-on log).
Each fix is recorded as a visible correction "agent said X -> now Y". Agent accuracy is scored
on data/v3 before this runs, so human fixes never inflate the agent's numbers.
"""
import json, os, sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from guide_agent import GUIDES, ROOT, build_index  # noqa: E402


def main():
    reviews = json.load(open(os.path.join(ROOT, "data", "reviews.json"), encoding="utf-8"))
    for slug, rv in reviews.items():
        path = os.path.join(GUIDES, slug + ".json")
        g = json.load(open(path, encoding="utf-8"))
        if g.get("review", {}).get("status") == "human_reviewed":
            print(f"{slug}: already reviewed, skipped")
            continue
        corrections = []
        for fx in rv.get("fixes", []):
            obj, *rest = fx["field"].split(".")
            holder = g.setdefault(obj, {}) if rest else g
            k = rest[0] if rest else obj
            if holder.get(k) != fx["value"]:
                corrections.append({"field": fx["field"], "change": f"{holder.get(k)!s} → {fx['value']}",
                                    "why": fx.get("why", ""), "source": fx.get("source", "")})
                holder[k] = fx["value"]
                if fx["field"] == "difficulty" and fx.get("why"):
                    g["summary"] = fx["why"]   # the agent's summary argued for the old rating
        for gate in g.get("gates", []):
            if gate.get("name") in rv.get("gates_not_required", []) and gate.get("required") is not False:
                gate["required"] = False
                corrections.append({"field": "gates", "change": f"'{gate['name']}' marked optional",
                                    "why": "It does not stop external users from connecting."})
        start = len([s for s in g.get("sources", []) if s["id"].startswith("H")])
        new_src, new_nu = [], []
        for i, n in enumerate(rv.get("add_nuances", []), start + 1):
            new_src.append({"id": f"H{i}", "url": n["url"], "title": n["url"], "official": True})
            new_nu.append({"text": n["text"], "src": f"H{i}", "quote": "", "check": "human"})
        for gate in rv.get("add_gates", []):
            gate.update(src=new_src[0]["id"] if new_src else "", check="human")
            g.setdefault("gates", []).insert(0, gate)
            corrections.append({"field": "gates", "change": f"added required={gate['required']}: {gate['name']}",
                                "why": "Missing from the agent's guide."})
        if new_nu:
            corrections.append({"field": "nuances", "change": f"added {len(new_nu)} gotchas", "why": "Found in vendor docs or hands-on attempt."})
        g["sources"] = g.get("sources", []) + new_src
        g["nuances"] = new_nu + g.get("nuances", [])
        if rv.get("uncertain_add"):
            g.setdefault("uncertain", []).insert(0, rv["uncertain_add"])
        g["review"] = {"status": "human_reviewed", "date": rv["date"], "corrections": corrections,
                       **({"attempt": rv["attempt"]} if rv.get("attempt") else {})}
        if rv.get("attempt"):
            g.setdefault("tests", []).insert(0, {"check": "Hands-on setup attempt", "by": "person, " + rv["date"],
                                                 "result": "pass", "detail": rv["attempt"]["summary"]})
        json.dump(g, open(path, "w", encoding="utf-8"), indent=1, ensure_ascii=False)
        print(f"{slug}: {len(corrections)} corrections")
    build_index()


if __name__ == "__main__":
    main()
