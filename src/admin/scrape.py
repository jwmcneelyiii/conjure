import httpx
import anthropic
import os
import re
import json
import base64
import logging
from collections import Counter
from bs4 import BeautifulSoup
from urllib.parse import urljoin, urlparse
from src.db import get_conjure_pool

log = logging.getLogger(__name__)

_claude = anthropic.AsyncAnthropicBedrock(
    aws_region="us-west-2",
    aws_profile=os.getenv("AWS_PROFILE") or None,
)

DEFAULT_MODEL = "us.anthropic.claude-sonnet-4-6"

async def _get_ai_model():
    pool = await get_conjure_pool()
    val = await pool.fetchval("SELECT value FROM settings WHERE key = 'ai_model'")
    return val or DEFAULT_MODEL


MAX_IMAGE_BYTES = 500_000  # 500 KB, same cap as manual upload

_IMAGE_CONTENT_TYPES = {
    "image/png", "image/jpeg", "image/gif", "image/webp", "image/x-icon",
    "image/vnd.microsoft.icon", "image/svg+xml", "image/avif", "image/bmp",
}
# Content types that are really images served with the wrong MIME
_SVG_ALIASES = {"text/xml", "application/xml", "text/html", "text/plain", "application/octet-stream"}
_EXT_TO_MIME = {
    ".svg": "image/svg+xml", ".png": "image/png", ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg", ".gif": "image/gif", ".webp": "image/webp",
    ".ico": "image/x-icon", ".avif": "image/avif", ".bmp": "image/bmp",
}

async def _download_as_data_url(image_url: str, client: httpx.AsyncClient) -> str | None:
    """Fetch an image URL and return it as a base64 data URL, or None on failure."""
    try:
        resp = await client.get(image_url)
        resp.raise_for_status()
        body = resp.content
        if len(body) > MAX_IMAGE_BYTES:
            log.debug("Image too large (%d bytes): %s", len(body), image_url)
            return None

        content_type = resp.headers.get("content-type", "").split(";")[0].strip().lower()

        # If the server says it's an image, trust it
        if content_type in _IMAGE_CONTENT_TYPES:
            mime = content_type
        else:
            # Guess from URL extension (strips query string first)
            from urllib.parse import urlparse
            path = urlparse(image_url).path.lower()
            ext = os.path.splitext(path)[1]
            mime = _EXT_TO_MIME.get(ext)
            if not mime:
                # SVG often served as text/xml or text/html — sniff the body
                if content_type in _SVG_ALIASES and body.lstrip()[:5] in (b"<?xml", b"<svg ", b"<svg\n"):
                    mime = "image/svg+xml"
                else:
                    log.debug("Unrecognized content-type %r for %s", content_type, image_url)
                    return None

        b64 = base64.b64encode(body).decode()
        return f"data:{mime};base64,{b64}"
    except Exception as e:
        log.debug("Failed to download image %s: %s", image_url, e)
        return None


_HEX_COLOR_RE = re.compile(r"#(?:[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")
_CSS_RULE_RE = re.compile(r"([^{}@][^{}]*)\{([^{}]*)\}")
_BRAND_SELECTOR_RE = re.compile(
    r"(?:^|[\s,>])(?:body|html|h[1-6]|a|button|input|select|textarea|"
    r"\.btn[\w-]*|\.button[\w-]*|"
    r"\.(?:primary|secondary|brand|accent|cta|nav|navbar|menu|header|hero|footer|logo|theme)[\w-]*|"
    r"#(?:primary|secondary|brand|accent|cta|nav|navbar|menu|header|hero|footer|logo|theme)[\w-]*)",
    re.IGNORECASE,
)


def _normalize_hex(h: str) -> str:
    h = h.lower().lstrip("#")
    if len(h) == 3:
        h = "".join(c + c for c in h)
    return "#" + h


def _is_chromatic_hex(hex6: str) -> bool:
    """True if the color is not pure grayscale (has visible chroma)."""
    r = int(hex6[1:3], 16)
    g = int(hex6[3:5], 16)
    b = int(hex6[5:7], 16)
    return max(r, g, b) - min(r, g, b) > 20


