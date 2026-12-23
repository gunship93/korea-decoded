#!/usr/bin/env python3
"""Korea Decoded — static blog builder.

Reads content/posts/*.md, content/pages/*.md and content/faq/*.json and writes a
git-publishable static site into the repository root. GitHub Pages serves it from
the project subpath /korea-decoded/, so every internal URL, asset path, canonical
and feed link is prefixed with site.json's "base_path".

Standard library only (Pillow is optional and only used for image dimensions).

Usage:
    python3 scripts/build.py            # build
    python3 scripts/build.py --check    # validate sources without writing files
"""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import sys
from datetime import date, datetime, timezone, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONTENT = ROOT / "content"
POSTS_DIR = CONTENT / "posts"
PAGES_DIR = CONTENT / "pages"
FAQ_DIR = CONTENT / "faq"
SITE_FILE = CONTENT / "site.json"
IMAGES_DIR = ROOT / "assets" / "images"

KST = timezone(timedelta(hours=9))

GENERATED = [
    "index.html",
    "404.html",
    "about",
    "privacy",
    "contact",
    "posts",
    "category",
    "sitemap.xml",
    "rss.xml",
    "robots.txt",
    ".nojekyll",
]


# ---------------------------------------------------------------- helpers

def die(msg: str) -> None:
    print(f"build failed: {msg}", file=sys.stderr)
    sys.exit(1)


def e(text: str) -> str:
    return html.escape(str(text), quote=True)


def load_site() -> dict:
    if not SITE_FILE.exists():
        die(f"missing {SITE_FILE}")
    site = json.loads(SITE_FILE.read_text(encoding="utf-8"))
    for key in ("title", "description", "base_url", "base_path"):
        if not site.get(key):
            die(f"content/site.json needs '{key}'")
    site["base_url"] = site["base_url"].rstrip("/")
    site["base_path"] = "/" + site["base_path"].strip("/")
    site.setdefault("tagline", site["description"])
    site.setdefault("lang", "en")
    site.setdefault("author", "")
    site.setdefault("og_locale", "en_US")
    site.setdefault("categories", [])
    return site


def slugify(text: str) -> str:
    text = text.strip().lower()
    text = re.sub(r"[^0-9a-z]+", "-", text)
    return re.sub(r"-{2,}", "-", text).strip("-")


def rel_url(site: dict, path: str) -> str:
    """'/posts/x/' -> '/korea-decoded/posts/x/' (idempotent). External URLs pass through."""
    if path.startswith(("http://", "https://", "mailto:", "tel:", "#", "data:")):
        return path
    if not path.startswith("/"):
        path = "/" + path
    bp = site["base_path"]
    if path == bp or path.startswith(bp + "/"):
        return path
    return bp + ("/" if path == "/" else path)


def abs_url(site: dict, path: str) -> str:
    """Absolute URL for a site-root path ('/' or '/posts/x/'). base_url already ends with base_path."""
    if path.startswith("http://") or path.startswith("https://"):
        return path
    if not path.startswith("/"):
        path = "/" + path
    return site["base_url"] + path


IMAGE_SIZE_CACHE: dict[str, tuple[int, int] | None] = {}


def image_size(rel_path: str) -> tuple[int, int] | None:
    """Pixel size of an assets/images file, read with Pillow when available."""
    key = rel_path.lstrip("/")
    if key in IMAGE_SIZE_CACHE:
        return IMAGE_SIZE_CACHE[key]
    size = None
    try:
        from PIL import Image
        with Image.open(ROOT / key) as im:
            size = im.size
    except Exception:
        size = None
    IMAGE_SIZE_CACHE[key] = size
    return size


MIME = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png",
        ".webp": "image/webp", ".gif": "image/gif", ".svg": "image/svg+xml"}


def jsonld_script(data: dict) -> str:
    raw = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    return ('<script type="application/ld+json">'
            + raw.replace("</", "<\\/") + "</script>\n")


def rfc822(dt: datetime) -> str:
    return dt.astimezone(KST).strftime("%a, %d %b %Y %H:%M:%S %z")


def nice_date(dt: datetime) -> str:
    return f"{dt.strftime('%B')} {dt.day}, {dt.year}"


# ---------------------------------------------------------------- frontmatter

def parse_frontmatter(raw: str, path: Path) -> tuple[dict, str]:
    if not raw.startswith("---"):
        die(f"{path.name}: file must start with '---' frontmatter")
    parts = re.split(r"^---\s*$", raw, maxsplit=2, flags=re.MULTILINE)
    if len(parts) < 3:
        die(f"{path.name}: frontmatter '---' is not closed")
    head, body = parts[1], parts[2]
    meta: dict = {}
    for line in head.splitlines():
        line = line.rstrip()
        if not line or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            die(f"{path.name}: cannot parse frontmatter line -> {line!r}")
        key, value = line.split(":", 1)
        key, value = key.strip(), value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key in ("tags", "categories"):
            meta[key] = [v.strip() for v in value.split(",") if v.strip()]
        elif key in ("draft", "featured"):
            meta[key] = value.lower() in ("true", "yes", "1")
        else:
            meta[key] = value
    return meta, body.lstrip("\n")


def parse_date(value: str, path: Path) -> datetime:
    raw = (value or "").strip()
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S",
                "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt).replace(tzinfo=KST)
        except ValueError:
            continue
    die(f"{path.name}: bad date -> {value!r} (e.g. 2026-12-23 09:00)")


# ---------------------------------------------------------------- markdown

