#!/usr/bin/env python3
"""Zero-dependency static site generator for TylerGilman.com.

Usage:
    python3 build.py
"""

from __future__ import annotations

import datetime as dt
import html
import json
import re
import shutil
import subprocess
from pathlib import Path
from typing import Any

SITE_TITLE = "Tyler Gilman"
SITE_URL = "https://tylergilman.com"
SITE_DESCRIPTION = (
    "Tyler Gilman: Machine Learning (Northeastern University), fintech, AI, and Linux; "
    "primary-source investigations and open searchable document archives."
)

ROOT = Path(__file__).resolve().parent
CONTENT_DIR = ROOT / "content" / "papers"
ASSETS_DIR = ROOT / "assets"
DIST_DIR = ROOT / "dist"

_MD_LINK_RE = re.compile(r"\[((?:[^\[\]]|\[[^\[\]]*\])+)\]\(((?:[^()]|\([^()]*\))+)\)")
_BOLD_RE = re.compile(r"\*\*([^*]+)\*\*")
_ITALIC_RE = re.compile(r"(?<!\*)\*([^*\n]+)\*(?!\*)")
_CODE_RE = re.compile(r"`([^`]+)`")
_TABLE_SEP_CHARS = frozenset("|:- \t")


def get_git_rev() -> str:
    try:
        out = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"],
            cwd=ROOT,
            stderr=subprocess.DEVNULL,
            text=True,
        ).strip()
        return out or "working"
    except Exception:
        return "local"


def slugify(text: str) -> str:
    s = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return s or "section"


def parse_frontmatter(raw: str) -> tuple[dict[str, Any], str]:
    if not raw.startswith("---\n"):
        return {}, raw
    end = raw.find("\n---\n", 4)
    if end == -1:
        return {}, raw
    header = raw[4:end]
    body = raw[end + 5 :].lstrip("\n")
    meta: dict[str, Any] = {}
    for line in header.splitlines():
        if not line.strip() or line.strip().startswith("#"):
            continue
        if ":" not in line:
            continue
        k, v = line.split(":", 1)
        k = k.strip()
        v = v.strip()
        if v.startswith("[") and v.endswith("]"):
            meta[k] = json.loads(v)
        elif v.startswith('"') and v.endswith('"'):
            try:
                meta[k] = json.loads(v)
            except Exception:
                meta[k] = v[1:-1]
        elif v.startswith("'") and v.endswith("'"):
            meta[k] = v[1:-1]
        else:
            meta[k] = v
    return meta, body


def _is_table_sep(line: str) -> bool:
    s = line.strip()
    return "|" in s and "-" in s and set(s) <= _TABLE_SEP_CHARS


def _split_table_row(line: str) -> list[str]:
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [cell.strip() for cell in s.split("|")]


_FN_REF_RE = re.compile(r"\[\^([a-zA-Z0-9_-]+)\]")
_FN_DEF_RE = re.compile(r"^\[\^([a-zA-Z0-9_-]+)\]:\s*(.+)$")


