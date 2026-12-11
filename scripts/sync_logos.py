#!/usr/bin/env python3
"""Sync NEPSE listed company logos into logos/{SYMBOL}.webp."""

from __future__ import annotations

import io
import json
import re
import time
from pathlib import Path
from urllib.parse import urljoin, urlparse

import requests
from bs4 import BeautifulSoup
from ddgs import DDGS
from PIL import Image, UnidentifiedImageError

ROOT_DIR = Path(__file__).resolve().parent.parent
LOGOS_DIR = ROOT_DIR / "logos"
OVERRIDES_PATH = ROOT_DIR / "overrides.json"

NEPSE_BASE = "https://www.nepalstock.com"
NEPSE_PROVE_URL = f"{NEPSE_BASE}/api/authenticate/prove"
NEPSE_COMPANY_LIST_URL = f"{NEPSE_BASE}/api/nots/company/list"

# Lookup table matching nepalstock.com's Salter JWE junk positions
JUNK_TABLE = [
    5, 8, 4, 7, 9, 4, 6, 9, 5, 5, 6, 5, 3, 5, 4, 4, 9, 6, 6, 8,
    8, 6, 8, 6, 5, 8, 4, 9, 5, 9, 8, 5, 3, 4, 7, 7, 4, 7, 3,
]

GENERIC_EMAIL_DOMAINS = {
    "gmail.com",
    "yahoo.com",
    "hotmail.com",
    "outlook.com",
    "live.com",
    "icloud.com",
    "rediffmail.com",
    "protonmail.com",
    "ntc.net.np",
    "wlink.com.np",
    "subisu.net.np",
    "vianet.com.np",
    "mos.com.np",
    "mail.com.np",
    "enet.com.np",
    "hons.com.np",
    "info.com.np",
}

SEARCH_DOMAIN_BLOCKLIST = {
    "nepalstock.com",
    "merolagani.com",
    "sharesansar.com",
    "nepsealpha.com",
    "sharehubnepal.com",
    "nepalytix.com",
    "chartnepali.com",
    "nagariknews.com",
    "bizshala.com",
    "bizmandu.com",
    "arthasarokar.com",
    "clickmandu.com",
    "nepalkhabar.com",
    "onlinekhabar.com",
    "setopati.com",
    "ratopati.com",
    "ekantipur.com",
    "investing.com",
    "yahoo.com",
    "facebook.com",
    "linkedin.com",
    "instagram.com",
    "youtube.com",
    "wikipedia.org",
    "x.com",
    "twitter.com",
    "hostinger.com",
    "wordpress.org",
    "wordpress.com",
    "blogspot.com",
    "wix.com",
    "umh.com.np",
}