def inline(site: dict, text: str) -> str:
    stash: list[str] = []

    def keep(fragment: str) -> str:
        stash.append(fragment)
        return f"\x00{len(stash) - 1}\x00"

    text = re.sub(r"`([^`]+)`", lambda m: keep(f"<code>{e(m.group(1))}</code>"), text)
    # Keep small inline HTML tags (e.g. <a href="..."> in source lists) instead of escaping them.
    text = re.sub(r"</?(?:a|abbr|b|br|em|i|kbd|mark|small|span|strong|sub|sup)\b[^>]*>",
                  lambda m: keep(m.group(0)), text)
    text = e(text)

    def img(m: re.Match) -> str:
        alt, src = m.group(1), m.group(2)
        title = m.group(3)
        attrs = [f'src="{e(rel_url(site, src))}"', f'alt="{e(alt)}"']
        if title:
            attrs.append(f'title="{e(title)}"')
        if src.startswith("/assets/images/"):
            size = image_size(src)
            if size:
                attrs.append(f'width="{size[0]}"')
                attrs.append(f'height="{size[1]}"')
        attrs.append('loading="lazy"')
        attrs.append('decoding="async"')
        return keep("<img " + " ".join(attrs) + ">")

    text = re.sub(r"!\[([^\]]*)\]\(([^)\s]+)(?:\s+\"([^\"]*)\")?\)", img, text)

    def link(m: re.Match) -> str:
        label, href, title = m.group(1), m.group(2), m.group(3)
        attrs = [f'href="{e(rel_url(site, href))}"']
        if title:
            attrs.append(f'title="{e(title)}"')
        if href.startswith("http"):
            attrs.append('rel="noopener"')
        return keep(f'<a {" ".join(attrs)}>{label}</a>')

    text = re.sub(r"\[([^\]]+)\]\(([^)\s]+)(?:\s+\"([^\"]*)\")?\)", link, text)
    text = re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<![\w*])\*([^*\n]+)\*(?![\w*])", r"<em>\1</em>", text)
    text = re.sub(r"~~([^~]+)~~", r"<del>\1</del>", text)
    text = re.sub(r"\x00(\d+)\x00", lambda m: stash[int(m.group(1))], text)
    return text


def md_to_html(site: dict, md: str) -> str:
    lines = md.replace("\r\n", "\n").split("\n")
    out: list[str] = []
    i, n = 0, len(lines)
    first_para = [True]

    def flush_paragraph(buf: list[str]) -> None:
        if buf:
            joined = " ".join(s.strip() for s in buf)
            cls = ' class="lead"' if first_para[0] else ""
            first_para[0] = False
            out.append(f"<p{cls}>" + inline(site, joined) + "</p>")
            buf.clear()

    para: list[str] = []
    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            flush_paragraph(para)
            i += 1
            continue

        if stripped.startswith("```"):
            flush_paragraph(para)
            lang = stripped[3:].strip()
            i += 1
            code: list[str] = []
            while i < n and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1
            cls = f' class="language-{e(lang)}"' if lang else ""
            out.append(f"<pre><code{cls}>" + e("\n".join(code)) + "</code></pre>")
            continue

        if re.fullmatch(r"(\*\s*){3,}|(-\s*){3,}|(_\s*){3,}", stripped):
            flush_paragraph(para)
            out.append("<hr>")
            i += 1
            continue

        m = re.match(r"^(#{1,6})\s+(.*)$", stripped)
        if m:
            flush_paragraph(para)
            level = len(m.group(1))
            text = m.group(2).strip()
            aid = slugify(re.sub(r"[`*_~]", "", text))
            anchor = f' id="{e(aid)}"' if aid and level in (2, 3) else ""
            out.append(f"<h{level}{anchor}>{inline(site, text)}</h{level}>")
            i += 1
            continue

        if stripped.startswith("|") and i + 1 < n and re.match(r"^\|[\s:|-]+\|?$", lines[i + 1].strip()):
            flush_paragraph(para)
            header = [c.strip() for c in stripped.strip("|").split("|")]
            i += 2
            rows: list[list[str]] = []
            while i < n and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            t = ['<div class="table-wrap"><table>', "<thead><tr>"]
            t += [f"<th>{inline(site, c)}</th>" for c in header]
            t.append("</tr></thead><tbody>")
            for row in rows:
                t.append("<tr>" + "".join(f"<td>{inline(site, c)}</td>" for c in row) + "</tr>")
            t.append("</tbody></table></div>")
            out.append("".join(t))
            continue

        if stripped.startswith(">"):
            flush_paragraph(para)
            quote: list[str] = []
            while i < n and lines[i].strip().startswith(">"):
                quote.append(lines[i].strip()[1:].strip())
                i += 1
            out.append("<blockquote>" + md_to_html(site, "\n".join(quote)) + "</blockquote>")
            continue

        if re.match(r"^([-*+]|\d+\.)\s+", stripped):
            flush_paragraph(para)
            ordered = bool(re.match(r"^\d+\.", stripped))
            items: list[str] = []
            checklist = False
            while i < n:
                cur = lines[i]
                if not cur.strip():
                    if i + 1 < n and re.match(r"^\s*([-*+]|\d+\.)\s+", lines[i + 1]):
                        i += 1
                        continue
                    break
                mm = re.match(r"^\s*([-*+]|\d+\.)\s+(.*)$", cur)
                if not mm:
                    break
                body = mm.group(2).strip()
                task = re.match(r"^\[( |x|X)\]\s+(.*)$", body)
                if task and not ordered:
                    checklist = True
                    done = task.group(1).lower() == "x"
                    items.append(
                        f'<li class="task{" done" if done else ""}">'
                        f'<span class="box" aria-hidden="true">{"✓" if done else ""}</span>'
                        f'<span>{inline(site, task.group(2).strip())}</span></li>')
                else:
                    items.append(f"<li>{inline(site, body)}</li>")
                i += 1
            tag = "ol" if ordered else "ul"
            cls = ' class="checklist"' if checklist else ""
            out.append(f"<{tag}{cls}>" + "".join(items) + f"</{tag}>")
            continue

        # Raw HTML blocks (callouts, figures) pass through untouched.
        if stripped.startswith("<") and re.match(r"^</?[a-zA-Z]", stripped):
            flush_paragraph(para)
            block: list[str] = []
            while i < n and lines[i].strip():
                block.append(lines[i])
                i += 1
            out.append("\n".join(block))
            continue

        para.append(line)
        i += 1

    flush_paragraph(para)
    return "\n".join(out)