def _extract_brand_css_signal(css: str, max_chars: int = 6000) -> str:
    """Distill a large CSS blob down to declarations that actually influence brand:
    :root/html custom-property blocks, plus rules whose selectors look brand-relevant
    (body, headings, buttons, .nav, .primary, .header, etc) and whose bodies contain
    color or font-family. This survives 200KB minified theme files where the brand
    declarations are far past any simple char-window truncation."""
    if not css:
        return ""

    # Split the budget: ~40% for :root variable blocks, ~60% for selector rules,
    # so a giant WP preset palette can't crowd out the rules that show usage context.
    root_budget = max_chars * 4 // 10
    rule_budget = max_chars - root_budget

    root_parts: list[str] = []
    root_used = 0
    for m in re.finditer(r"(:root|html)\s*\{([^{}]+)\}", css, flags=re.IGNORECASE):
        decls = []
        for decl in m.group(2).split(";"):
            d = decl.strip()
            if not d:
                continue
            if "--" in d or _HEX_COLOR_RE.search(d) or "rgb" in d.lower() or "hsl" in d.lower():
                decls.append(d)
        if decls:
            chunk = f"{m.group(1)} {{ {'; '.join(decls)}; }}"
            root_parts.append(chunk)
            root_used += len(chunk)
            if root_used > root_budget:
                break

    rule_parts: list[str] = []
    rule_used = 0
    for sel, body in _CSS_RULE_RE.findall(css):
        sel_s = sel.strip()
        if not sel_s or sel_s in (":root", "html"):
            continue
        if not _BRAND_SELECTOR_RE.search(sel_s):
            continue
        body_s = body.strip()
        if not (_HEX_COLOR_RE.search(body_s) or "rgb" in body_s.lower()
                or "font-family" in body_s.lower() or "background" in body_s.lower()):
            continue
        chunk = f"{sel_s[:200]} {{ {body_s[:400]} }}"
        rule_parts.append(chunk)
        rule_used += len(chunk)
        if rule_used > rule_budget:
            break

    return ("\n".join(root_parts + rule_parts))[:max_chars]


def _top_brand_hex_colors(css: str, n: int = 10) -> list[str]:
    """Return the N most frequent non-grayscale hex colors in the CSS. The most
    common chromatic color in a theme file is almost always the brand color."""
    if not css:
        return []
    counts: Counter[str] = Counter()
    for m in _HEX_COLOR_RE.finditer(css):
        counts[_normalize_hex(m.group(0))] += 1
    return [c for c, _ in counts.most_common() if _is_chromatic_hex(c)][:n]


