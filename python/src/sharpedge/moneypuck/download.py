"""Conditional, cached downloads. A file is only re-fetched when the server says it changed."""
from __future__ import annotations

import hashlib
import zipfile
from dataclasses import dataclass
from pathlib import Path

import requests

# Generic client name; no personal details are ever sent to the data provider.
USER_AGENT = "sharpedge-research/0.1 (non-commercial modelling study)"


@dataclass
class Fetched:
    path: Path          # local CSV path (unzipped if the source was a zip)
    changed: bool       # False when the server reported 304 Not Modified
    last_modified: str | None
    etag: str | None
    bytes: int


def cache_path(cache_dir: Path, url: str) -> Path:
    return cache_dir / (hashlib.sha1(url.encode()).hexdigest()[:12] + "_" + url.rsplit("/", 1)[-1])


def fetch(url: str, cache_dir: Path, last_modified: str | None = None, etag: str | None = None,
          force: bool = False, session: requests.Session | None = None) -> Fetched:
    """Download `url` into cache_dir. Sends If-Modified-Since / If-None-Match from the previous load."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    raw = cache_path(cache_dir, url)
    headers = {"User-Agent": USER_AGENT}
    if not force and raw.exists():
        if last_modified:
            headers["If-Modified-Since"] = last_modified
        if etag:
            headers["If-None-Match"] = etag

    s = session or requests
    with s.get(url, headers=headers, stream=True, timeout=120) as r:
        if r.status_code == 304:
            return Fetched(_csv_for(raw), False, last_modified, etag, raw.stat().st_size)
        r.raise_for_status()
        tmp = raw.with_suffix(raw.suffix + ".part")
        with open(tmp, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
        tmp.replace(raw)
        return Fetched(_csv_for(raw), True, r.headers.get("Last-Modified"), r.headers.get("ETag"), raw.stat().st_size)


def _csv_for(raw: Path) -> Path:
    """Return a CSV path for a cached download, unzipping once if it is a zip."""
    if raw.suffix != ".zip":
        return raw
    out_dir = raw.with_suffix(".d")
    marker = out_dir / ".extracted"
    if not marker.exists() or marker.stat().st_mtime < raw.stat().st_mtime:
        out_dir.mkdir(exist_ok=True)
        with zipfile.ZipFile(raw) as z:
            names = [n for n in z.namelist() if n.lower().endswith(".csv")]
            if len(names) != 1:
                raise ValueError(f"expected one CSV in {raw.name}, found {names}")
            z.extract(names[0], out_dir)
        marker.write_text(names[0])
    return out_dir / marker.read_text()
