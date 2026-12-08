"""Pack permitted static webpages into Markdown documents and a JSONL index."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin, urlsplit, urlunsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from bs4 import BeautifulSoup
from markdownify import markdownify
from protego import Protego
from soupsieve import SelectorSyntaxError

from adaptive import choose_scope, chunks, page_shape, shell

AGENT = "PagePack"
MAX_BYTES = 4 * 1024 * 1024
MAX_SOURCES = 5000


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def read_limited(stream):
    data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise ValueError("input exceeds 4 MiB")
    return data


def http_url(value):
    parts = urlsplit(value)
    if parts.scheme not in {"http", "https"} or not parts.hostname or parts.username is not None:
        raise ValueError("expected an HTTP(S) URL with no embedded credentials")
    if any(ord(c) < 33 or ord(c) == 127 for c in value):
        raise ValueError("encode spaces in the URL and omit control characters")
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", parts.query, ""))


class Fetcher:
    def __init__(self):
        self.opener = build_opener(NoRedirect())
        self.robots = {}
        self.last = {}

    def request(self, url, origin, delay=1, accept="*/*"):
        remaining = self.last.get(origin, 0) + max(1, delay) - time.monotonic()
        if remaining > 0:
            time.sleep(remaining)
        self.last[origin] = time.monotonic()
        req = Request(url, headers={"User-Agent": AGENT, "Accept": accept})
        return self.opener.open(req, timeout=15)

    @staticmethod
    def crawl_delay(rules):
        delay = rules.crawl_delay(AGENT) or 0
        rate = rules.request_rate(AGENT)
        if rate and rate.requests:
            delay = max(delay, rate.seconds / rate.requests)
        if delay > 60:
            raise ValueError("crawl delay exceeds 60 seconds; skipped")
        return max(1, delay)

    def fetch(self, url):
        u = urlsplit(url)
        origin = u.scheme + "://" + u.netloc.lower()
        if origin not in self.robots:
            try:
                with self.request(origin + "/robots.txt", origin) as response:
                    txt = read_limited(response).decode("utf-8-sig")
                    if txt.lstrip().startswith("<"):
                        raise ValueError("robots.txt returned HTML")
            except HTTPError as exc:
                if exc.code not in {404, 410}:
                    raise ValueError(f"robots.txt HTTP {exc.code}: not proceeding") from exc
                txt = ""
            self.robots[origin] = Protego.parse(txt)
        rules = self.robots[origin]
        if not rules.can_fetch(url, AGENT):
            raise ValueError("robots.txt disallows this URL")
        delay = self.crawl_delay(rules)
        with self.request(url, origin, delay, "text/html,application/xhtml+xml") as response:
            if response.headers.get_content_type() not in {"text/html", "application/xhtml+xml"}:
                raise ValueError("response is not HTML")
            return read_limited(response), response.headers.get_content_charset()


def normalized(value):
    return " ".join(value.split())


class RenderNeeded(ValueError):
    pass


def convert(data, source, is_url, encoding=None, selector=None, full=False, rendered=False):
    soup = BeautifulSoup(data, "html.parser", from_encoding=encoding)
    if soup.select_one('input[type="password"]'):
        raise ValueError("page appears to require sign-in")
    lang = soup.html.get("lang") if soup.html else None
    title = normalized(soup.title.get_text(" ", strip=True)) if soup.title else ""
    if title.lower() in {"just a moment...", "attention required! | cloudflare", "access denied", "verify you are human"}:
        raise ValueError("page appears to be an access challenge; not converted")
    if shell(soup, soup.body or soup):
        raise RenderNeeded("JavaScript shell: try --render auto or supply rendered HTML")
    scope, extraction = choose_scope(soup, selector, full)
    if not title and scope.h1:
        title = normalized(scope.h1.get_text(" ", strip=True))
    needs_render = shell(soup, scope)
    for node in scope.select(
        "script, style, noscript, template, nav, aside, footer, form, iframe, svg, "
        "canvas, object, embed, [hidden], [aria-hidden=true], [role=navigation]"
    ):
        node.decompose()
    for node in scope.select("img"):
        alt = normalized(node.get("alt", ""))
        node.replace_with(alt)
    for link in scope.select("a[href]"):
        target = link["href"].strip()
        if is_url:
            target = urljoin(source, target) if target else ""
        try:
            url = urlsplit(target)
            usable = bool(target) and (url.scheme in {"http", "https"} or (not is_url and not url.scheme and not url.netloc))
            usable = usable and url.username is None and not any(ord(c) < 32 for c in target)
        except ValueError:
            usable = False
        if usable:
            link["href"] = target
        else:
            del link["href"]
    if needs_render:
        raise RenderNeeded("JavaScript shell: try --render auto or supply rendered HTML")
    if not normalized(scope.get_text(" ", strip=True)):
        raise ValueError("no text content extracted")
    body = markdownify(str(scope), heading_style="ATX", bullets="-", table_infer_header=True).strip()
    if not body:
        raise ValueError("no Markdown extracted")
    title = title or source
    meta = {"source": source, "title": title, "language": lang or None, "content_sha256": hashlib.sha256(body.encode()).hexdigest()}
    quality = []
    if len(normalized(scope.get_text(" ", strip=True))) < 80:
        quality.append("short_content")
    if extraction == "body":
        quality.append("no_primary_landmark")
    meta.update({"page_type": page_shape(scope), "extraction": extraction,
                 "rendered": rendered, "warnings": quality})
    front = "\n".join(f"{key}: {json.dumps(value, ensure_ascii=False)}" for key, value in meta.items())
    return f"---\n{front}\n---\n\n{body}\n", meta, body


def sources(args):
    found = []
    if args.url_file:
        with args.url_file.open("rb") as stream:
            notice = read_limited(stream).decode("utf-8-sig")
        found += [(s.strip(), None) for s in notice.splitlines() if s.strip() and not s.lstrip().startswith("#")]
    found += [(url, None) for url in args.url]
    if args.html_dir:
        if not args.html_dir.is_dir():
            raise ValueError("--html-dir is not a directory")
        found += [(p.name, p) for p in sorted(args.html_dir.iterdir()) if not p.is_symlink() and p.is_file() and p.suffix.lower() in {".html", ".htm"}]
    if not 0 < len(found) <= MAX_SOURCES:
        raise ValueError(f"expected between 1 and {MAX_SOURCES} sources")
    return found


def run(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--url", action="append", default=[], help="permitted static page URL; repeatable")
    cli.add_argument("--url-file", type=Path, help="text file with one URL per line")
    cli.add_argument("--html-dir", type=Path, help="directory of saved HTML files")
    cli.add_argument("--out", required=True, type=Path, help="new directory for docs and index")
    cli.add_argument("--render", choices=("off", "auto", "always"), default="off",
                     help="opt-in Chromium for detected JavaScript shells or every permitted URL")
    cli.add_argument("--wait-for", help="optional visible CSS selector to wait for when rendering")
    scope = cli.add_mutually_exclusive_group()
    scope.add_argument("--selector", help="override automatic content selection with a CSS selector")
    scope.add_argument("--full", action="store_true", help="use the cleaned full body")
    cli.add_argument("--chunk-chars", type=int, default=4000, help="soft chunk size in characters")
    args = cli.parse_args(argv)
    if args.chunk_chars < 256:
        cli.error("--chunk-chars must be at least 256")
    if args.wait_for and args.render == "off":
        cli.error("--wait-for requires --render")
    try:
        batch = sources(args)
        args.out.mkdir(parents=True, exist_ok=False)
    except (OSError, ValueError) as exc:
        print(f"PagePack: {exc}", file=sys.stderr)
        return 2

    fetcher = Fetcher()
    renderer = None

    def render(url, data, encoding):
        nonlocal renderer
        if renderer is None:
            from browser_render import Renderer
            renderer = Renderer()
        return renderer.render(url, data, encoding, fetcher, args.wait_for)

    seen = set()
    ok = 0
    failed = 0
    try:
        with (args.out / "index.jsonl").open("x", encoding="utf-8") as index, (
            args.out / "chunks.jsonl"
        ).open("x", encoding="utf-8") as chunk_file:
            for source, path in batch:
                try:
                    if path is None:
                        raw_url, source = source, "<invalid URL>"
                        source = http_url(raw_url)
                    key = ("file" if path else "url", source)
                    if key in seen:
                        continue
                    seen.add(key)
                    if path:
                        with path.open("rb") as stream:
                            data, encoding = read_limited(stream), None
                    else:
                        data, encoding = fetcher.fetch(source)
                    options = {"selector": args.selector, "full": args.full}
                    try:
                        initial = options if args.render != "always" or path else {}
                        result = convert(data, source, path is None, encoding, **initial)
                    except RenderNeeded:
                        if path or args.render == "off":
                            raise
                        result = None
                    if not path and (args.render == "always" or result is None):
                        data = render(source, data, encoding)
                        result = convert(data, source, True, "utf-8", rendered=True, **options)
                    document, meta, body = result
                    stub = re.sub(r"[^a-z0-9]+", "-", meta["title"].lower()).strip("-")[:48] or "page"
                    suffix = hashlib.sha256(repr(key).encode()).hexdigest()[:20]
                    name = f"{stub}-{suffix}.md"
                    (args.out / name).write_text(document, encoding="utf-8")
                    parts = chunks(body, args.chunk_chars)
                    for n, (heading_path, markdown) in enumerate(parts, 1):
                        chunk_file.write(json.dumps({
                            "source": source, "file": name, "chunk": n,
                            "heading_path": heading_path, "markdown": markdown,
                            "oversized": len(markdown) > args.chunk_chars,
                        }, ensure_ascii=False) + "\n")
                    row = {"status": "ok", "file": name, "chunks": len(parts), **meta}
                    ok += 1
                except (OSError, URLError, ValueError, SelectorSyntaxError) as exc:
                    row = {"status": "error", "source": source, "error": str(exc)}
                    failed += 1
                index.write(json.dumps(row, ensure_ascii=False) + "\n")
                index.flush()
    except OSError as exc:
        print(f"PagePack output error: {exc}", file=sys.stderr)
        return 2
    print(f"PagePack: {ok} converted, {failed} failed; index: {args.out / 'index.jsonl'}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(run())
