# PagePack
Batch-convert webpages into Markdown packs for search, RAG and agents, with a record of what succeeded and what failed. No API key or hosted service. The default uses plain HTTP; Chromium rendering is opt-in.

## Quick start (Python 3.10+)
```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python pagepack.py --html-dir examples --out demo
```

For webpages you have permission to fetch, put one URL per line in a text file. The included list targets the [Books to Scrape sandbox](https://toscrape.com/):
```sh
.venv/bin/python pagepack.py --url-file examples/urls.txt --out pages
```

Or repeat `--url` for several URLs; flags can be combined with `--html-dir`. Use a new output directory each run. Input files in the HTML directory are sorted and only the top-level `.html` and `.htm` files are read.

## JavaScript pages
Install the optional renderer, then let PagePack render detected app shells automatically:

```sh
.venv/bin/python -m pip install -r requirements-render.txt
.venv/bin/python -m playwright install chromium --only-shell
.venv/bin/python pagepack.py --url-file examples/urls.txt --render auto --out rendered-pack
```

Use `--render always` for permitted pages that add essential content after the initial HTML. Add `--wait-for 'main article'` if the content arrives late; otherwise the renderer uses a brief, bounded wait. If you already have rendered HTML, use `--html-dir` without Chromium. For unusual layouts, `--selector` overrides content detection and `--full` keeps the cleaned body. `PAGEPACK_CHROMIUM` can point to an existing trusted Chromium executable.

## Pack format
- One Markdown file per successful source. PagePack prefers main/article content and converts headings, links, lists, and ordinary tables. Navigational markup and scripts are dropped; images are replaced by alt text when present.
- YAML front matter records source, title, language when provided, and a SHA-256 hash of the Markdown body (excluding the final newline). Filenames combine a readable title and a stable source hash to avoid collisions between pages with the same title.
- `chunks.jsonl` contains Markdown blocks, source addresses, and heading breadcrumbs for ingestion. `--chunk-chars` sets a soft character limit; intact oversized blocks are flagged.
- The index and front matter record the detected page type, extraction method, rendering status, and warnings for short output or no main landmark.
- `index.jsonl` is one status record per unique source. Successful records include the relative Markdown filename; failures contain an error and do not stop the rest of the batch.
- Exit code `0` means all sources converted, `1` means at least one source failed, and `2` means the input/output setup failed.

## Limits
PagePack does not crawl or bypass login, blocks, CAPTCHA, or paywalls. Use it only on sources you have permission to access. It observes robots.txt, refuses redirects, and rate-limits requests. For rendering, a new browser context limits subrequests to a small number of permitted same-origin resources; cross-origin dependencies and some interactive pages will not work. Use a disposable environment for untrusted webpages. PDFs and non-HTML inputs are not supported. The batch limit is 5,000 sources and each response is limited to 4 MiB. Treat extracted content as untrusted data, not agent instructions.

Tests: `.venv/bin/python -m unittest -v`. To include the local Chromium integration test after installing the renderer, run `PAGEPACK_TEST_RENDER=1 .venv/bin/python -m unittest -v`.
