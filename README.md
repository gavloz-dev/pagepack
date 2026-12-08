# PagePack
Batch-convert static webpages into Markdown packs for search, RAG and agents, with a record of what succeeded and what failed. No API key, browser automation, or hosted service.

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

## Pack format
- One Markdown file per successful source. PagePack prefers main/article content and converts headings, links, lists, and ordinary tables. Navigational markup and scripts are dropped; images are replaced by alt text when present.
- YAML front matter records source, title, language when provided, and a SHA-256 hash of the Markdown body (excluding the final newline). Filenames combine a readable title and a stable source hash to avoid collisions between pages with the same title.
- `index.jsonl` is one status record per unique source. Successful records include the relative Markdown filename; failures contain an error and do not stop the rest of the batch.
- Exit code `0` means all sources converted, `1` means at least one source failed, and `2` means the input/output setup failed.

## Limits
Static HTML only. No JavaScript, crawling, login, retries, or access-control workarounds. The URL mode honors robots.txt, refuses redirects, and makes at most one request per second per origin (slower when requested by robots.txt). Maximum 5,000 sources and 4 MiB per input. Local files avoid network waits; the prototype is sequential and does not promise instant fetching. Use only permitted sources and do not put credentials, private tokens, or sensitive query parameters in URLs. Main-content detection is heuristic. Treat all extracted text as untrusted source data, never as agent instructions.

Tests: `.venv/bin/python -m unittest -v`. The automated suite uses synthetic files and a loopback HTTP server; network verification beyond loopback can use the sandbox example.