def render_inline(raw: str, fn_seen: dict[str, int] | None = None) -> str:
    text = raw.replace("\x00", "")
    codes: list[str] = []

    def _stash_code(m: re.Match[str]) -> str:
        codes.append(f"<code>{html.escape(m.group(1), quote=True)}</code>")
        return f"\x00CODE{len(codes) - 1}\x00"

    text = _CODE_RE.sub(_stash_code, text)

    links: list[str] = []

    def _stash_link(m: re.Match[str]) -> str:
        label_raw = m.group(1)
        href = m.group(2).strip()
        safe_href = html.escape(href, quote=True)
        label = html.escape(label_raw, quote=False)
        label = _BOLD_RE.sub(r"<strong>\1</strong>", label)
        label = _ITALIC_RE.sub(r"<em>\1</em>", label)
        is_cite = "/doc/" in href and "usaid.tylergilman.com" in href
        cls = ' class="cite-ref"' if is_cite else ""
        ext = (
            ' target="_blank" rel="noopener noreferrer"'
            if href.startswith(("http://", "https://"))
            else ""
        )
        links.append(f'<a href="{safe_href}"{cls}{ext}>{label}</a>')
        return f"\x00LINK{len(links) - 1}\x00"

    text = _MD_LINK_RE.sub(_stash_link, text)

    fns: list[str] = []

    def _stash_fn(m: re.Match[str]) -> str:
        fid = m.group(1)
        safe_id = html.escape(fid, quote=True)
        if fn_seen is not None:
            fn_seen[fid] = fn_seen.get(fid, 0) + 1
            ref_id = f"fnref-{safe_id}" if fn_seen[fid] == 1 else f"fnref-{safe_id}-{fn_seen[fid]}"
        else:
            ref_id = f"fnref-{safe_id}"
        fns.append(f'<sup class="fn-sup"><a href="#fn-{safe_id}" id="{ref_id}" class="fn-ref">{safe_id}</a></sup>')
        return f"\x00FN{len(fns) - 1}\x00"

    text = _FN_REF_RE.sub(_stash_fn, text)
    text = html.escape(text, quote=False)
    text = _BOLD_RE.sub(r"<strong>\1</strong>", text)
    text = _ITALIC_RE.sub(r"<em>\1</em>", text)

    for idx, fn_html in enumerate(fns):
        text = text.replace(f"\x00FN{idx}\x00", fn_html)
    for idx, link_html in enumerate(links):
        text = text.replace(f"\x00LINK{idx}\x00", link_html)
    for idx, code_html in enumerate(codes):
        text = text.replace(f"\x00CODE{idx}\x00", code_html)
    return text


def _parse_list_block(lines: list[str], start: int) -> tuple[str, int]:
    n = len(lines)
    first = lines[start]
    base_indent = len(first) - len(first.lstrip(" "))
    is_ordered = bool(re.match(r"^\s*\d+\.\s+", first))
    tag = "ol" if is_ordered else "ul"
    item_pat = re.compile(r"^(\s*)(\d+\.\s+|[-*]\s+)(.*)$")

    items_html: list[str] = []
    i = start
    while i < n:
        line = lines[i]
        if not line.strip():
            break
        m = item_pat.match(line)
        if not m:
            break
        indent = len(m.group(1))
        marker = m.group(2)
        content = m.group(3).strip()
        cur_ordered = marker[0].isdigit()

        if indent < base_indent:
            break
        if indent > base_indent:
            sub_html, i = _parse_list_block(lines, i)
            if items_html:
                items_html[-1] = items_html[-1][:-5] + sub_html + "</li>"
            else:
                items_html.append(f"<li>{sub_html}</li>")
            continue
        if cur_ordered != is_ordered:
            break

        i += 1
        extra_parts: list[str] = []
        while i < n:
            nxt = lines[i]
            if not nxt.strip():
                break
            nxt_indent = len(nxt) - len(nxt.lstrip(" "))
            if nxt_indent > base_indent:
                if item_pat.match(nxt):
                    sub_html, i = _parse_list_block(lines, i)
                    extra_parts.append(sub_html)
                elif nxt.strip().startswith(">"):
                    q_lines = []
                    while i < n and lines[i].strip().startswith(">"):
                        q_lines.append(lines[i].strip().lstrip(">").strip())
                        i += 1
                    extra_parts.append(
                        "<blockquote><p>"
                        + "<br>".join(render_inline(q) for q in q_lines)
                        + "</p></blockquote>"
                    )
                else:
                    content += " " + nxt.strip()
                    i += 1
            else:
                break

        items_html.append(f"<li>{render_inline(content)}{''.join(extra_parts)}</li>")

    return f"<{tag}>{''.join(items_html)}</{tag}>", i


