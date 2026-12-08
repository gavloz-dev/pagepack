"""Conservative page-shape detection and lossless Markdown block indexing."""
import re

from markdown_it import MarkdownIt

PARSER = MarkdownIt("commonmark").enable("table")


def choose_scope(soup, selector=None, full=False):
    body = soup.body or soup
    if selector:
        chosen = soup.select_one(selector)
        if chosen is None:
            raise ValueError(f"content selector {selector!r} did not match")
        return chosen, "selector"
    if full:
        return body, "full"
    mains = soup.select("main, [role=main]")
    if mains:
        strongest = max(mains, key=text_len)
        if text_len(strongest):
            return strongest, "main"
    articles = soup.select("article")
    if len(articles) == 1 and text_len(articles[0]):
        return articles[0], "article"
    return body, "body"


def text_len(node):
    return len(node.get_text(" ", strip=True))


def page_shape(scope):
    if scope.select_one("pre") or len(scope.select("table")) > 1:
        return "reference"
    if len(scope.select("article")) > 1 or len(scope.select(".product_pod, [itemtype$='/Product']")) > 1:
        return "listing"
    if scope.name == "article" or scope.select_one("article"):
        return "article"
    if scope.select_one("table"):
        return "table"
    return "document"


def shell(soup, scope):
    root = soup.select_one("#root, #app, #__next, #__nuxt")
    txt = scope.get_text(" ", strip=True)
    blank_mount = root is not None and not root.get_text(" ", strip=True)
    prompt = bool(re.search(r"(?:enable|requires?)\s+javascript|javascript\s+(?:is\s+)?required", txt, re.I))
    return bool(soup.select_one("script")) and len(txt) < 160 and (blank_mount or prompt or not txt)


def chunks(body, target):
    """Split at Markdown block boundaries; never cut a table, list, or fence."""
    tokens = PARSER.parse(body)
    lines = body.splitlines(keepends=True)
    blocks = [(i, t) for i, t in enumerate(tokens) if t.level == 0 and t.map]
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line))
    if not blocks:
        return [([], body)]
    headings = {}
    out = []
    start = 0
    boundary = 0
    lineage = []
    for idx, token in blocks:
        a, b = token.map
        if a < boundary:
            continue
        if token.type == "heading_open":
            level = int(token.tag[1:])
            if a > start and boundary > start:
                out.append((lineage, "".join(lines[start:a]).strip("\n")))
                start = a
            headings = {k: v for k, v in headings.items() if k < level}
            headings[level] = tokens[idx + 1].content
            lineage = list(headings.values())
        elif boundary > start and offsets[b] - offsets[start] > target:
            out.append((lineage, "".join(lines[start:a]).strip("\n")))
            start = a
        boundary = b
    if start < len(lines):
        out.append((lineage, "".join(lines[start:]).strip("\n")))
    return [(trail, text) for trail, text in out if text.strip()]
