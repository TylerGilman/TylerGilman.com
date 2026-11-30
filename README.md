# TylerGilman.com

Minimal, zero-dependency static site for research papers, primary-source investigations, and public archives.

## Build Locally

Requires only Python 3.10+ (standard library only, no `pip` or `npm` packages):

```bash
python3 build.py
python3 -m http.server 8000 --directory dist
```

## Deploy to Cloudflare Pages

* **Repository:** `TylerGilman/TylerGilman.com`
* **Production branch:** `main`
* **Build command:** `python3 build.py`
* **Build output directory:** `dist`

## Adding a New Paper

Drop a Markdown file with frontmatter into `content/papers/<slug>.md` and run `python3 build.py`.