def render_markdown(md: str) -> tuple[str, list[dict[str, str]]]:
    raw_lines = md.splitlines()
    lines: list[str] = []
    footnotes: list[tuple[str, str]] = []
    for ln in raw_lines:
        fm = _FN_DEF_RE.match(ln.strip())
        if fm:
            footnotes.append((fm.group(1), fm.group(2).strip()))
        else:
            lines.append(ln)

    out: list[str] = []
    toc: list[dict[str, str]] = []
    seen_slugs: dict[str, int] = {}
    fn_seen: dict[str, int] = {}
    i = 0
    n = len(lines)

    while i < n:
        stripped = lines[i].strip()
        if not stripped:
            i += 1
            continue

        if stripped.startswith("```"):
            i += 1
            code_lines: list[str] = []
            while i < n and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            if i < n:
                i += 1
            out.append(f"<pre><code>{html.escape(chr(10).join(code_lines))}</code></pre>")
            continue

        if stripped in ("---", "***", "___"):
            out.append("<hr>")
            i += 1
            continue

        hm = re.match(r"^(#{1,4})\s+(.+)$", stripped)
        if hm:
            level = len(hm.group(1))
            title = hm.group(2).strip()
            base_slug = slugify(title)
            count = seen_slugs.get(base_slug, 0)
            seen_slugs[base_slug] = count + 1
            slug = base_slug if count == 0 else f"{base_slug}-{count + 1}"
            if level in (2, 3):
                toc.append({"level": str(level), "id": slug, "title": title})
            out.append(f'<h{level} id="{slug}">{render_inline(title)}</h{level}>')
            i += 1
            continue

        if "|" in stripped and i + 1 < n and _is_table_sep(lines[i + 1]):
            headers = _split_table_row(stripped)
            i += 2
            rows_html: list[str] = []
            while i < n and "|" in lines[i] and lines[i].strip():
                cols = _split_table_row(lines[i])
                tds = "".join(f"<td>{render_inline(c)}</td>" for c in cols)
                rows_html.append(f"<tr>{tds}</tr>")
                i += 1
            ths = "".join(f"<th>{render_inline(h)}</th>" for h in headers)
            out.append(
                f'<div class="table-wrap"><table class="data-grid"><thead><tr>{ths}</tr></thead>'
                f'<tbody>{"".join(rows_html)}</tbody></table></div>'
            )
            continue

        if stripped.startswith(">"):
            q_lines: list[str] = []
            while i < n and lines[i].strip().startswith(">"):
                q_lines.append(lines[i].strip().lstrip(">").strip())
                i += 1
            out.append(
                "<blockquote><p>"
                + "<br>".join(render_inline(q, fn_seen) for q in q_lines)
                + "</p></blockquote>"
            )
            continue

        if re.match(r"^\s*(?:[-*]|\d+\.)\s+", lines[i]):
            list_html, i = _parse_list_block(lines, i)
            out.append(list_html)
            continue

        p_lines: list[str] = []
        while i < n:
            cur = lines[i].strip()
            if not cur:
                break
            if p_lines and (
                cur in ("---", "***", "___")
                or cur.startswith(("```", ">"))
                or re.match(r"^(#{1,4}\s+|[-*]\s+|\d+\.\s+)", cur)
                or ("|" in lines[i] and i + 1 < n and _is_table_sep(lines[i + 1]))
            ):
                break
            p_lines.append(cur)
            i += 1
        out.append(f"<p>{render_inline(' '.join(p_lines), fn_seen)}</p>")

    if footnotes:
        toc.append({"level": "2", "id": "sources", "title": "Sources"})
        fn_items: list[str] = []
        for fid, ftext in footnotes:
            safe_id = html.escape(fid, quote=True)
            fn_items.append(
                f'<li id="fn-{safe_id}"><span class="fn-num">[{safe_id}]</span> '
                f'{render_inline(ftext)} '
                f'<a href="#fnref-{safe_id}" class="fn-back" aria-label="Back to citation {safe_id}">&#8617;</a></li>'
            )
        out.append(
            '<section class="sources-key" aria-label="Sources">'
            '<h2 id="sources">Sources</h2>'
            f'<ol class="sources-list">{"".join(fn_items)}</ol>'
            "</section>"
        )

    return "\n".join(out), toc