def fix_raw_html(site: dict, body_html: str) -> str:
    """Prefix root-relative href/src inside raw HTML blocks with base_path."""
    bp = site["base_path"]

    def repl(m: re.Match) -> str:
        attr, quote, url = m.group(1), m.group(2), m.group(3)
        if url.startswith(bp + "/") or url == bp:
            return m.group(0)
        return f'{attr}={quote}{bp}{url}{quote}'

    return re.sub(r'\b(href|src)=(["\'])(/[^"\']*)\2', repl, body_html)


# ---------------------------------------------------------------- content

def load_posts(site: dict) -> list[dict]:
    if not POSTS_DIR.exists():
        die(f"missing {POSTS_DIR}")
    cats = {c["name"]: c for c in site["categories"]}
    posts: list[dict] = []
    for path in sorted(POSTS_DIR.glob("*.md")):
        meta, body = parse_frontmatter(path.read_text(encoding="utf-8"), path)
        if meta.get("draft"):
            continue
        title = (meta.get("title") or "").strip()
        if not title:
            die(f"{path.name}: 'title' is required")
        if not meta.get("date"):
            die(f"{path.name}: 'date' is required")
        published = parse_date(meta["date"], path)
        if meta.get("updated"):
            updated = parse_date(meta["updated"], path)
            if re.fullmatch(r"\d{4}-\d{2}-\d{2}", meta["updated"].strip()):
                updated = updated.replace(hour=published.hour, minute=published.minute)
        else:
            updated = published
        slug = slugify(meta.get("slug") or re.sub(r"^\d{4}-\d{2}-\d{2}-", "", path.stem))
        category = (meta.get("category") or "").strip()
        if category and category not in cats:
            die(f"{path.name}: unknown category {category!r} (add it to site.json)")
        cat = cats.get(category, {})
        body_md = body
        body_html = fix_raw_html(site, md_to_html(site, body_md))
        plain = html.unescape(re.sub(r"<[^>]+>", " ", body_html))
        words = len(re.findall(r"[A-Za-z0-9'’₩$%-]+", plain))
        excerpt = (meta.get("excerpt") or "").strip()
        if not excerpt:
            first = next((p for p in re.findall(r"<p[^>]*>(.*?)</p>", body_html) if p), "")
            excerpt = html.unescape(re.sub(r"<[^>]+>", "", first))[:160]
        image = (meta.get("image") or "").strip()
        image_file = ROOT / image.lstrip("/") if image else None
        if image and (image_file is None or not image_file.exists()):
            die(f"{path.name}: image not found -> {image}")
        faq_path = FAQ_DIR / f"{slug}.json"
        faq = json.loads(faq_path.read_text(encoding="utf-8")) if faq_path.exists() else []
        posts.append({
            "path": path,
            "slug": slug,
            "title": title,
            "seo_title": (meta.get("seo_title") or "").strip(),
            "date": published,
            "updated": updated,
            "category": category,
            "category_slug": cat.get("slug", ""),
            "tags": meta.get("tags") or [],
            "excerpt": excerpt,
            "body": body_html,
            "image": image,
            "image_alt": (meta.get("image_alt") or title).strip(),
            "image_caption": (meta.get("image_caption") or "").strip(),
            "faq": faq,
            "featured": bool(meta.get("featured")),
            "read_min": max(1, round(words / 230)),
            "words": words,
            "url": f"/posts/{slug}/",
        })
    if not posts:
        die("no posts found in content/posts/")
    posts.sort(key=lambda p: p["date"], reverse=True)
    seen: set[str] = set()
    for p in posts:
        if p["slug"] in seen:
            die(f"duplicate slug: {p['slug']}")
        seen.add(p["slug"])
    return posts


def load_page(site: dict, name: str) -> dict:
    path = PAGES_DIR / f"{name}.md"
    if not path.exists():
        die(f"missing page {path}")
    meta, body = parse_frontmatter(path.read_text(encoding="utf-8"), path)
    return {
        "name": name,
        "title": meta.get("title") or name.title(),
        "description": meta.get("description") or site["description"],
        "heading": meta.get("heading") or meta.get("title") or name.title(),
        "eyebrow": meta.get("eyebrow") or "",
        "body": fix_raw_html(site, md_to_html(site, body)),
        "url": f"/{name}/",
    }


# ---------------------------------------------------------------- JSON-LD

def website_node(site: dict) -> dict:
    return {
        "@type": "WebSite",
        "@id": f"{site['base_url']}/#website",
        "url": f"{site['base_url']}/",
        "name": site["title"],
        "alternateName": site["tagline"],
        "description": site["description"],
        "inLanguage": site["lang"],
        "publisher": {"@id": f"{site['base_url']}/#org"},
    }


def org_node(site: dict) -> dict:
    rel = (site.get("logo") or "assets/images/logo.png").lstrip("/")
    logo = {"@type": "ImageObject", "url": f"{site['base_url']}/{rel}"}
    size = image_size(rel)
    if size:
        logo["width"], logo["height"] = size
    node = {
        "@type": "Organization",
        "@id": f"{site['base_url']}/#org",
        "name": site["title"],
        "url": f"{site['base_url']}/",
        "logo": logo,
        "description": site["tagline"],
    }
    if site.get("github"):
        node["sameAs"] = [f"https://github.com/{site['github']}"]
    return node


