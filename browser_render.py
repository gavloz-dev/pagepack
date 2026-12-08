"""Opt-in rendering in a fresh browser with permission-checked requests."""
import os
import shutil
import time
from urllib.parse import urlsplit

from pagepack import AGENT, MAX_BYTES


def origin(url):
    p = urlsplit(url)
    return p.scheme, p.hostname, p.port or (443 if p.scheme == "https" else 80)


class Renderer:
    def __init__(self):
        try:
            from playwright.sync_api import Error, sync_playwright
        except ImportError as exc:
            raise ValueError("renderer missing; install requirements-render.txt and Chromium") from exc
        self.error = Error
        self.engine = sync_playwright().start()
        try:
            path = os.environ.get("PAGEPACK_CHROMIUM")
            try:
                self.browser = self.engine.chromium.launch(executable_path=path)
            except Error:
                system = shutil.which("chromium") or shutil.which("chromium-browser")
                if path or not system:
                    raise
                self.browser = self.engine.chromium.launch(executable_path=system)
        except Error as exc:
            self.engine.stop()
            raise ValueError("could not launch Chromium; run playwright install chromium --only-shell") from exc

    def close(self):
        try:
            self.browser.close()
        finally:
            self.engine.stop()

    def render(self, name, data, encoding, fetcher, wait_for=None):
        target = urlsplit(name)
        key = target.scheme + "://" + target.netloc.lower()
        rules = fetcher.robots[key]
        scope = origin(name)
        delay = fetcher.crawl_delay(rules)
        ctx = self.browser.new_context(
            user_agent=AGENT, service_workers="block", accept_downloads=False
        )
        ctx.route_web_socket("**/*", lambda ws: ws.close())
        page = ctx.new_page()
        resources = 0
        deadline = time.monotonic() + 15

        def handle(route):
            nonlocal resources
            req = route.request
            if req.is_navigation_request():
                if req.url == name and resources == 0:
                    resources += 1
                    route.fulfill(body=data, content_type=f"text/html; charset={encoding or 'utf-8'}")
                else:
                    route.abort()
                return
            try:
                allowed = (origin(req.url) == scope and req.method == "GET"
                           and req.resource_type in {"script", "stylesheet", "xhr", "fetch"}
                           and rules.can_fetch(req.url, AGENT))
            except ValueError:
                allowed = False
            if not allowed or resources >= 9 or time.monotonic() + delay >= deadline:
                route.abort()
                return
            resources += 1
            try:
                with fetcher.request(req.url, key, delay, req.headers.get("accept", "*/*")) as res:
                    from pagepack import read_limited
                    payload = read_limited(res)
                    content_type = res.headers.get("Content-Type", "application/octet-stream")
                route.fulfill(body=payload, content_type=content_type)
            except (OSError, ValueError):
                route.abort()

        ctx.route("**/*", handle)
        try:
            resp = page.goto(name, wait_until="load", timeout=15000)
            if not resp or not resp.ok or page.url != name:
                raise ValueError("renderer did not finish on the original page")
            if wait_for:
                page.locator(wait_for).first.wait_for(state="visible", timeout=5000)
            else:
                page.wait_for_timeout(600)
            size = page.evaluate("document.documentElement.outerHTML.length")
            if size > MAX_BYTES:
                raise ValueError("rendered DOM exceeds 4 MiB")
            out = page.content().encode()
            if len(out) > MAX_BYTES:
                raise ValueError("rendered DOM exceeds 4 MiB")
            return out
        except self.error as exc:
            raise ValueError("browser rendering did not finish; try saved rendered HTML") from exc
        finally:
            ctx.close()