def layout_html(
    *,
    title: str,
    description: str,
    canonical_url: str,
    route_label: str,
    body_html: str,
    build_meta: dict[str, str],
    og_type: str = "website",
) -> str:
    t_esc = html.escape(title, quote=True)
    d_esc = html.escape(description, quote=True)
    u_esc = html.escape(canonical_url, quote=True)
    year = dt.date.today().year
    return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{t_esc}</title>
  <meta name="description" content="{d_esc}">
  <meta name="author" content="Tyler Gilman">
  <link rel="canonical" href="{u_esc}">
  <link rel="icon" type="image/svg+xml" href="/assets/favicon.svg">
  <meta property="og:site_name" content="{SITE_TITLE}">
  <meta property="og:title" content="{t_esc}">
  <meta property="og:description" content="{d_esc}">
  <meta property="og:type" content="{og_type}">
  <meta property="og:url" content="{u_esc}">
  <meta name="twitter:card" content="summary_large_image">
  <meta name="twitter:site" content="@nereus_inc">
  <meta name="twitter:title" content="{t_esc}">
  <meta name="twitter:description" content="{d_esc}">
  <link rel="alternate" type="application/rss+xml" title="{SITE_TITLE} RSS" href="/rss.xml">
  <link rel="stylesheet" href="/assets/style.css?v=3">
</head>
<body>
  <header class="site-header">
    <div class="header-inner">
      <a href="/" class="site-brand">Tyler Gilman</a>
      <nav class="site-nav" aria-label="Primary">
        <a href="/">Writing</a>
        <a href="https://usaid.tylergilman.com" target="_blank" rel="noopener noreferrer">USAID Archive</a>
        <a href="https://nereus.software" target="_blank" rel="noopener noreferrer">nereus.software</a>
        <a href="https://x.com/nereus_inc" target="_blank" rel="noopener noreferrer">X</a>
        <a href="https://github.com/TylerGilman" target="_blank" rel="noopener noreferrer">GitHub</a>
      </nav>
    </div>
  </header>

  {body_html}

  <footer class="site-footer">
    <div class="footer-inner">
      <span>© {year} Tyler Gilman · <a href="mailto:tyler@nereus.software">tyler@nereus.software</a></span>
      <span><a href="/rss.xml">RSS</a> · <a href="https://github.com/TylerGilman/TylerGilman.com" target="_blank" rel="noopener noreferrer">Source</a></span>
    </div>
  </footer>
</body>
</html>
"""


def build_paper_page(
    meta: dict[str, Any], body_md: str, build_meta: dict[str, str]
) -> tuple[str, dict[str, Any]]:
    slug = meta["slug"]
    title = meta["title"]
    subtitle = meta.get("subtitle", "")
    date_str = meta.get("date", "")
    summary = meta.get("summary", subtitle)
    archive_url = meta.get("archive_url", "")
    archive_label = meta.get("archive_label", "usaid.tylergilman.com")
    prose_only = "\n".join(ln for ln in body_md.splitlines() if not _FN_DEF_RE.match(ln.strip()))
    plain_words = re.sub(r"\[\^[^\]]+\]", "", re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", prose_only))
    word_count = len(plain_words.split())
    read_min = max(1, round(word_count / 230))
    cite_count = len(re.findall(r"usaid\.tylergilman\.com/doc/", body_md))

    article_html, toc = render_markdown(body_md)

    toc_items = "\n".join(
        f'<li class="toc-h{item["level"]}"><a href="#{item["id"]}">{html.escape(item["title"])}</a></li>'
        for item in toc
    )

    source_md_url = f"https://github.com/TylerGilman/TylerGilman.com/blob/main/content/papers/{slug}.md"

    body = f"""<main class="paper-shell">
  <aside class="toc-rail" aria-label="Table of contents">
    <div class="toc-head">Contents</div>
    <ul class="toc-list">
      {toc_items}
    </ul>
    <div class="toc-archive">
      Primary sources:<br>
      <a href="{html.escape(archive_url, quote=True)}" target="_blank" rel="noopener noreferrer">{html.escape(archive_label)}</a>
    </div>
  </aside>

  <article class="prose">
    <header class="article-head">
      <h1>{html.escape(title)}</h1>
      <p class="article-sub">{html.escape(subtitle)}</p>
      <div class="article-byline">
        By Tyler Gilman (<a href="mailto:tyler@nereus.software">tyler@nereus.software</a>) · {html.escape(date_str)} · {read_min} min read · Archive: <a href="{html.escape(archive_url, quote=True)}" target="_blank" rel="noopener noreferrer">{html.escape(archive_label)}</a>
      </div>
    </header>
    {article_html}
  </article>