def person_node(site: dict) -> dict:
    return {
        "@type": "Person",
        "@id": f"{site['base_url']}/#rick",
        "name": site.get("author") or "Rick",
        "url": f"{site['base_url']}/about/",
        "description": "Rick writes Korea Decoded from Seoul, checking each guide against official Korean government and operator sources.",
    }


def breadcrumb_node(site: dict, trail: list[tuple[str, str]]) -> dict:
    return {
        "@type": "BreadcrumbList",
        "@id": f"{site['base_url']}{trail[-1][1]}#breadcrumb",
        "itemListElement": [
            {"@type": "ListItem", "position": idx, "name": name,
             "item": f"{site['base_url']}{path}"}
            for idx, (name, path) in enumerate(trail, start=1)
        ],
    }


def crumbs_html(site: dict, trail: list[tuple[str, str]]) -> str:
    items = []
    for idx, (name, path) in enumerate(trail):
        if idx == len(trail) - 1:
            items.append(f'<span aria-current="page">{e(name)}</span>')
        else:
            items.append(f'<a href="{e(rel_url(site, path))}">{e(name)}</a>')
    sep = '<span class="crumb-sep" aria-hidden="true">/</span>'
    return f'<nav class="crumbs" aria-label="Breadcrumb">{sep.join(items)}</nav>'


def faq_node(site: dict, post: dict) -> dict:
    return {
        "@type": "FAQPage",
        "@id": f"{site['base_url']}{post['url']}#faq",
        "mainEntity": [
            {"@type": "Question", "name": item["question"],
             "acceptedAnswer": {"@type": "Answer", "text": item["answer"]}}
            for item in post["faq"]
        ],
    }


def blogposting_node(site: dict, post: dict) -> dict:
    node = {
        "@type": "BlogPosting",
        "@id": f"{site['base_url']}{post['url']}#article",
        "headline": post["title"],
        "description": post["excerpt"],
        "datePublished": post["date"].isoformat(),
        "dateModified": post["updated"].isoformat(),
        "inLanguage": site["lang"],
        "author": {"@id": f"{site['base_url']}/#rick"},
        "publisher": {"@id": f"{site['base_url']}/#org"},
        "isPartOf": {"@id": f"{site['base_url']}/#website"},
        "mainEntityOfPage": f"{site['base_url']}{post['url']}",
        "url": f"{site['base_url']}{post['url']}",
        "articleSection": post["category"],
        "wordCount": post["words"],
        "keywords": ", ".join(post["tags"]),
    }
    if post["image"]:
        img = {"@type": "ImageObject",
               "url": f"{site['base_url']}/{post['image'].lstrip('/')}"}
        size = image_size(post["image"])
        if size:
            img["width"], img["height"] = size
        node["image"] = img
    return node


# ---------------------------------------------------------------- HTML shell

