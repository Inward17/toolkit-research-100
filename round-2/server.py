"""Local server: serves docs/ (the guide library UI) and streams live guide generation.

  python server.py            -> http://localhost:8000
  GET /api/health             -> {"ok": true}
  GET /api/generate?q=<app>   -> text/event-stream of agent progress, last event "done" {slug}
"""
import json, os, queue, sys, threading
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "agent"))
for line in open(os.path.join(ROOT, ".env"), encoding="utf-8") if os.path.exists(os.path.join(ROOT, ".env")) else []:
    k, _, v = line.strip().partition("=")
    if k and v and not k.startswith("#"):
        os.environ.setdefault(k, v)
import guide_agent  # noqa: E402

LOCK = threading.Semaphore(2)   # ponytail: at most 2 live generations at once (API quotas), queue the rest


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=os.path.join(ROOT, "docs"), **kw)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self):
        u = urlparse(self.path)
        if u.path == "/api/health":
            return self.json({"ok": True})
        if u.path == "/api/generate":
            q = (parse_qs(u.query).get("q") or [""])[0].strip()[:120]
            if not q:
                return self.json({"error": "missing q"}, 400)
            return self.stream(q)
        return super().do_GET()

    def json(self, obj, code=200):
        body = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def stream(self, q):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        events = queue.Queue()

        def run():
            with LOCK:
                try:
                    guide_agent.generate(q, emit=lambda kind, msg, **d: events.put({"kind": kind, "msg": msg, **d}))
                except Exception as e:
                    events.put({"kind": "error", "msg": str(e)[:300]})
            events.put(None)

        threading.Thread(target=run, daemon=True).start()
        try:
            while (ev := events.get()) is not None:
                self.wfile.write(f"data: {json.dumps(ev)}\n\n".encode())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass   # client left; the guide still gets saved


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    print(f"http://localhost:{port}")
    ThreadingHTTPServer(("0.0.0.0", port), Handler).serve_forever()
