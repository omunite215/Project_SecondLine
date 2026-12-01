#!/usr/bin/env python3
"""Re-runnable URL check for the spec §24 references (SH-13, review #59 item 2).

For each URL in docs/spec/sections/24-*.md (numbered bibliography entries and the industry bullets) it records the
HTTP status, the final URL after redirects and the page <title> (or the PDF /Title, or "pdf" if there is none).
A 200 only shows the URL is live; the title is what ties it to the cited work. Output is JSON, sorted, so a
re-run diffs cleanly. Stdlib only; sends a generic User-Agent and nothing else.

usage: check_sources.py [--out FILE]
"""

from __future__ import annotations

import argparse
import html
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SPEC = next((ROOT / "docs" / "spec" / "sections").glob("24-*.md"))
URL_RE = re.compile(r"https?://[^\s)>\]]+")
ENTRY_RE = re.compile(r"^(?:(\d+)\.\s|-\s)(.*)$")
TITLE_RE = re.compile(rb"<title[^>]*>(.*?)</title>", re.I | re.S)
PDF_TITLE_RE = re.compile(rb"/Title\s*\((.*?)\)", re.S)
UA = "Mozilla/5.0 (compatible; reference-check/1.0)"


def references() -> list[tuple[str, str]]:
    """(label, url): `#N` for numbered entries, `§24-<line>` for the industry bullets."""
    out = []
    for n, line in enumerate(SPEC.read_text(encoding="utf-8").splitlines(), 1):
        m = ENTRY_RE.match(line.strip())
        urls = URL_RE.findall(line)
        if m and urls:
            out.append((f"#{m.group(1)}" if m.group(1) else f"§24-{n}", urls[-1].rstrip(".,;")))
    return out


def check(url: str) -> dict[str, str | int]:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html,application/pdf,*/*"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:  # noqa: S310 (fixed https URLs from the spec)
            body = r.read(2_000_000)
            status, final = r.status, r.geturl()
    except urllib.error.HTTPError as e:
        return {"status": e.code, "final_url": url, "title": ""}
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        return {"status": 0, "final_url": url, "title": f"error: {type(e).__name__}"}
    if body.startswith(b"%PDF"):
        m = PDF_TITLE_RE.search(body)
        title = m.group(1).decode("latin-1") if m else "pdf"
    else:
        m = TITLE_RE.search(body)
        title = html.unescape(m.group(1).decode("utf-8", "replace")) if m else ""
    return {"status": status, "final_url": final, "title": " ".join(title.split())[:160]}


def main(argv: list[str]) -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--out", type=Path)
    a = ap.parse_args(argv)
    rows = [{"ref": label, "url": url, **check(url)} for label, url in references()]
    text = json.dumps(rows, indent=1, ensure_ascii=False) + "\n"
    if a.out:
        a.out.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)
    live = sum(1 for r in rows if r["status"] == 200)
    print(f"check_sources: {len(rows)} URL(s), {live} returned 200", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