def head(site: dict, *, title: str, description: str, canonical_path: str,
         image: str = "", page_type: str = "website", extra_head: str = "",
         og_title: str = "", og_description: str = "", image_alt: str = "",
         article: dict | None = None,
         robots: str = "index,follow,max-image-preview:large",
         jsonld_nodes: list[dict] | None = None) -> str:
    canonical = abs_url(site, canonical_path)
    rel_image = (image or "assets/images/og-default.webp").lstrip("/")
    og_image = f"{site['base_url']}/{rel_image}"
    og_title = og_title or title
    og_description = og_description or description

    lines = [
        '<meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width, initial-scale=1">',
        f'<title>{e(title)}</title>',
        f'<meta name="description" content="{e(description)}">',
        f'<meta name="robots" content="{e(robots)}">',
        f'<link rel="canonical" href="{e(canonical)}">',
    ]
    if site.get("author"):
        lines.append(f'<meta name="author" content="{e(site["author"])}">')
    for name, key in (("google-site-verification", "google_site_verification"),
                      ("msvalidate.01", "bing_site_verification")):
        if site.get(key):
            lines.append(f'<meta name="{name}" content="{e(site[key])}">')

    lines += [
        f'<meta property="og:type" content="{e(page_type)}">',
        f'<meta property="og:site_name" content="{e(site["title"])}">',
        f'<meta property="og:title" content="{e(og_title)}">',
        f'<meta property="og:description" content="{e(og_description)}">',
        f'<meta property="og:url" content="{e(canonical)}">',
        f'<meta property="og:image" content="{e(og_image)}">',
    ]
    suffix = Path(rel_image).suffix.lower()
    if suffix in MIME:
        lines.append(f'<meta property="og:image:type" content="{MIME[suffix]}">')
    size = image_size(rel_image)
    if size:
        lines.append(f'<meta property="og:image:width" content="{size[0]}">')
        lines.append(f'<meta property="og:image:height" content="{size[1]}">')
    lines += [
        f'<meta property="og:image:alt" content="{e(image_alt or og_title)}">',
        f'<meta property="og:locale" content="{e(site["og_locale"])}">',
        '<meta name="twitter:card" content="summary_large_image">',
        f'<meta name="twitter:title" content="{e(og_title)}">',
        f'<meta name="twitter:description" content="{e(og_description)}">',
        f'<meta name="twitter:image" content="{e(og_image)}">',
    ]
    if article:
        if article.get("published"):
            lines.append(f'<meta property="article:published_time" content="{e(article["published"])}">')
        if article.get("modified"):
            lines.append(f'<meta property="article:modified_time" content="{e(article["modified"])}">')
        if article.get("section"):
            lines.append(f'<meta property="article:section" content="{e(article["section"])}">')
        for tag in article.get("tags") or []:
            lines.append(f'<meta property="article:tag" content="{e(tag)}">')
    lines += [
        '<meta name="theme-color" content="#faf5ec" media="(prefers-color-scheme: light)">',
        '<meta name="theme-color" content="#111a24" media="(prefers-color-scheme: dark)">',
        f'<link rel="icon" href="{e(rel_url(site, "/" + site["favicon"]))}" type="image/svg+xml">',
        f'<link rel="apple-touch-icon" href="{e(rel_url(site, "/" + site["apple_touch_icon"]))}">',
        f'<link rel="alternate" type="application/rss+xml" title="{e(site["title"])} RSS" href="{e(rel_url(site, "/rss.xml"))}">',
        f'<link rel="stylesheet" href="{e(rel_url(site, "/assets/css/style.css"))}">',
    ]
    ads = ""
    if site.get("adsense_client"):
        ads = ('<script async src="https://pagead2.googlesyndication.com/pagead/js/'
               f'adsbygoogle.js?client={e(site["adsense_client"])}" crossorigin="anonymous"></script>\n')
    ld = ""
    if jsonld_nodes:
        ld = jsonld_script({"@context": "https://schema.org", "@graph": jsonld_nodes})

    brand_mark = '<span class="brand-mark" aria-hidden="true"><svg viewBox="0 0 32 32" width="26" height="26"><rect width="32" height="32" rx="8" fill="currentColor"/><path d="M16 6c-3.9 0-7 3-7 6.9 0 5.1 7 13.1 7 13.1s7-8 7-13.1C23 9 19.9 6 16 6zm0 9.6a2.7 2.7 0 1 1 0-5.4 2.7 2.7 0 0 1 0 5.4z" fill="#faf5ec"/></svg></span>'
    nav_links = [("Home", "/"), ("About", "/about/"), ("Contact", "/contact/")]
    nav_html = "".join(
        f'<a href="{e(rel_url(site, path))}"{" aria-current=\"page\"" if path == canonical_path else ""}>{e(label)}</a>'
        for label, path in nav_links)
    cat_links = "".join(
        f'<a href="{e(rel_url(site, "/category/" + c["slug"] + "/"))}">{e(c["name"])}</a>'
        for c in site["categories"])

    return ("<!DOCTYPE html>\n"
            f'<html lang="{e(site["lang"])}">\n<head>\n'
            + "\n".join(lines) + "\n"
            + ads + extra_head + ld + "</head>\n<body>\n"
            + '<a class="skip" href="#main">Skip to content</a>\n'
            + f"""<header class="site-header">
  <div class="wrap header-inner">
    <a class="brand" href="{e(rel_url(site, "/"))}" aria-label="{e(site['title'])} home">{brand_mark}<span class="brand-text"><span class="brand-name">{e(site['title'])}</span><span class="brand-sub">Seoul, side by side</span></span></a>
    <nav class="site-nav" aria-label="Main menu">{nav_html}<a href="{e(rel_url(site, "/rss.xml"))}" class="nav-rss">RSS</a></nav>
  </div>
  <div class="wrap cat-bar"><nav class="cat-nav" aria-label="Topics">{cat_links}</nav></div>
</header>
""")


def foot(site: dict) -> str:
    year = date.today().year
    return f"""<footer class="site-footer">
  <div class="wrap footer-inner">
    <div class="footer-brand">
      <p class="footer-title">{e(site['title'])}</p>
      <p class="footer-tag">{e(site['tagline'])}</p>
    </div>
    <nav class="footer-nav" aria-label="Footer">
      <a href="{e(rel_url(site, "/about/"))}">About</a>
      <a href="{e(rel_url(site, "/privacy/"))}">Privacy</a>
      <a href="{e(rel_url(site, "/contact/"))}">Contact</a>
      <a href="{e(rel_url(site, "/rss.xml"))}">RSS</a>
      <a href="https://github.com/{e(site.get('github', ''))}/{e(site.get('repo', ''))}" rel="noopener">GitHub</a>
    </nav>
  </div>
  <div class="wrap footer-note">
    <p>© {year} {e(site['title'])}. Written by {e(site.get('author', 'Rick'))}. Rules change — every guide links its official sources and shows the date it was last checked.</p>
  </div>
</footer>
</body>
</html>
"""


def post_card(site: dict, post: dict, *, large: bool = False) -> str:
    cls = "post-card post-card-large" if large else "post-card"
    img = ""
    if post["image"]:
        size = image_size(post["image"])
        dims = f' width="{size[0]}" height="{size[1]}"' if size else ""
        img = (f'<a class="card-thumb" href="{e(rel_url(site, post["url"]))}" tabindex="-1" aria-hidden="true">'
               f'<img src="{e(rel_url(site, post["image"]))}" alt="{e(post["image_alt"])}"{dims} loading="lazy" decoding="async"></a>')
    cat = (f'<a class="chip" href="{e(rel_url(site, "/category/" + post["category_slug"] + "/"))}">{e(post["category"])}</a>'
           if post["category"] else "")
    return f"""<article class="{cls}">
  {img}
  <div class="card-body">
    <div class="card-meta">{cat}<time datetime="{post['date'].strftime('%Y-%m-%d')}">{e(nice_date(post['date']))}</time><span>{post['read_min']} min read</span></div>
    <h3 class="card-title"><a href="{e(rel_url(site, post['url']))}">{e(post['title'])}</a></h3>
    <p class="card-excerpt">{e(post['excerpt'])}</p>
    <a class="card-more" href="{e(rel_url(site, post['url']))}" aria-label="Read {e(post['title'])}">Read the guide <span aria-hidden="true">→</span></a>
  </div>
</article>"""