PLACEHOLDER_URL_MARKERS = (
    "w-logo",
    "wordpress",
    "s.w.org",
    "hostinger",
    "cpanel",
    "godaddy",
    "plesk",
    "sedoparking",
    "default-favicon",
    "outlook",
    "/owa/",
)

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json, text/plain, */*",
}


def clean_salter_token(token: str, salt2: int) -> str:
    u = salt2 % 10
    t = (salt2 // 10) % 10
    h = (salt2 // 100) % 10
    v = JUNK_TABLE[u + t + h]
    positions = sorted([v + 22, h + t + v + 32, h + t + v + 60, t + v + 88, h + v + 110])
    parts: list[str] = []
    prev = 0
    for pos in positions:
        parts.append(token[prev:pos])
        prev = pos + 1
    parts.append(token[prev:])
    return "".join(parts)


def fetch_nepse_companies() -> list[dict]:
    session = requests.Session()
    session.headers.update(
        {
            **HEADERS,
            "Referer": f"{NEPSE_BASE}/",
            "Origin": NEPSE_BASE,
        }
    )
    prove_resp = session.get(NEPSE_PROVE_URL, timeout=20)
    prove_resp.raise_for_status()
    prove_data = prove_resp.json()
    token = clean_salter_token(prove_data["accessToken"], int(prove_data["salt2"]))

    comp_resp = session.get(
        NEPSE_COMPANY_LIST_URL,
        headers={"Authorization": f"Salter {token}"},
        timeout=25,
    )
    comp_resp.raise_for_status()
    data = comp_resp.json()
    return data if isinstance(data, list) else []


def load_overrides() -> dict[str, str]:
    if not OVERRIDES_PATH.exists():
        return {}
    try:
        raw = json.loads(OVERRIDES_PATH.read_text(encoding="utf-8"))
        return {str(k).strip().upper(): str(v).strip() for k, v in raw.items() if str(v).strip()}
    except Exception as exc:
        print(f"[warn] failed to read overrides.json: {exc}")
        return {}


def normalize_domain(raw: str) -> str | None:
    val = (raw or "").strip().lower()
    if not val:
        return None
    if "@" in val and "://" not in val:
        val = val.split("@", 1)[1]
    if "://" not in val:
        val = f"https://{val}"
    parsed = urlparse(val)
    host = (parsed.netloc or "").split(":")[0].strip().lower()
    if host.startswith("www."):
        host = host[4:]
    if not host or "." not in host:
        return None
    return host


def is_blocked_domain(domain: str) -> bool:
    return any(domain == b or domain.endswith(f".{b}") for b in SEARCH_DOMAIN_BLOCKLIST)


def resolve_domain(
    symbol: str,
    company_name: str,
    email: str,
    website: str,
    overrides: dict[str, str],
) -> str | None:
    if symbol in overrides:
        return normalize_domain(overrides[symbol])

    if email and "@" in email:
        dom = normalize_domain(email)
        if dom and dom not in GENERIC_EMAIL_DOMAINS and not is_blocked_domain(dom):
            return dom

    if website:
        dom = normalize_domain(website)
        if dom and dom not in GENERIC_EMAIL_DOMAINS and not is_blocked_domain(dom):
            return dom

    if company_name:
        try:
            time.sleep(1.5)
            results = DDGS(timeout=8).text(f'"{company_name}" Nepal', max_results=5)
            for item in results or []:
                href = item.get("href") or item.get("url") or ""
                dom = normalize_domain(href)
                if dom and dom not in GENERIC_EMAIL_DOMAINS and not is_blocked_domain(dom):
                    return dom
        except Exception as exc:
            print(f"  [ddgs] {symbol}: {exc}")

    return None


def is_placeholder_logo(img: Image.Image, url: str) -> bool:
    u = url.lower()
    if any(marker in u for marker in PLACEHOLDER_URL_MARKERS):
        return True
    sample = img.resize((32, 32), Image.Resampling.BILINEAR)
    px = list(sample.getdata())
    # Reject Hostinger purple default parking/favicon tile
    purple = sum(1 for r, g, b, a in px if a > 128 and 60 <= r <= 130 and 20 <= g <= 90 and b >= 180)
    if purple > len(px) * 0.45:
        return True
    # Reject Outlook OWA blue envelope tile (large #0078D4 / #0F6CBD blue block)
    outlook_blue = sum(1 for r, g, b, a in px if a > 128 and r <= 30 and 90 <= g <= 145 and 185 <= b <= 235)
    if outlook_blue > len(px) * 0.30 and sum(1 for r, g, b, a in px if a > 128 and r > 235 and g > 235 and b > 235) > len(px) * 0.25:
        return True
    # Reject near-solid / blank tiles (e.g. empty white or pale-blue favicon squares)
    visible = [(r, g, b) for r, g, b, a in px if a > 32]
    if len(visible) < len(px) * 0.05:
        return True
    r0, g0, b0 = visible[0]
    near_same = sum(1 for r, g, b in visible if abs(r - r0) <= 12 and abs(g - g0) <= 12 and abs(b - b0) <= 12)
    if near_same > len(visible) * 0.94:
        return True
    return False


def download_valid_image(url: str, min_dim: int = 32) -> Image.Image | None:
    if any(marker in url.lower() for marker in PLACEHOLDER_URL_MARKERS):
        return None
    try:
        resp = requests.get(url, headers={"User-Agent": HEADERS["User-Agent"]}, timeout=5)
        if resp.status_code != 200:
            return None
        ctype = (resp.headers.get("Content-Type") or "").lower()
        if "image" not in ctype and "octet-stream" not in ctype:
            return None
        if "svg" in ctype or len(resp.content) < 64:
            return None
        img = Image.open(io.BytesIO(resp.content))
        img.load()
        if img.width < min_dim or img.height < min_dim:
            return None
        rgba = img.convert("RGBA")
        if is_placeholder_logo(rgba, resp.url):
            return None
        return rgba
    except (requests.RequestException, UnidentifiedImageError, OSError):
        return None


def extract_homepage_icon_urls(domain: str) -> list[str]:
    urls: list[str] = []
    for scheme in ("https", "http"):
        base_url = f"{scheme}://{domain}"
        try:
            resp = requests.get(
                base_url,
                headers={"User-Agent": HEADERS["User-Agent"]},
                timeout=5,
            )
            if resp.status_code != 200 or "html" not in (resp.headers.get("Content-Type") or "").lower():
                continue
            soup = BeautifulSoup(resp.text, "html.parser")
            for rel_target in ("apple-touch-icon", "icon"):
                for tag in soup.find_all("link", rel=True):
                    rels = [r.lower() for r in (tag.get("rel") or [])]
                    if any(rel_target in r for r in rels):
                        href = tag.get("href")
                        if href:
                            urls.append(urljoin(resp.url, str(href).strip()))
            og = soup.find("meta", property="og:image")
            if og and og.get("content"):
                urls.append(urljoin(resp.url, str(og["content"]).strip()))
            if urls:
                break
        except requests.RequestException:
            continue
    return list(dict.fromkeys(urls))


def fetch_best_logo(domain: str) -> Image.Image | None:
    google_url = f"https://www.google.com/s2/favicons?domain={domain}&sz=128"
    small_google: Image.Image | None = None

    google_img = download_valid_image(google_url, min_dim=32)
    if google_img is not None:
        if google_img.width >= 64 and google_img.height >= 64:
            return google_img
        small_google = google_img

    for candidate in extract_homepage_icon_urls(domain):
        img = download_valid_image(candidate, min_dim=32)
        if img is not None:
            return img

    return small_google


def save_webp(img: Image.Image, out_path: Path) -> None:
    resized = img.copy()
    resized.thumbnail((64, 64), Image.Resampling.LANCZOS)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    resized.save(out_path, format="WEBP", quality=85, method=6)


def main() -> None:
    LOGOS_DIR.mkdir(parents=True, exist_ok=True)
    overrides = load_overrides()

    companies = fetch_nepse_companies()
    print(f"Fetched {len(companies)} NEPSE companies.")

    synced = 0
    skipped = 0
    failed = 0

    for comp in companies:
        status = str(comp.get("status") or "").strip().upper()
        inst = str(comp.get("instrumentType") or "").strip().lower()
        if status and status != "A":
            continue
        if inst and inst not in ("equity", "mutual fund", ""):
            continue
        raw_symbol = str(comp.get("symbol") or "").strip().upper()
        symbol = re.sub(r"[^A-Z0-9_-]", "", raw_symbol)
        if not symbol:
            continue

        out_path = LOGOS_DIR / f"{symbol}.webp"
        if out_path.exists():
            skipped += 1
            continue

        company_name = str(comp.get("companyName") or comp.get("securityName") or "").strip()
        email = str(comp.get("companyEmail") or comp.get("email") or "").strip()
        website = str(comp.get("website") or "").strip()

        try:
            domain = resolve_domain(symbol, company_name, email, website, overrides)
            if not domain:
                print(f"[fail] {symbol}: no domain found")
                failed += 1
                continue

            logo = fetch_best_logo(domain)
            if logo is None:
                print(f"[fail] {symbol} ({domain}): no valid logo >= 32x32")
                failed += 1
                continue

            save_webp(logo, out_path)
            print(f"[ok]   {symbol} <- {domain} ({logo.width}x{logo.height})")
            synced += 1
        except Exception as exc:
            print(f"[err]  {symbol}: {exc}")
            failed += 1

    print(f"\nSummary: synced={synced}, skipped={skipped}, failed={failed}")


if __name__ == "__main__":
    main()
