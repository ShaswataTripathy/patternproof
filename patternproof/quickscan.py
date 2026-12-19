"""Quick scan of public pages.

Crawling rules: public pages only, low rate, honour robots.txt, identify our crawler.
No account creation, no orders, no bypassing bot protection. Each URL is loaded twice, some seconds apart, in fresh sessions.
"""

from __future__ import annotations

import hashlib
import re
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlparse
from urllib.robotparser import RobotFileParser

from .capture import USER_AGENT, Journey

ROBOTS_AGENT = "PatternProofBot"


def robots_allows(url: str, timeout: float = 10.0) -> tuple[bool, str]:
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        return False, "not a full http(s) address"
    robots_url = f"{u.scheme}://{u.netloc}/robots.txt"
    rp = RobotFileParser()
    try:
        req = urllib.request.Request(robots_url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            rp.parse(r.read().decode("utf-8", errors="replace").splitlines())
    except urllib.error.HTTPError as e:
        if e.code in (401, 403):
            return False, f"robots.txt returned {e.code}; treating the site as off limits"
        if e.code >= 500:
            return False, f"robots.txt returned {e.code}; try again later"
        return True, f"no robots.txt ({e.code})"
    except Exception as e:  # network problems: do not crawl what we could not check
        return False, f"could not read robots.txt: {e}"
    ok = rp.can_fetch(ROBOTS_AGENT, url)
    return ok, "allowed by robots.txt" if ok else "disallowed by robots.txt"


def journeys_for(urls: list[str]) -> tuple[list[Journey], list[str]]:
    journeys, skipped = [], []
    for url in dict.fromkeys(urls):
        ok, why = robots_allows(url)
        if not ok:
            skipped.append(f"{url}: {why}")
            continue
        name = re.sub(r"[^a-z0-9]+", "-", (urlparse(url).netloc + urlparse(url).path).lower()).strip("-")[:60]
        name += "-" + hashlib.sha256(url.encode()).hexdigest()[:6]  # similar addresses must not share a folder
        journeys.append(Journey(name=name, site=url, sessions=2, description=f"Quick scan of a public page ({why})",
                                steps=[{"action": "goto", "url": url, "label": "Public page"}]))
    return journeys, skipped