# ---------------------------------------------------------------- pages

def build_home(site: dict, posts: list[dict]) -> str:
    featured = next((p for p in posts if p["featured"]), posts[0])
    rest = [p for p in posts if p["slug"] != featured["slug"]]
    cats = site["categories"]
    counts = {c["slug"]: sum(1 for p in posts if p["category_slug"] == c["slug"]) for c in cats}
    cat_cards = "".join(
        f'<a class="cat-card" href="{e(rel_url(site, "/category/" + c["slug"] + "/"))}">'
        f'<span class="cat-name">{e(c["name"])}</span>'
        f'<span class="cat-desc">{e(c["description"])}</span>'
        f'<span class="cat-count">{counts[c["slug"]]} guide{"s" if counts[c["slug"]] != 1 else ""} →</span></a>'
        for c in cats)

    title = "Korea Decoded — No-Fluff Korea Travel Guides"
    description = site["description"]
    nodes = [website_node(site), org_node(site), person_node(site)]
    item_list = {
        "@type": "ItemList",
        "@id": f"{site['base_url']}/#list",
        "itemListElement": [
            {"@type": "ListItem", "position": idx, "url": f"{site['base_url']}{p['url']}",
             "name": p["title"]}
            for idx, p in enumerate(posts, start=1)
        ],
    }
    nodes.append(item_list)

    hero = f"""<section class="hero">
  <div class="wrap hero-inner">
    <p class="eyebrow">Updated for 2027 arrivals · checked {e(nice_date(featured['updated']))}</p>
    <h1>Korea, decoded.<br><span class="hero-soft">No fluff, just what works.</span></h1>
    <p class="hero-lead">{e(site['tagline'])}</p>
    <div class="hero-actions">
      <a class="btn btn-primary" href="{e(rel_url(site, featured['url']))}">Start with: {e(featured['title'].split(':')[0])} <span aria-hidden="true">→</span></a>
      <a class="btn btn-ghost" href="{e(rel_url(site, '/about/'))}">How we check guides</a>
    </div>
    <ul class="hero-facts">
      <li><strong>Official sources</strong> linked at the bottom of every guide</li>
      <li><strong>Last-checked dates</strong> printed on every page</li>
      <li><strong>No sponsored placements</strong>, no affiliate links</li>
    </ul>
  </div>
</section>"""

    latest_html = ""
    if rest:
        cards = "".join(post_card(site, p) for p in rest)
        latest_html = f"""<section class="section" aria-labelledby="latest">
  <div class="wrap">
    <div class="section-head"><h2 id="latest">All guides</h2><p>Short, practical, and written for the moment you're standing in the airport queue.</p></div>
    <div class="post-grid">{cards}</div>
  </div>
</section>"""

    body = f"""<main id="main">
{hero}
<section class="section featured-section" aria-labelledby="featured">
  <div class="wrap">
    <div class="section-head"><h2 id="featured">Start here</h2><p>The guide most people need first.</p></div>
    {post_card(site, featured, large=True)}
  </div>
</section>
{latest_html}
<section class="section" aria-labelledby="topics">
  <div class="wrap">
    <div class="section-head"><h2 id="topics">Browse by topic</h2><p>Four buckets. Every guide fits in exactly one.</p></div>
    <div class="cat-grid">{cat_cards}</div>
  </div>
</section>
<section class="section how-section" aria-labelledby="how">
  <div class="wrap how-box">
    <div>
      <h2 id="how">How Korea Decoded is written</h2>
      <p>Every guide starts with an official Korean government or operator page — the Ministry of Justice, Korea Tourism Organization, Incheon Airport, Seoul Metro or the shop's own policy — and then gets tested against the small, annoying details that actually trip people up. When something is still unannounced or a rule is applied branch by branch, the guide says so instead of guessing.</p>
    </div>
    <div class="how-meta">
      <dl>
        <div><dt>Written by</dt><dd>Rick, in Seoul</dd></div>
        <div><dt>Last build</dt><dd>{e(nice_date(datetime.now(KST)))}</dd></div>
        <div><dt>Guides live</dt><dd>{len(posts)}</dd></div>
      </dl>
    </div>
  </div>
</section>
</main>
"""
    return (head(site, title=title, description=description, canonical_path="/",
                og_title=f"{site['title']} — {site['tagline']}", og_description=description,
                jsonld_nodes=nodes)
            + body + foot(site))