async def scrape_branding(url: str, *, pool=None, user_id: str | None = None) -> dict:
    """Fetch a URL, extract HTML + key CSS, and ask Claude to identify branding elements.

    If `pool` and `user_id` are provided, the Anthropic call's token usage is
    recorded against the caller for plan-cap accounting.
    """

    headers = {"User-Agent": "Mozilla/5.0 (compatible; ConjureBrandScraper/1.0)"}

    async with httpx.AsyncClient(follow_redirects=True, timeout=15) as client:
        resp = await client.get(url, headers=headers)
        resp.raise_for_status()
        html = resp.text

    soup = BeautifulSoup(html, "html.parser")

    # Extract favicon URLs
    favicons = []
    for link in soup.find_all("link", rel=lambda r: r and any(x in (r if isinstance(r, list) else [r]) for x in ["icon", "shortcut icon", "apple-touch-icon", "mask-icon"])):
        href = link.get("href")
        if href:
            favicons.append(urljoin(url, href))
    # Universal fallback: every site has /favicon.ico whether or not it's declared
    parsed = urlparse(url)
    if parsed.scheme and parsed.netloc:
        favicons.append(f"{parsed.scheme}://{parsed.netloc}/favicon.ico")
    # Dedupe while preserving order
    _seen: set[str] = set()
    favicons = [f for f in favicons if not (f in _seen or _seen.add(f))]

    # Extract candidate logo URLs from the HTML (og:image, img tags with logo-ish attributes)
    logo_candidates = []
    og_img = soup.find("meta", attrs={"property": "og:image"})
    if og_img and og_img.get("content"):
        logo_candidates.append(urljoin(url, og_img["content"]))
    for img in soup.find_all("img", src=True):
        src = img.get("src", "")
        alt = (img.get("alt") or "").lower()
        cls = " ".join(img.get("class") or []).lower()
        img_id = (img.get("id") or "").lower()
        if any(k in s for k in ("logo",) for s in (src.lower(), alt, cls, img_id)):
            logo_candidates.append(urljoin(url, src))

    # Extract theme-color meta
    theme_color = None
    meta_tc = soup.find("meta", attrs={"name": "theme-color"})
    if meta_tc:
        theme_color = meta_tc.get("content")

    # Extract Google Fonts links
    google_fonts = []
    for link in soup.find_all("link", href=True):
        if "fonts.googleapis.com" in link["href"]:
            google_fonts.append(link["href"])

    # Collect all inline <style> content (no truncation yet — we'll distill below)
    all_inline_css = ""
    for style in soup.find_all("style"):
        all_inline_css += (style.string or "") + "\n"

    # Fetch up to 8 linked stylesheets — fewer than 8 was missing the theme CSS on
    # WordPress sites whose first stylesheets are plugin/utility bundles.
    css_links = [urljoin(url, l["href"]) for l in soup.find_all("link", rel="stylesheet", href=True)]
    linked_parts: list[str] = []
    async with httpx.AsyncClient(follow_redirects=True, timeout=10) as client:
        for css_url in css_links[:8]:
            if "fonts.googleapis.com" in css_url:
                continue
            try:
                css_resp = await client.get(css_url, headers=headers)
                linked_parts.append(css_resp.text)
            except Exception:
                pass
    all_linked_css = "\n/* --- */\n".join(linked_parts)

    # Distill brand signal: :root variable blocks + rules with brand-relevant selectors
    combined_css = all_inline_css + "\n" + all_linked_css
    brand_css_signal = _extract_brand_css_signal(combined_css, max_chars=6000)
    top_hex_colors = _top_brand_hex_colors(combined_css, n=10)

    # Raw slices for the prompt (kept small; the signal block above is the heavy lifter)
    inline_css = all_inline_css[:4000]
    linked_css = all_linked_css[:4000]

    # Extract <head> and first portion of <body> for logo/structure clues
    head_html = str(soup.head)[:4000] if soup.head else ""
    body_start = ""
    if soup.body:
        # Get header/nav area — first 3000 chars of body
        body_start = str(soup.body)[:3000]

    # Build prompt for Claude
    prompt = f"""Analyze this website and extract its branding/design system. Return ONLY a JSON object.

URL: {url}

<head_html>
{head_html}
</head_html>

<body_start>
{body_start}
</body_start>

<brand_css_signal>
{brand_css_signal}
</brand_css_signal>

<top_chromatic_hex_colors note="Most frequent non-grayscale colors across all inline + linked CSS. The brand primary is almost always in this list.">
{json.dumps(top_hex_colors)}
</top_chromatic_hex_colors>

<inline_css>
{inline_css}
</inline_css>

<linked_css>
{linked_css}
</linked_css>

<meta_info>
Theme color: {theme_color or 'not found'}
Favicons: {json.dumps(favicons[:5])}
Google Fonts: {json.dumps(google_fonts[:3])}
</meta_info>

Extract the following and return as a JSON object. Use hex color codes. If you can't determine a value, use null.

{{
  "app_name": "the brand/company name shown on the site",
  "color_primary": "primary brand color (buttons, links, CTAs)",
  "color_secondary": "secondary accent color",
  "color_background": "main page background color",
  "color_surface": "card/panel/section background color",
  "color_text": "primary text color",
  "color_text_secondary": "muted/secondary text color",
  "font_heading": "heading font family name (just the name, e.g. 'Inter' not 'Inter, sans-serif')",
  "font_body": "body font family name",
  "logo_url": "URL of the main logo image (absolute URL)",
  "icon_url": "URL of the favicon or touch icon (absolute URL, prefer largest available)",
  "border_radius": "one of: sharp, medium, rounded, pill — based on the site's button/card style"
}}

Return ONLY the JSON object, no markdown, no explanation."""

    ai_model = await _get_ai_model()
    if pool is not None and user_id is not None:
        from src import token_usage as _tu
        await _tu.check_caps(pool, user_id)
    response = await _claude.messages.create(
        model=ai_model,
        max_tokens=1000,
        messages=[{"role": "user", "content": prompt}],
    )
    if pool is not None and user_id is not None:
        try:
            from src import token_usage as _tu
            await _tu.record(pool, user_id, ai_model, response.usage)
        except Exception as _e:
            print(f"[token_usage] scrape record failed: {_e}")

    # Parse Claude's response
    text = response.content[0].text.strip()
    # Handle potential markdown wrapping
    if text.startswith("```"):
        text = text.split("\n", 1)[1].rsplit("```", 1)[0].strip()

    result = json.loads(text)

    # Download logo and favicon images, convert to self-contained data URLs
    # Build fallback candidate lists for when Claude hallucinates a URL
    fallbacks = {
        "logo_url": logo_candidates,
        "icon_url": favicons,
    }
    async with httpx.AsyncClient(follow_redirects=True, timeout=15, headers=headers) as client:
        for field in ("logo_url", "icon_url"):
            raw_url = result.get(field)

            data_url = None
            # Try the AI-picked URL first
            if raw_url and not raw_url.startswith("data:"):
                data_url = await _download_as_data_url(raw_url, client)

            # If that failed, try fallback candidates scraped from the HTML
            if not data_url:
                for candidate in fallbacks.get(field, []):
                    if candidate == raw_url:
                        continue  # already tried
                    data_url = await _download_as_data_url(candidate, client)
                    if data_url:
                        break

            result[field] = data_url

    return result
