"""Download a recipe page safely and turn it into something Claude can read.

Page content is untrusted. This module only fetches and cleans it; it never
acts on anything the page says.
"""

import ipaddress
import json
import socket
import time
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

import httpx
from bs4 import BeautifulSoup

MAX_BYTES = 3 * 1024 * 1024  # 3 MB of HTML is far more than any recipe page needs
TOTAL_TIMEOUT_S = 10.0
MAX_REDIRECTS = 5
USER_AGENT = "RecipeBookFormatter/0.1"
BLOCKED_HOSTNAMES = {"localhost", "metadata.google.internal", "metadata"}


class FetchError(Exception):
    """A problem worth showing to the user as-is."""


@dataclass
class Page:
    url: str  # where we ended up after redirects
    recipe_json_ld: list[dict]  # schema.org Recipe objects embedded in the page
    text: str  # visible page text


def _check_url(url: str) -> None:
    """Allow only public http(s) URLs. Raises FetchError otherwise."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise FetchError("Only http and https links are allowed.")
    host = parts.hostname
    if not host:
        raise FetchError("That link has no host name.")
    if host.lower() in BLOCKED_HOSTNAMES:
        raise FetchError("That address isn't allowed.")
    try:
        infos = socket.getaddrinfo(host, parts.port or (443 if parts.scheme == "https" else 80))
    except socket.gaierror:
        raise FetchError(f"Couldn't find the site {host}.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        # is_global is False for private, loopback, link-local (incl. the
        # 169.254.169.254 cloud metadata server), and reserved ranges.
        if not ip.is_global:
            raise FetchError("That link points to a private or internal address.")


def _download(url: str) -> tuple[str, str]:
    """Return (final_url, html). Follows redirects by hand so each hop is checked."""
    deadline = time.monotonic() + TOTAL_TIMEOUT_S
    with httpx.Client(
        timeout=TOTAL_TIMEOUT_S,
        follow_redirects=False,
        headers={"User-Agent": USER_AGENT, "Accept": "text/html,application/xhtml+xml"},
    ) as client:
        for _ in range(MAX_REDIRECTS + 1):
            _check_url(url)
            with client.stream("GET", url) as resp:
                if resp.is_redirect:
                    url = urljoin(url, resp.headers["location"])
                    continue
                if resp.status_code != 200:
                    raise FetchError(f"The site answered with error {resp.status_code}.")
                content_type = resp.headers.get("content-type", "")
                if "html" not in content_type:
                    raise FetchError("That link isn't a web page.")
                chunks, size = [], 0
                for chunk in resp.iter_bytes():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise FetchError("That page is too large.")
                    if time.monotonic() > deadline:
                        raise FetchError("That page took too long to load.")
                    chunks.append(chunk)
                encoding = resp.encoding or "utf-8"
                return url, b"".join(chunks).decode(encoding, errors="replace")
    raise FetchError("Too many redirects.")


def _find_recipes(data) -> list[dict]:
    """Walk JSON-LD (which may be a dict, a list, or use @graph) for Recipe objects."""
    found = []
    if isinstance(data, list):
        for item in data:
            found += _find_recipes(item)
    elif isinstance(data, dict):
        types = data.get("@type", [])
        types = types if isinstance(types, list) else [types]
        if "Recipe" in types:
            found.append(data)
        if "@graph" in data:
            found += _find_recipes(data["@graph"])
    return found


def _parse(html: str) -> tuple[list[dict], str]:
    soup = BeautifulSoup(html, "html.parser")
    recipes = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            recipes += _find_recipes(json.loads(tag.string or ""))
        except json.JSONDecodeError:
            pass  # broken JSON-LD is common; the page text still has the recipe
    for tag in soup(["script", "style", "noscript", "svg", "template", "iframe"]):
        tag.decompose()
    lines = (line.strip() for line in soup.get_text("\n").splitlines())
    text = "\n".join(line for line in lines if line)
    return recipes, text


def fetch_page(url: str) -> Page:
    final_url, html = _download(url.strip())
    recipes, text = _parse(html)
    return Page(url=final_url, recipe_json_ld=recipes, text=text)
