#!/usr/bin/env python3
"""Check the built Korea Decoded static site the way a search engine sees it.

Usage: python3 scripts/seo-check.py
Exit code 0 = all checks passed, 1 = problems found.
"""

from __future__ import annotations

import html as html_un
import json
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SITE = json.loads((ROOT / "content/site.json").read_text(encoding="utf-8"))
BASE_URL = SITE["base_url"].rstrip("/")
BASE_PATH = "/" + SITE["base_path"].strip("/")

PAGES = sorted(
    p for p in ROOT.rglob("*.html")
    if ".git" not in p.parts and p.name != "404.html"
) + [ROOT / "404.html"]

problems: list[str] = []
notes: list[str] = []
titles: dict[str, str] = {}
descriptions: dict[str, str] = {}


def attr(html: str, pattern: str) -> list[str]:
    return re.findall(pattern, html, flags=re.I | re.S)


def check(path: Path) -> None:
    rel = str(path.relative_to(ROOT))
    html = path.read_text(encoding="utf-8")
    is_404 = path.name == "404.html"

    def need(cond: bool, msg: str) -> None:
        if not cond:
            problems.append(f"{rel}: {msg}")

    need(bool(attr(html, r'<html[^>]+lang="en"')), "html lang=en missing")
    need(bool(attr(html, r'<meta name="viewport"')), "viewport missing")

    title = [html_un.unescape(t) for t in attr(html, r"<title>(.*?)</title>")]
    need(len(title) == 1 and 0 < len(title[0]) <= 70, f"title length/count problem: {title}")
    if title:
        if title[0] in titles and not is_404:
            problems.append(f"{rel}: duplicate title with {titles[title[0]]}")
        titles.setdefault(title[0], rel)

    desc = [html_un.unescape(t) for t in attr(html, r'<meta name="description" content="(.*?)"')]
    need(len(desc) == 1, "description missing/duplicated")
    if desc and not is_404:
        need(20 <= len(desc[0]) <= 300, f"description length {len(desc[0])}")
        if desc[0] in descriptions:
            problems.append(f"{rel}: duplicate description with {descriptions[desc[0]]}")
        descriptions.setdefault(desc[0], rel)

    canon = attr(html, r'<link rel="canonical" href="(.*?)"')
    need(len(canon) == 1, "canonical missing/duplicated")
    if canon and not is_404:
        need(canon[0].startswith(BASE_URL + "/"), f"canonical outside {BASE_URL}/: {canon[0]}")
    need(len(attr(html, r"<h1[ >]")) == 1, f"h1 count = {len(attr(html, r'<h1[ >]'))}")

    for prop in ("og:type", "og:title", "og:description", "og:url", "og:image",
                 "og:site_name", "og:locale", "og:image:alt"):
        need(bool(attr(html, rf'property="{prop}" content="[^"]+"')), f"{prop} missing")
    for name in ("twitter:card", "twitter:title", "twitter:image", "twitter:description"):
        need(bool(attr(html, rf'name="{name}" content="[^"]+"')), f"{name} missing")
    if canon and not is_404:
        og_url = attr(html, r'<meta property="og:url" content="(.*?)"')
        need(og_url == canon, "og:url != canonical")
    for image in attr(html, r'<meta property="og:image" content="(.*?)"'):
        need(image.startswith(BASE_URL + "/"), f"og:image outside {BASE_URL}/: {image}")

    robots = attr(html, r'<meta name="robots" content="(.*?)"')
    if is_404:
        need(bool(robots) and "noindex" in robots[0], "404 lacks noindex")
    elif 'class="empty-box"' in html:
        need(bool(robots) and "noindex" in robots[0], "empty category page should be noindex")
    else:
        need(bool(robots) and robots[0].startswith("index"), "robots does not allow indexing")

    # Internal links and assets must include the /korea-decoded/ subpath and exist.
    for m in re.finditer(r'\b(href|src)="([^"]+)"', html):
        url = m.group(2)
        if url.startswith("#") or url.startswith("mailto:") or url.startswith("http://") or url.startswith("https://") or url.startswith("data:"):
            continue
        need(url.startswith(BASE_PATH + "/") or url == BASE_PATH or url == BASE_PATH + "/",
             f"root-relative URL missing {BASE_PATH}: {url}")
        if url.startswith(BASE_PATH):
            target = url[len(BASE_PATH):].split("#")[0].split("?")[0].lstrip("/")
            if target == "":
                ok = (ROOT / "index.html").exists()
            else:
                ok = (ROOT / target).exists() or (ROOT / target / "index.html").exists()
            need(ok, f"broken internal link: {url}")

    for img in attr(html, r"<img\b[^>]*>"):
        need("alt=" in img, f"img without alt: {img[:70]}")
        need('width=' in img and 'height=' in img, f"img without width/height (CLS): {img[:80]}")

    # Inline HTML that leaked into text as escaped tags.
    for bad in ("&lt;a href", "&lt;a ", "&lt;/a&gt;", "&lt;strong&gt;", "&lt;em&gt;", "&amp;amp;"):
        need(bad not in html, f"escaped HTML rendered as text: {bad}")

    blocks = attr(html, r'<script type="application/ld\+json">(.*?)</script>')
    if is_404:
        return
    need(bool(blocks), "JSON-LD missing")
    for block in blocks:
        try:
            data = json.loads(block.replace("<\\/", "</"))
        except json.JSONDecodeError as exc:
            problems.append(f"{rel}: JSON-LD parse failed ({exc})")
            continue
        nodes = data.get("@graph", [data]) if isinstance(data, dict) else data
        types = {n.get("@type") for n in nodes if isinstance(n, dict)}
        need("WebSite" in types, "JSON-LD WebSite missing")
        if rel.startswith("posts/"):
            need("BlogPosting" in types, "JSON-LD BlogPosting missing")
            need("FAQPage" in types, "JSON-LD FAQPage missing")
            need("BreadcrumbList" in types, "JSON-LD BreadcrumbList missing")
            for node in nodes:
                if node.get("@type") == "BlogPosting":
                    need(bool(node.get("datePublished")), "datePublished missing")
                    need(bool(node.get("author")), "author missing")
                    need(bool(node.get("publisher")), "publisher missing")
                    need(bool(node.get("image")), "BlogPosting image missing")
            faq_nodes = [n for n in nodes if n.get("@type") == "FAQPage"]
            if faq_nodes:
                need(len(faq_nodes[0].get("mainEntity", [])) == 3, "FAQPage should have 3 questions")
            pics = len(attr(html, r'<img\b[^>]*src="' + re.escape(BASE_PATH) + r'/assets/images/'))
            need(pics >= 2, f"only {pics} images on post — hero + at least one inline expected")
            body = re.search(r'<div class="post-body">(.*?)</div>\s*(?:<div class="tag-row"|<section class="faq")', html, re.S)
            if body:
                body_html = body.group(1)
                for heading in ('Official sources', 'Sources'):
                    body_html = re.split(r'<h2[^>]*>' + heading + r'</h2>', body_html)[0]
                text = html_un.unescape(re.sub(r"<[^>]+>", " ", body_html))
                words = len(re.findall(r"\b[\w'’–-]+\b", text))
                need(1100 <= words <= 1750, f"post body has {words} words (target ~1200-1600)")
                notes.append(f"{rel}: ~{words} words")
                internal = re.findall(r'href="' + re.escape(BASE_PATH) + r'/posts/([^/"]+)/"', body.group(1))
                need(bool(internal), "no internal link to another post in the body")


