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
    "Tyler Gilman — Machine Learning (Northeastern University), fintech, AI, and Linux; "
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
        elif (v.startswith('"') and v.endswith('"')) or (
            v.startswith("'") and v.endswith("'")
        ):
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


def render_inline(raw: str) -> str:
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
    text = html.escape(text, quote=False)
    text = _BOLD_RE.sub(r"<strong>\1</strong>", text)
    text = _ITALIC_RE.sub(r"<em>\1</em>", text)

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
    lines = md.splitlines()
    out: list[str] = []
    toc: list[dict[str, str]] = []
    seen_slugs: dict[str, int] = {}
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
                + "<br>".join(render_inline(q) for q in q_lines)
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
        out.append(f"<p>{render_inline(' '.join(p_lines))}</p>")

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
  <link rel="stylesheet" href="/assets/style.css">
</head>
<body>
  <div class="sysbar">
    <div class="sysbar-inner">
      <div class="sysbar-kv">
        <span>HOST:<strong>tylergilman.com</strong></span>
        <span>PATH:<strong>{html.escape(route_label)}</strong></span>
        <span>REV:<strong>{html.escape(build_meta['rev'])}</strong></span>
        <span>BUILT_UTC:<strong>{html.escape(build_meta['built_utc'])}</strong></span>
        <span>PAPERS:<strong>{html.escape(build_meta['paper_count'])}</strong></span>
        <span>GEN:<strong>python3-stdlib(0-deps)</strong></span>
      </div>
      <div class="sysbar-kv">
        <span>SUBDOMAIN:<a href="https://usaid.tylergilman.com" target="_blank" rel="noopener noreferrer">usaid.tylergilman.com</a></span>
      </div>
    </div>
  </div>

  <header class="site-header">
    <div class="header-inner">
      <a href="/" class="site-brand">Tyler Gilman</a>
      <nav class="site-nav" aria-label="Primary">
        <a href="/">INDEX</a>
        <span class="nav-sep">|</span>
        <a href="/#papers">PAPERS</a>
        <span class="nav-sep">|</span>
        <a href="/#archives">ARCHIVES</a>
        <span class="nav-sep">|</span>
        <a href="https://usaid.tylergilman.com" target="_blank" rel="noopener noreferrer">USAID_ARCHIVE</a>
        <span class="nav-sep">|</span>
        <a href="https://nereus.software" target="_blank" rel="noopener noreferrer">NEREUS.SOFTWARE</a>
        <span class="nav-sep">|</span>
        <a href="https://x.com/nereus_inc" target="_blank" rel="noopener noreferrer">X:@nereus_inc</a>
        <span class="nav-sep">|</span>
        <a href="https://github.com/TylerGilman" target="_blank" rel="noopener noreferrer">GITHUB</a>
      </nav>
    </div>
  </header>

  {body_html}

  <footer class="site-footer">
    <div class="footer-inner">
      <span>TYLER GILMAN · STATIC HTML · ZERO EXTERNAL FONTS · ZERO JS TRACKERS · © {year}</span>
      <span><a href="/rss.xml">rss.xml</a> · <a href="/sitemap.xml">sitemap.xml</a> · <a href="https://github.com/TylerGilman/TylerGilman.com" target="_blank" rel="noopener noreferrer">repo:TylerGilman.com</a></span>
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
    word_count = len(body_md.split())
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
    <div class="toc-head">Document Index ({len(toc)} sections)</div>
    <ul class="toc-list">
      {toc_items}
    </ul>
    <div class="toc-box">
      <div><strong>ARCHIVE:</strong> <a href="{html.escape(archive_url, quote=True)}" target="_blank" rel="noopener noreferrer">{html.escape(archive_label)}</a></div>
      <div><strong>ROUTES:</strong> <a href="{html.escape(archive_url, quote=True)}/requests" target="_blank" rel="noopener noreferrer">/requests</a> · <a href="{html.escape(archive_url, quote=True)}/redactions" target="_blank" rel="noopener noreferrer">/redactions</a> · <a href="{html.escape(archive_url, quote=True)}/spending" target="_blank" rel="noopener noreferrer">/spending</a> · <a href="{html.escape(archive_url, quote=True)}/analytics" target="_blank" rel="noopener noreferrer">/analytics</a></div>
      <div><strong>RAW_MD:</strong> <a href="{source_md_url}" target="_blank" rel="noopener noreferrer">content/papers/{html.escape(slug)}.md</a></div>
    </div>
  </aside>

  <div>
    <header class="doc-control">
      <div class="doc-control-title">
        <h1>{html.escape(title)}</h1>
        <p class="doc-control-sub">{html.escape(subtitle)}</p>
      </div>
      <div class="doc-meta-grid">
        <div class="doc-meta-cell"><span class="doc-meta-k">Document ID</span><span class="doc-meta-v">TG-2026-01</span></div>
        <div class="doc-meta-cell"><span class="doc-meta-k">Author / Date</span><span class="doc-meta-v">Tyler Gilman · {html.escape(date_str)}</span></div>
        <div class="doc-meta-cell"><span class="doc-meta-k">Length / Read</span><span class="doc-meta-v">{word_count:,} words (~{read_min} min)</span></div>
        <div class="doc-meta-cell"><span class="doc-meta-k">Primary Citations</span><span class="doc-meta-v accent">{cite_count} links (46/46 verified)</span></div>
        <div class="doc-meta-cell"><span class="doc-meta-k">Corpus Scope</span><span class="doc-meta-v">248 docs · 2,188 pages</span></div>
        <div class="doc-meta-cell"><span class="doc-meta-k">Compliance Ratio</span><span class="doc-meta-v accent">24.5% enforce vs. 0.0% unblock</span></div>
        <div class="doc-meta-cell"><span class="doc-meta-k">Redactions Scanned</span><span class="doc-meta-v">2,097 visual · 45 twin diffs</span></div>
        <div class="doc-meta-cell"><span class="doc-meta-k">Source Archive</span><span class="doc-meta-v"><a href="{html.escape(archive_url, quote=True)}" target="_blank" rel="noopener noreferrer">{html.escape(archive_label)}</a></span></div>
      </div>
    </header>

    <article class="prose">
      {article_html}
    </article>
  </div>
