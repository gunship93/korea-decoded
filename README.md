# Korea Decoded

No-fluff English guides for K-ETA, local apps, tax refunds, and getting around Seoul like a resident.

- Live site: https://gunship93.github.io/korea-decoded/
- Built with a small standard-library Python generator (`scripts/build.py`) and verified with `scripts/seo-check.py`.
- Hosted on GitHub Pages from the `main` branch root (`/korea-decoded/` project subpath).

## Structure

```
content/
  site.json            # title, tagline, base URL/path, categories
  posts/*.md           # guides: frontmatter + Markdown body, Sources section at the bottom
  faq/<slug>.json      # 3 Q&As per post → rendered FAQ section + FAQPage JSON-LD
  pages/*.md           # about, privacy, contact
assets/
  css/style.css        # editorial theme, light + dark, system fonts only
  images/              # 1600×900 WebP illustrations (≤100KB each) + icons
scripts/
  build.py             # writes index.html, posts/<slug>/, category/<slug>/, pages, sitemap, rss, robots
  seo-check.py         # SEO / link / JSON-LD / image weight / identity-leak checks
```

## Everyday commands

```bash
python3 scripts/build.py        # rebuild the site (add --check to validate without writing)
python3 scripts/seo-check.py    # verify SEO, links, feeds, image sizes
```

## Adding a new daily post

1. Create `content/posts/YYYY-MM-DD-<slug>.md` with frontmatter:

   ```yaml
   ---
   title: "Full H1 headline"
   seo_title: "Short <title> under ~52 chars"
   slug: my-post-slug
   date: 2026-12-24 09:00
   updated: 2026-12-24
   category: Entry & Visa        # one of site.json categories
   tags: tag one, tag two
   excerpt: "1–2 sentence meta description (140–160 chars)."
   image: /assets/images/my-post-hero.webp
   image_alt: "Describe the illustration"
   image_caption: "Optional caption"
   ---
   ```

2. Add 2 text-free 16:9 WebP illustrations to `assets/images/` (1600×900, ≤100 KB each): one hero (`image:`) and at least one inline `![alt](/assets/images/name.webp)`.
3. Add `content/faq/<slug>.json` with three `{"question", "answer"}` items.
4. Link to at least one other post inside the body and end with a `## Official sources` list of real official/verifiable URLs.
5. Run `python3 scripts/build.py && python3 scripts/seo-check.py`, then commit and push to `main`.

## Identity

Author persona is **Rick** only. Do not put the owner's real name, romanized name, or personal email in content, metadata or commits.