def build_post(site: dict, post: dict, all_posts: list[dict]) -> str:
    trail = [("Home", "/")]
    if post["category"]:
        trail.append((post["category"], "/category/" + post["category_slug"] + "/"))
    trail.append((post["title"], post["url"]))
    trail_short = [("Home", "/")] + trail[1:]

    hero = ""
    if post["image"]:
        size = image_size(post["image"])
        dims = f' width="{size[0]}" height="{size[1]}"' if size else ""
        caption = (f'<figcaption>{e(post["image_caption"])}</figcaption>' if post["image_caption"] else "")
        hero = (f'<figure class="post-hero"><img src="{e(rel_url(site, post["image"]))}" '
                f'alt="{e(post["image_alt"])}"{dims} fetchpriority="high" decoding="async">{caption}</figure>')

    faq_html = ""
    if post["faq"]:
        items = "".join(
            f'<details{" open" if idx == 0 else ""}><summary><h3>{e(item["question"])}</h3></summary>'
            f'<p>{e(item["answer"])}</p></details>'
            for idx, item in enumerate(post["faq"]))
        faq_html = f"""<section class="faq" id="faq" aria-labelledby="faq-title">
  <h2 id="faq-title">Quick answers</h2>
  {items}
</section>"""

    related = [p for p in all_posts if p["slug"] != post["slug"]]
    related.sort(key=lambda p: (p["category_slug"] != post["category_slug"], p["date"]), reverse=False)
    related_html = ""
    if related:
        related_html = f"""<section class="related" aria-labelledby="related-title">
  <h2 id="related-title">Keep reading</h2>
  <div class="post-grid">{''.join(post_card(site, p) for p in related[:3])}</div>
</section>"""

    meta_line = (f'<span>By <a href="{e(rel_url(site, "/about/"))}">{e(site.get("author", "Rick"))}</a></span>'
                 f'<time datetime="{post["date"].strftime("%Y-%m-%d")}">Published {e(nice_date(post["date"]))}</time>'
                 f'<span>Last checked {e(nice_date(post["updated"]))}</span>'
                 f'<span>{post["read_min"]} min read</span>')

    cat_chip = (f'<a class="chip" href="{e(rel_url(site, "/category/" + post["category_slug"] + "/"))}">{e(post["category"])}</a>'
                if post["category"] else "")
    tags_html = ""
    if post["tags"]:
        tags_html = '<div class="tag-row">' + "".join(f'<span class="tag">#{e(t)}</span>' for t in post["tags"]) + "</div>"

    author_box = f"""<aside class="author-box" aria-label="About the author">
  <div class="author-avatar" aria-hidden="true">R</div>
  <div>
    <p class="author-name">Written by {e(site.get('author', 'Rick'))}</p>
    <p>Rick lives in Seoul and writes Korea Decoded so visitors spend less time decoding paperwork and more time eating. Guides are checked against official sources and dated. <a href="{e(rel_url(site, '/about/'))}">More about how this site works →</a></p>
  </div>
</aside>"""

    nodes = [website_node(site), blogposting_node(site, post),
             breadcrumb_node(site, trail_short), org_node(site), person_node(site)]
    if post["faq"]:
        nodes.append(faq_node(site, post))

    seo_title = (post.get("seo_title") or post["title"]).strip()
    if len(seo_title) + len(site["title"]) + 3 <= 70:
        title_tag = f"{seo_title} | {site['title']}"
    elif len(seo_title) <= 70:
        title_tag = seo_title
    else:
        title_tag = seo_title[:67].rstrip() + "…"
    article_meta = {
        "published": post["date"].isoformat(),
        "modified": post["updated"].isoformat(),
        "section": post["category"],
        "tags": post["tags"],
    }
    body = f"""<main id="main" class="post-main">
  <article class="post">
    <div class="wrap post-wrap">
      {crumbs_html(site, trail)}
      <header class="post-header">
        <div class="post-kicker">{cat_chip}<span class="post-date">{e(nice_date(post['updated']))}</span></div>
        <h1>{e(post['title'])}</h1>
        <p class="post-dek">{e(post['excerpt'])}</p>
        <p class="post-meta">{meta_line}</p>
      </header>
      {hero}
      <div class="post-body">
{post['body']}
      </div>
      {tags_html}
      {faq_html}
      {author_box}
    </div>
  </article>
  <div class="wrap">
    {related_html}
  </div>
</main>
"""
    return (head(site, title=title_tag, description=post["excerpt"], canonical_path=post["url"],
                image=post["image"], page_type="article", og_title=post["title"],
                og_description=post["excerpt"], image_alt=post["image_alt"],
                article=article_meta, jsonld_nodes=nodes)
            + body + foot(site))


def build_category(site: dict, cat: dict, posts: list[dict]) -> str:
    path = "/category/" + cat["slug"] + "/"
    title_tag = f"{cat['name']} guides | {site['title']}"
    trail = [("Home", "/"), (cat["name"], path)]
    cards = "".join(post_card(site, p) for p in posts)
    if posts:
        content = f'<div class="post-grid">{cards}</div>'
    else:
        content = ('<div class="empty-box"><p>No guides here yet. The first one is being checked against official sources — '
                   'in the meantime, start with the <a href="' + e(rel_url(site, "/")) + '">latest guides on the home page</a>.</p></div>')
    nodes = [website_node(site), org_node(site),
             {"@type": "CollectionPage", "@id": f"{site['base_url']}{path}#page",
              "url": f"{site['base_url']}{path}", "name": title_tag,
              "description": cat["description"], "inLanguage": site["lang"],
              "isPartOf": {"@id": f"{site['base_url']}/#website"}},
             breadcrumb_node(site, trail)]
    robots = "index,follow,max-image-preview:large" if posts else "noindex,follow"
    body = f"""<main id="main">
<section class="cat-hero">
  <div class="wrap">
    {crumbs_html(site, trail)}
    <p class="eyebrow">Topic</p>
    <h1>{e(cat['name'])}</h1>
    <p class="cat-lead">{e(cat['description'])}</p>
    <p class="cat-count-line">{len(posts)} guide{'s' if len(posts) != 1 else ''}</p>
  </div>
</section>
<section class="section">
  <div class="wrap">{content}</div>
</section>
</main>
"""
    return (head(site, title=title_tag, description=cat["description"], canonical_path=path,
                robots=robots, jsonld_nodes=nodes) + body + foot(site))