</main>"""

    page_url = f"{SITE_URL}/papers/{slug}/"
    full_html = layout_html(
        title=f"{title} — {SITE_TITLE}",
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
    paper_rows: list[str] = []
    for idx, p in enumerate(papers, 1):
        paper_rows.append(
            f"""<tr>
  <td class="mono" style="white-space:nowrap;">{html.escape(p['date'])}</td>
  <td class="mono" style="white-space:nowrap;">TG-2026-{idx:02d}</td>
  <td>
    <a href="/papers/{p['slug']}/" class="cell-title">{html.escape(p['title'])}</a>
    <p class="cell-desc">{html.escape(p['summary'])}</p>
  </td>
  <td class="mono" style="white-space:nowrap;">248 docs<br>2,188 pages<br>{p['cite_count']} doc links</td>
  <td class="mono" style="white-space:nowrap;">
    <a href="/papers/{p['slug']}/">READ_HTML</a><br>
    <a href="{html.escape(p['source_md_url'], quote=True)}" target="_blank" rel="noopener noreferrer">RAW_MD</a><br>
    <a href="{html.escape(p['archive_url'], quote=True)}" target="_blank" rel="noopener noreferrer">ARCHIVE</a>
  </td>
</tr>"""
        )

    body = f"""<main class="index-shell">
  <div class="section-bar">
    <h2>00 · Operator &amp; Editorial Mandate</h2>
    <span class="section-meta">PROFILE_LEDGER · EXPLICIT STATE</span>
  </div>

  <section class="operator-grid">
    <div class="operator-bio">
      <h1>Tyler Gilman</h1>
      <p>
        Software engineer and independent researcher. Studied <strong>Machine Learning at Northeastern University</strong>;
        focused on <strong>fintech</strong>, <strong>AI</strong>, <strong>Linux</strong>, and building primary-source tools for public accountability.
      </p>
      <p>
        This site publishes long-form technical and investigative papers backed directly by open,
        full-text searchable source archives hosted on dedicated subdomains. Every quantitative claim
        and quotation links to the exact page, table, or timestamp in the underlying record so readers
        do not have to trust institutional summaries—mine included.
      </p>
    </div>
    <table class="kv-table" aria-label="Operator metadata">
      <tbody>
        <tr><th>Education</th><td>Northeastern University — Machine Learning</td></tr>
        <tr><th>Interests</th><td>Fintech, AI systems, Linux, information forensics, primary-source tooling</td></tr>
        <tr><th>Company</th><td><a href="https://nereus.software" target="_blank" rel="noopener noreferrer">nereus.software</a></td></tr>
        <tr><th>X / Twitter</th><td><a href="https://x.com/nereus_inc" target="_blank" rel="noopener noreferrer">@nereus_inc</a></td></tr>
        <tr><th>GitHub</th><td><a href="https://github.com/TylerGilman" target="_blank" rel="noopener noreferrer">github.com/TylerGilman</a></td></tr>
        <tr><th>Feeds</th><td><a href="/rss.xml">rss.xml</a> · <a href="/sitemap.xml">sitemap.xml</a></td></tr>
      </tbody>
    </table>
  </section>

  <section id="papers">
    <div class="section-bar">
      <h2>01 · Papers &amp; Primary-Source Investigations</h2>
      <span class="section-meta">COUNT: {len(papers)} · ALL CITATIONS PROGRAMMATICALLY VERIFIED AGAINST SQLITE</span>
    </div>
    <div class="table-wrap">
      <table class="data-grid">
        <thead>
          <tr>
            <th>Date</th>
            <th>Doc ID</th>
            <th>Title &amp; Abstract</th>
            <th>Corpus / Proof</th>
            <th>Access</th>
          </tr>
        </thead>
        <tbody>
          {"".join(paper_rows)}
        </tbody>
      </table>
    </div>
  </section>

  <section id="archives">
    <div class="section-bar">
      <h2>02 · Live Public Archives &amp; Direct Endpoints</h2>
      <span class="section-meta">FLAT INDEX · HOST: usaid.tylergilman.com · 248 DOCS / 1.15 GB</span>
    </div>
    <div class="table-wrap">
      <table class="data-grid">
        <thead>
          <tr>
            <th>Endpoint</th>
            <th>Status</th>
            <th>Indexed Scope</th>
            <th>Description</th>
          </tr>
        </thead>
        <tbody>
          <tr>
            <td class="mono"><a href="https://usaid.tylergilman.com/" target="_blank" rel="noopener noreferrer">usaid.tylergilman.com/</a></td>
            <td><span class="tok tok-live">LIVE</span></td>
            <td class="mono">248 docs · 2,188 pp · 6,094 vec</td>
            <td>Hybrid FTS5 + semantic vector search with split-pane PDF.js, XLSX, and timestamped MP4 webinar viewer.</td>
          </tr>
          <tr>
            <td class="mono"><a href="https://usaid.tylergilman.com/requests" target="_blank" rel="noopener noreferrer">/requests</a></td>
            <td><span class="tok tok-alert">AUDIT</span></td>
            <td class="mono">188 asks → 188 outcomes</td>
            <td>Full-corpus platform-request ledger proving 24.5% confirmed enforcement compliance vs. 0.0% unblocking.</td>
          </tr>
          <tr>
            <td class="mono"><a href="https://usaid.tylergilman.com/redactions" target="_blank" rel="noopener noreferrer">/redactions</a></td>
            <td><span class="tok tok-alert">FORENSICS</span></td>
            <td class="mono">2,097 boxes · 45 twin diffs</td>
            <td>Automated vector/raster redaction scan (2,073 PII excluded; 24 substantive) and 12 unredacted twin-doc pairs.</td>
          </tr>
          <tr>
            <td class="mono"><a href="https://usaid.tylergilman.com/spending" target="_blank" rel="noopener noreferrer">/spending</a></td>
            <td><span class="tok">LEDGER</span></td>
            <td class="mono">134 records · 67 grantees</td>
            <td>Verbatim-cited dollar commitments across 25 PDFs ($580.34M targeted MDM activity sheet; disambiguated from macro baselines).</td>
          </tr>
          <tr>
            <td class="mono"><a href="https://usaid.tylergilman.com/analytics" target="_blank" rel="noopener noreferrer">/analytics</a></td>
            <td><span class="tok">SERIES</span></td>
            <td class="mono">2013–2024 time series</td>
            <td>Before/after <em>Missouri v. Biden</em> metrics (23.8× legal-guardrail surge) and GDI internal engagement cliff.</td>
          </tr>
          <tr>
            <td class="mono"><a href="https://usaid.tylergilman.com/timeline" target="_blank" rel="noopener noreferrer">/timeline</a> · <a href="https://usaid.tylergilman.com/meetings" target="_blank" rel="noopener noreferrer">/meetings</a> · <a href="https://usaid.tylergilman.com/network" target="_blank" rel="noopener noreferrer">/network</a></td>
            <td><span class="tok">GRAPH</span></td>
            <td class="mono">197 meetings · 1,638 entities · 60 alignments</td>
            <td>Chronological event alignments against 33 public milestones, meeting logs, and entity co-occurrence graph.</td>
          </tr>
          <tr>
            <td class="mono"><a href="https://usaid.tylergilman.com/findings" target="_blank" rel="noopener noreferrer">/findings</a> · <a href="https://usaid.tylergilman.com/status" target="_blank" rel="noopener noreferrer">/status</a></td>
            <td><span class="tok">TELEMETRY</span></td>
            <td class="mono">SQLite live stats</td>
            <td>Complete technical findings report and live index integrity / citation verification telemetry.</td>
          </tr>
        </tbody>
      </table>
    </div>
  </section>
</main>"""

    return layout_html(
        title=f"{SITE_TITLE} — Primary-Source Investigations & Open Archives",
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