for page in PAGES:
    if page.exists():
        check(page)

# Images
for img in sorted((ROOT / "assets/images").glob("*")):
    if img.suffix.lower() == ".webp":
        kb = img.stat().st_size / 1024
        if kb > 100:
            problems.append(f"assets/images/{img.name}: {kb:.1f}KB — over 100KB")
        else:
            notes.append(f"image {img.name}: {kb:.1f}KB")
        try:
            from PIL import Image
            with Image.open(img) as im:
                if img.name != "og-default.webp":
                    if im.size != (1600, 900):
                        problems.append(f"{img.name}: size {im.size} (expected 1600x900)")
        except ImportError:
            pass

# sitemap
sm = ROOT / "sitemap.xml"
try:
    tree = ET.parse(sm)
    ns = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9"}
    urls = tree.getroot().findall("s:url", ns)
    if not urls:
        problems.append("sitemap.xml: no <url> entries")
    locs = set()
    for url in urls:
        loc = url.find("s:loc", ns)
        if loc is None or not (loc.text or "").startswith(BASE_URL + "/"):
            problems.append(f"sitemap.xml: bad or missing loc {loc.text if loc is not None else None}")
        else:
            locs.add(loc.text)
        if url.find("s:lastmod", ns) is None:
            problems.append("sitemap.xml: entry without lastmod")
    posts = sorted((ROOT / "posts").glob("*/index.html"))
    for p in posts:
        slug = p.parent.name
        if f"{BASE_URL}/posts/{slug}/" not in locs:
            problems.append(f"sitemap.xml: missing post {slug}")
    for must in (f"{BASE_URL}/", f"{BASE_URL}/about/", f"{BASE_URL}/privacy/", f"{BASE_URL}/contact/"):
        if must not in locs:
            problems.append(f"sitemap.xml: missing {must}")