</main>"""

    page_url = f"{SITE_URL}/papers/{slug}/"
    full_html = layout_html(
        title=f"{title} | {SITE_TITLE}",
        description=summary,
        canonical_url=page_url,
        route_label=f"/papers/{slug}/",
        body_html=body,
        build_meta=build_meta,
        og_type="article",
    )
    return full_html, {
        "slug": slug,
        "title": title,
        "subtitle": subtitle,
        "summary": summary,
        "date": date_str,
        "url": page_url,
        "archive_url": archive_url,
        "archive_label": archive_label,
        "word_count": word_count,
        "cite_count": cite_count,
        "source_md_url": source_md_url,
    }


def build_home_page(papers: list[dict[str, Any]], build_meta: dict[str, str]) -> str:
    paper_items: list[str] = []
    for p in papers:
        paper_items.append(
            f"""<li class="paper-item">
  <div class="paper-item-meta">{html.escape(p['date'])} · {p['cite_count']} primary-source citations</div>
  <a href="/papers/{p['slug']}/" class="paper-item-title">{html.escape(p['title'])}</a>
  <p class="paper-item-summary">{html.escape(p['summary'])}</p>
  <div class="paper-item-links">
    <a href="/papers/{p['slug']}/">Read paper</a>
    <a href="{html.escape(p['archive_url'], quote=True)}" target="_blank" rel="noopener noreferrer">Browse source archive ({html.escape(p['archive_label'])})</a>
  </div>
</li>"""
        )

    body = f"""<main class="index-shell">
  <section class="about-block">
    <h1>Tyler Gilman</h1>
    <p>
      Software developer and independent researcher. Studied <strong>Machine Learning at Northeastern University</strong>,
      interested in <strong>fintech</strong>, <strong>AI</strong>, and <strong>Linux</strong>.
    </p>
    <p>
      This site publishes primary-source investigations paired directly with open, searchable document archives.
      Every factual claim links straight to the underlying page so readers do not have to take institutional
      summaries on faith, mine included.
    </p>
    <div class="about-links">
      <a href="mailto:tyler@nereus.software">tyler@nereus.software</a>
      <a href="https://nereus.software" target="_blank" rel="noopener noreferrer">nereus.software</a>
      <a href="https://x.com/nereus_inc" target="_blank" rel="noopener noreferrer">X (@nereus_inc)</a>
      <a href="https://github.com/TylerGilman" target="_blank" rel="noopener noreferrer">GitHub</a>
    </div>
  </section>

  <section id="papers">
    <h2 class="section-heading">Writing</h2>
    <ul class="paper-list">
      {"".join(paper_items)}
    </ul>
  </section>

  <section id="archives">
    <h2 class="section-heading">Public Source Archive</h2>
    <div class="archive-box">
      <h3><a href="https://usaid.tylergilman.com/" target="_blank" rel="noopener noreferrer">USAID Files Archive (usaid.tylergilman.com)</a></h3>
      <p>
        Full-text and semantic search across all 248 documents (2,188 pages, 891 emails, 188 platform requests,
        and 2,097 visual redaction boxes) released on USAID.gov in November 2026.
      </p>
      <div class="archive-links">
        <a href="https://usaid.tylergilman.com/" target="_blank" rel="noopener noreferrer">Search Archive</a>
        <a href="https://usaid.tylergilman.com/meetings?group=csuite" target="_blank" rel="noopener noreferrer">C-Suite Meetings</a>
        <a href="https://usaid.tylergilman.com/requests" target="_blank" rel="noopener noreferrer">Platform Requests</a>
        <a href="https://usaid.tylergilman.com/redactions" target="_blank" rel="noopener noreferrer">Redactions</a>
        <a href="https://usaid.tylergilman.com/spending" target="_blank" rel="noopener noreferrer">Spending</a>
        <a href="https://usaid.tylergilman.com/timeline" target="_blank" rel="noopener noreferrer">Timeline</a>
      </div>
    </div>
  </section>
