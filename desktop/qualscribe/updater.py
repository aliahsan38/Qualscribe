"""Check GitHub Releases for a newer version."""

import re

import requests

from . import UPDATE_REPO, __version__


def _ver(s):
    return tuple(int(x) for x in re.findall(r"\d+", s)[:3])


def check_for_update(timeout=6):
    """Return (latest_version, release_page_url) if newer than this app, else None."""
    if "your-github-username" in UPDATE_REPO:
        return None
    try:
        r = requests.get(f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest", timeout=timeout,
                         headers={"Accept": "application/vnd.github+json"})
        if not r.ok:
            return None
        data = r.json()
        tag = data.get("tag_name", "")
        if tag and _ver(tag) > _ver(__version__):
            return tag.lstrip("v"), data.get("html_url") or f"https://github.com/{UPDATE_REPO}/releases/latest"
    except (requests.exceptions.RequestException, ValueError):
        pass
    return None
