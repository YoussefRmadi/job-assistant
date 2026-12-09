"""Text normalization helpers shared by dedup, matching and classification."""

from __future__ import annotations

import hashlib
import html
import re
import unicodedata
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from bs4 import BeautifulSoup

_WS = re.compile(r"\s+")
# Curly quotes and non-breaking spaces -> ASCII, so regexes like "bachelor'?s" match.
SMART_PUNCTUATION = str.maketrans(
    {"\u2018": "'", "\u2019": "'", "\u201c": '"', "\u201d": '"', "\u00a0": " "}
)
_NON_ALNUM = re.compile(r"[^a-z0-9+#\s]")

_COMPANY_SUFFIXES = re.compile(
    r"\b(incorporated|inc|llc|l\.l\.c|ltd|limited|corp|corporation|co|company|gmbh|plc|pbc)\b\.?",
    re.IGNORECASE,
)

_TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "gclid",
    "fbclid",
    "ref",
    "referrer",
    "source",
    "src",
    "lever-source",
    "lever-origin",
    "trk",
    "trackingid",
}


def normalize_whitespace(text: str) -> str:
    return _WS.sub(" ", text).strip()


def normalize_text(text: str) -> str:
    """Lowercase, strip accents/punctuation and collapse whitespace."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower().replace("&", " and ")
    text = _NON_ALNUM.sub(" ", text)
    return normalize_whitespace(text)


def normalize_company(name: str) -> str:
    return normalize_whitespace(_COMPANY_SUFFIXES.sub(" ", normalize_text(name)))


def normalize_title(title: str) -> str:
    title = re.sub(r"\(.*?\)", " ", title)  # drop "(Remote)", "(m/f/d)" etc.
    return normalize_text(title)


def content_hash(text: str) -> str:
    return hashlib.sha256(normalize_text(text).encode("utf-8")).hexdigest()


def tokens(text: str) -> list[str]:
    return normalize_text(text).split()


def shingles(text: str, size: int = 5) -> set[tuple[str, ...]]:
    words = tokens(text)
    if len(words) < size:
        return {tuple(words)} if words else set()
    return {tuple(words[i : i + size]) for i in range(len(words) - size + 1)}


def jaccard(a: set, b: set) -> float:  # type: ignore[type-arg]
    if not a and not b:
        return 1.0
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def canonicalize_url(url: str) -> str:
    """Canonical form for URL-based dedup: lowercase host, no fragment/tracking params."""
    parts = urlsplit(url.strip())
    scheme = (parts.scheme or "https").lower()
    if scheme == "http":
        scheme = "https"
    host = parts.netloc.lower().removeprefix("www.")
    path = re.sub(r"/+$", "", parts.path) or "/"
    # Lever apply pages are the same posting as the description page.
    if host.endswith("lever.co"):
        path = re.sub(r"/apply$", "", path)
    query = [
        (k, v)
        for k, v in parse_qsl(parts.query, keep_blank_values=False)
        if k.lower() not in _TRACKING_PARAMS
    ]
    query.sort()
    return urlunsplit((scheme, host, path, urlencode(query), ""))


def html_to_text(markup: str) -> str:
    """Convert (possibly HTML-escaped) HTML to readable plain text, keeping line breaks."""
    if "&lt;" in markup and "<" not in markup:
        markup = html.unescape(markup)
    soup = BeautifulSoup(markup, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for block in soup.find_all(["p", "div", "li", "h1", "h2", "h3", "h4", "h5", "h6", "tr"]):
        if block.name == "li":
            block.insert_before("\n- ")
        else:
            block.insert_before("\n")
        block.insert_after("\n")
    text = soup.get_text().translate(SMART_PUNCTUATION)
    lines = [normalize_whitespace(line) for line in text.splitlines()]
    out: list[str] = []
    for line in lines:
        if line == "" and (not out or out[-1] == ""):
            continue
        out.append(line)
    return "\n".join(out).strip()