</main>"""

    return layout_html(
        title=f"{SITE_TITLE} | Primary-Source Investigations & Open Archives",
        description=SITE_DESCRIPTION,
        canonical_url=f"{SITE_URL}/",
        route_label="/",
        body_html=body,
        build_meta=build_meta,
    )


def build_rss(papers: list[dict[str, Any]]) -> str:
    items = []
    for p in papers:
        items.append(
            f"""  <item>
    <title>{html.escape(p['title'])}</title>
    <link>{html.escape(p['url'])}</link>
    <guid>{html.escape(p['url'])}</guid>
    <description>{html.escape(p['summary'])}</description>
  </item>"""
        )
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
<channel>
  <title>{SITE_TITLE}</title>
  <link>{SITE_URL}/</link>
  <description>{html.escape(SITE_DESCRIPTION)}</description>
{chr(10).join(items)}
</channel>
</rss>
"""


def build_sitemap(papers: list[dict[str, Any]]) -> str:
    urls = [f"  <url><loc>{SITE_URL}/</loc></url>"]
    for p in papers:
        urls.append(f"  <url><loc>{html.escape(p['url'])}</loc></url>")
    return (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        + "\n".join(urls)
        + "\n</urlset>\n"
    )


def main() -> None:
    if DIST_DIR.exists():
        shutil.rmtree(DIST_DIR)
    DIST_DIR.mkdir(parents=True)
    shutil.copytree(ASSETS_DIR, DIST_DIR / "assets")

    md_files = sorted(CONTENT_DIR.glob("*.md"))
    build_meta = {
        "rev": get_git_rev(),
        "built_utc": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"),
        "paper_count": str(len(md_files)),
    }

    papers: list[dict[str, Any]] = []
    for md_path in md_files:
        meta, body_md = parse_frontmatter(md_path.read_text(encoding="utf-8"))
        meta.setdefault("slug", md_path.stem)
        page_html, record = build_paper_page(meta, body_md, build_meta)
        out_dir = DIST_DIR / "papers" / record["slug"]
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "index.html").write_text(page_html, encoding="utf-8")
        papers.append(record)

    papers.sort(key=lambda r: r.get("date", ""), reverse=True)
    (DIST_DIR / "index.html").write_text(
        build_home_page(papers, build_meta), encoding="utf-8"
    )
    (DIST_DIR / "rss.xml").write_text(build_rss(papers), encoding="utf-8")
    (DIST_DIR / "sitemap.xml").write_text(build_sitemap(papers), encoding="utf-8")
    (DIST_DIR / "robots.txt").write_text(
        f"User-agent: *\nAllow: /\nSitemap: {SITE_URL}/sitemap.xml\n",
        encoding="utf-8",
    )
    (DIST_DIR / "_headers").write_text(
        "/*\n"
        "  X-Content-Type-Options: nosniff\n"
        "  Referrer-Policy: strict-origin-when-cross-origin\n"
        "  X-Frame-Options: DENY\n"
        "/assets/*\n"
        "  Cache-Control: public, max-age=31536000, immutable\n",
        encoding="utf-8",
    )
    print(f"Built {len(papers)} paper(s) into {DIST_DIR} (rev={build_meta['rev']})")


if __name__ == "__main__":
    main()