except Exception as exc:  # noqa: BLE001
    problems.append(f"sitemap.xml parse failed: {exc}")

# RSS
try:
    ET.parse(ROOT / "rss.xml")
except Exception as exc:  # noqa: BLE001
    problems.append(f"rss.xml parse failed: {exc}")
else:
    rss_text = (ROOT / "rss.xml").read_text(encoding="utf-8")
    if "<content:encoded>" not in rss_text:
        problems.append("rss.xml: no content:encoded")
    if rss_text.count("<item>") != len(list((ROOT / "posts").glob("*/index.html"))):
        problems.append("rss.xml: item count does not match post count")
    if f"{BASE_URL}/rss.xml" not in rss_text:
        problems.append("rss.xml: self link missing base path")

# robots
robots_path = ROOT / "robots.txt"
if robots_path.exists():
    robots_txt = robots_path.read_text(encoding="utf-8")
    if f"Sitemap: {BASE_URL}/sitemap.xml" not in robots_txt:
        problems.append("robots.txt: Sitemap line missing base path")
else:
    problems.append("robots.txt missing")

# Identity leak check (persona is Rick only)
for path in list(PAGES) + [ROOT / "rss.xml", ROOT / "sitemap.xml", ROOT / "content/site.json", robots_path]:
    if not path.exists():
        continue
    text = path.read_text(encoding="utf-8")
    for bad in ("건섭", "이건섭", "Geonseob", "geonseob", "gunship93@gmail.com", "gunship0903"):
        if bad in text:
            problems.append(f"{path.relative_to(ROOT)}: forbidden identity string '{bad}'")

# Repo hygiene: no Korean real-name or personal email in source content either.
for path in (ROOT / "content").rglob("*"):
    if path.is_file():
        text = path.read_text(encoding="utf-8")
        for bad in ("건섭", "이건섭", "Geonseob", "gunship93@gmail.com", "gunship0903"):
            if bad in text:
                problems.append(f"{path.relative_to(ROOT)}: forbidden identity string '{bad}'")

if problems:
    print(f"problems: {len(problems)}")
    for msg in problems:
        print(" -", msg)
    sys.exit(1)

print(f"PASS: {len(PAGES)} HTML pages, sitemap.xml / rss.xml / robots.txt OK")
for note in notes:
    print(" ·", note)