def build_static_page(site: dict, page: dict) -> str:
    path = page["url"]
    trail = [("Home", "/"), (page["title"], path)]
    nodes = [website_node(site), org_node(site),
             {"@type": "WebPage", "@id": f"{site['base_url']}{path}#page",
              "url": f"{site['base_url']}{path}", "name": page["title"],
              "description": page["description"], "inLanguage": site["lang"],
              "isPartOf": {"@id": f"{site['base_url']}/#website"}},
             breadcrumb_node(site, trail)]
    if page["name"] == "about":
        nodes.append(person_node(site))
    eyebrow = f'<p class="eyebrow">{e(page["eyebrow"])}</p>' if page["eyebrow"] else ""
    body = f"""<main id="main">
  <article class="page-main">
    <div class="wrap post-wrap">
      {crumbs_html(site, trail)}
      <header class="post-header">
        {eyebrow}
        <h1>{e(page['heading'])}</h1>
      </header>
      <div class="post-body">
{page['body']}
      </div>
    </div>
  </article>
</main>
"""
    title_tag = f"{page['title']} | {site['title']}"
    if len(title_tag) > 70:
        title_tag = f"{page['title']} | {site['title']}"[:70]
    return (head(site, title=title_tag, description=page["description"], canonical_path=path,
                jsonld_nodes=nodes) + body + foot(site))


def build_404(site: dict) -> str:
    desc = "That page is not here. Head back to the Korea Decoded home page for K-ETA, app setup and tax refund guides."
    body = f"""<main id="main" class="notfound">
  <div class="wrap">
    <p class="eyebrow">404</p>
    <h1>Wrong exit.</h1>
    <p class="hero-lead">Every big Seoul station has a dozen exits, and one of them leads nowhere useful. This is that exit.</p>
    <div class="hero-actions">
      <a class="btn btn-primary" href="{e(rel_url(site, "/"))}">Back to Korea Decoded <span aria-hidden="true">→</span></a>
      <a class="btn btn-ghost" href="{e(rel_url(site, "/category/entry-visa/"))}">Entry &amp; Visa guides</a>
    </div>
  </div>
</main>
"""
    return (head(site, title=f"Page not found | {site['title']}", description=desc,
                canonical_path="/404.html", robots="noindex,follow") + body + foot(site))


# ---------------------------------------------------------------- feeds

def build_sitemap(site: dict, posts: list[dict], cats_with_posts: list[dict]) -> str:
    latest = max((p["updated"] for p in posts), default=datetime.now(KST))
    entries = [("/", latest.strftime("%Y-%m-%d"))]
    for page in ("/about/", "/privacy/", "/contact/"):
        entries.append((page, latest.strftime("%Y-%m-%d")))
    for c in cats_with_posts:
        d = max(p["updated"] for p in posts if p["category_slug"] == c["slug"])
        entries.append((f"/category/{c['slug']}/", d.strftime("%Y-%m-%d")))
    for p in posts:
        entries.append((p["url"], p["updated"].strftime("%Y-%m-%d")))
    lines = ['<?xml version="1.0" encoding="UTF-8"?>',
             '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
    for path, mod in entries:
        lines.append(f"  <url><loc>{e(abs_url(site, path))}</loc><lastmod>{mod}</lastmod></url>")
    lines.append("</urlset>")
    return "\n".join(lines) + "\n"


def build_rss(site: dict, posts: list[dict]) -> str:
    latest = max((p["updated"] for p in posts), default=datetime.now(KST))
    items = []
    for p in posts[:30]:
        link = abs_url(site, p["url"])
        cdata = p["body"].replace("]]>", "]]&gt;")
        items.append(f"""  <item>
    <title>{e(p['title'])}</title>
    <link>{e(link)}</link>
    <guid isPermaLink="true">{e(link)}</guid>
    <pubDate>{rfc822(p['date'])}</pubDate>
    <category>{e(p['category'])}</category>
    <description>{e(p['excerpt'])}</description>
    <content:encoded><![CDATA[{cdata}]]></content:encoded>
  </item>""")
    return f"""<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom" xmlns:content="http://purl.org/rss/1.0/modules/content/">
<channel>
  <title>{e(site['title'])}</title>
  <link>{e(abs_url(site, '/'))}</link>
  <description>{e(site['description'])}</description>
  <language>{e(site['lang'])}</language>
  <atom:link href="{e(abs_url(site, '/rss.xml'))}" rel="self" type="application/rss+xml"/>
  <lastBuildDate>{rfc822(latest)}</lastBuildDate>
{chr(10).join(items)}
</channel>
</rss>
"""


def build_robots(site: dict) -> str:
    return ("User-agent: *\nAllow: /\n\n"
            f"Sitemap: {abs_url(site, '/sitemap.xml')}\n")


# ---------------------------------------------------------------- writer

def write(rel: str, text: str) -> None:
    target = ROOT / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--check", action="store_true", help="validate without writing")
    args = ap.parse_args()

    site = load_site()
    posts = load_posts(site)
    cats = site["categories"]
    cats_with_posts = [c for c in cats if any(p["category_slug"] == c["slug"] for p in posts)]
    pages = {name: load_page(site, name) for name in ("about", "privacy", "contact")}

    outputs: dict[str, str] = {
        "index.html": build_home(site, posts),
        "404.html": build_404(site),
        "sitemap.xml": build_sitemap(site, posts, cats_with_posts),
        "rss.xml": build_rss(site, posts),
        "robots.txt": build_robots(site),
        ".nojekyll": "",
    }
    for name, page in pages.items():
        outputs[f"{name}/index.html"] = build_static_page(site, page)
    for c in cats:
        cat_posts = [p for p in posts if p["category_slug"] == c["slug"]]
        outputs[f"category/{c['slug']}/index.html"] = build_category(site, c, cat_posts)
    for p in posts:
        outputs[f"posts/{p['slug']}/index.html"] = build_post(site, p, posts)

    if args.check:
        print(f"ok: {len(posts)} posts, {len(outputs)} files would be written")
        return

    for name in GENERATED:
        target = ROOT / name
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
    for rel, text in outputs.items():
        write(rel, text)
    print(f"built: {len(posts)} posts -> " + ", ".join(sorted(outputs)))


if __name__ == "__main__":
    main()
