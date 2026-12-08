import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
import unittest

HERE = Path(__file__).parent
BODY = (HERE / "examples" / "guide.html").read_bytes()


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        self.server.requests.append(self.path)
        if self.path == "/robots.txt":
            payload, mime = b"User-agent: *\nDisallow: /hidden*\n", "text/plain"
        elif self.path == "/app":
            payload, mime = b"<title>Dynamic app</title><div id='root'></div><script src='/app.js'></script>", "text/html; charset=utf-8"
        elif self.path == "/app.js":
            payload, mime = (b"document.querySelector('#root').innerHTML = "
                             b"'<main><h1>Rendered documentation</h1><p>Fetched application content.</p></main>';"
                             b"fetch('/hidden-capture').catch(()=>{});"
                             b"fetch('http://127.0.0.1:1/other-origin').catch(()=>{});",
                             "text/javascript")
        elif self.path == "/challenge":
            payload, mime = b"<title>Just a moment...</title><script src='/app.js'></script>", "text/html; charset=utf-8"
        elif self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/hidden-capture")
            self.end_headers()
            return
        else:
            payload = BODY.replace(b"https://example.org/map", b"/map")
            mime = "text/html; charset=utf-8"
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, fmt, *args):
        pass


class PagePackTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.out = self.work / "pack"

    def run_cli(self, *args, out=None):
        return subprocess.run(
            [sys.executable, str(HERE / "pagepack.py"), "--out",
             str(out or self.out), *map(str, args)],
            capture_output=True, text=True, timeout=35,
        )

    def index(self):
        return [json.loads(row) for row in (self.out / "index.jsonl").read_text().splitlines()]

    def test_batch_structure_and_hash(self):
        inputs = self.work / "inputs"
        inputs.mkdir()
        (inputs / "a.html").write_bytes(BODY)
        (inputs / "b.htm").write_bytes(BODY)
        run = self.run_cli("--html-dir", inputs)
        self.assertEqual(run.returncode, 0, run.stderr)
        first, second = self.index()
        self.assertNotEqual(first["file"], second["file"])
        self.assertEqual(first["title"], "City garden")
        self.assertEqual(first["language"], "en")
        self.assertEqual(first["source"], "a.html")
        content = (self.out / first["file"]).read_text()
        self.assertIn('source: "a.html"', content)
        self.assertIn("## Visiting", content)
        self.assertIn("- [See the map](https://example.org/map)", content)
        self.assertIn("| Spring | 6 to 20 |", content)
        for omitted in ("Account Home", "bad_content", "Copyright boilerplate"):
            self.assertNotIn(omitted, content)
        body = content.split("\n---\n\n", 1)[1].rstrip("\n")
        self.assertEqual(hashlib.sha256(body.encode()).hexdigest(), first["content_sha256"])

    def test_partial_errors_and_redaction(self):
        inputs = self.work / "inputs"
        inputs.mkdir()
        (inputs / "a.html").write_bytes(BODY)
        (inputs / "blank.html").write_text("<html><script>noise</script></html>")
        run = self.run_cli("--html-dir", inputs, "--url", "https://name:hidden@example.org")
        self.assertEqual(run.returncode, 1, run.stderr)
        bad_url, good, blank = self.index()
        self.assertNotIn("hidden", json.dumps(bad_url))
        self.assertEqual(good["status"], "ok")
        self.assertEqual(blank["status"], "error")
        self.assertTrue((self.out / good["file"]).is_file())

    def test_fails_if_existing_output(self):
        self.out.mkdir()
        marker = self.out / "marker"
        marker.write_text("unchanged")
        result = self.run_cli("--html-dir", HERE / "examples")
        self.assertEqual(result.returncode, 2)
        self.assertEqual(marker.read_text(), "unchanged")

    def test_saved_html_omits_remote_image_and_unsafe_link(self):
        inputs = self.work / "inputs"
        inputs.mkdir()
        (inputs / "x.html").write_text(
            '<main>Hello <img src="https://example.org/track" alt="Photo">'
            '<a href="javascript:thing()">Read</a></main>'
        )
        self.assertEqual(self.run_cli("--html-dir", inputs).returncode, 0)
        text = (self.out / self.index()[0]["file"]).read_text()
        self.assertIn("Photo", text)
        self.assertNotIn("example.org", text)
        self.assertNotIn("javascript", text)

    def test_does_not_drop_sibling_article_cards(self):
        src = self.work / "input"
        src.mkdir()
        (src / "catalog.html").write_text(
            "<body><article>First product</article><article>Second product</article></body>"
        )
        self.assertEqual(self.run_cli("--html-dir", src).returncode, 0)
        doc = (self.out / self.index()[0]["file"]).read_text()
        self.assertIn("First product", doc)
        self.assertIn("Second product", doc)

    def test_adaptive_chunks_preserve_table_and_fence(self):
        src = self.work / "input"
        src.mkdir()
        (src / "reference.html").write_text(
            "<main><h1>Guide</h1><h2>Usage</h2><table><tr><th>Switch</th><th>Value</th>"
            "</tr><tr><td>Flag</td><td>Yes</td></tr></table><pre>test code</pre>"
            "<h2>Details</h2><p>" + "Long paragraph " * 40 + "</p></main>"
        )
        self.assertEqual(self.run_cli("--html-dir", src, "--chunk-chars", 256).returncode, 0)
        rows = [json.loads(x) for x in (self.out / "chunks.jsonl").read_text().splitlines()]
        self.assertEqual(self.index()[0]["page_type"], "reference")
        usage = next(x for x in rows if "| Flag | Yes |" in x["markdown"])
        self.assertEqual(usage["heading_path"], ["Guide", "Usage"])
        self.assertIn("test code", usage["markdown"])
        self.assertTrue(any(x["oversized"] for x in rows))

    def test_custom_content_scope(self):
        src = self.work / "input"
        src.mkdir()
        (src / "home.html").write_text("<body><main>Wrong landmark</main><section id='content'>Target paragraph</section></body>")
        self.assertEqual(self.run_cli("--html-dir", src, "--selector", "#content").returncode, 0)
        doc = (self.out / self.index()[0]["file"]).read_text()
        self.assertIn("Target paragraph", doc)
        self.assertNotIn("Wrong landmark", doc)
        self.assertEqual(self.index()[0]["extraction"], "selector")

    @unittest.skipUnless(os.environ.get("PAGEPACK_TEST_RENDER") == "1", "optional Chromium integration")
    def test_javascript_url_to_markdown_respects_scope(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.requests = []
            thread = Thread(target=server.serve_forever)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                result = self.run_cli("--url", base + "/app", "--url", base + "/challenge",
                                      "--render", "auto", "--wait-for", "main")
                self.assertEqual(result.returncode, 1, result.stderr)
                good, blocked = self.index()
                self.assertEqual(good["status"], "ok", (good, server.requests, result.stderr))
                self.assertTrue(good["rendered"])
                self.assertEqual(blocked["status"], "error")
                self.assertIn("access challenge", blocked["error"])
                self.assertIn("# Rendered documentation", (self.out / good["file"]).read_text())
                self.assertEqual(server.requests, ["/robots.txt", "/app", "/app.js", "/challenge"])
            finally:
                server.shutdown()
                thread.join()

    def test_url_batch_robots_cache_duplicates_and_redirect(self):
        with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
            server.requests = []
            thread = Thread(target=server.serve_forever)
            thread.start()
            base = f"http://127.0.0.1:{server.server_port}"
            try:
                urls = self.work / "urls.txt"
                urls.write_text("\n".join([base + "/page", base + "/page#x",
                                            base + "/hidden-capture", base + "/redirect"]))
                result = self.run_cli("--url-file", urls)
                self.assertEqual(result.returncode, 1, result.stderr)
                good, blocked, redirected = self.index()
                self.assertIn("robots.txt disallows", blocked["error"])
                self.assertIn("302", redirected["error"])
                self.assertIn(f"[See the map]({base}/map)", (self.out / good["file"]).read_text())
                self.assertEqual(server.requests, ["/robots.txt", "/page", "/redirect"])
            finally:
                server.shutdown()
                thread.join()


if __name__ == "__main__":
    unittest.main()
