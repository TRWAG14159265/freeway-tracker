#!/usr/bin/env python3
"""Fetch Freeway Bureau ETag.xml metadata (gantry coordinates & interchange names).

Output:
  data/etag_gantries.json
    { "03F0158S": { "lat": ..., "lon": ..., "road": "國道3號", "dir": "S",
                    "start": "...", "end": "...", "label": "..." }, ... }
"""

from __future__ import annotations

import json
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

ETAG_URL = "https://tisvcloud.freeway.gov.tw/history/motc20/ETag.xml"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


def strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def main() -> int:
    req = urllib.request.Request(ETAG_URL, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=30) as resp:
        xml_text = resp.read().decode("utf-8", errors="replace")

    root = ET.fromstring(xml_text)
    gantries: dict[str, dict[str, object]] = {}

    for el in root.iter():
        if strip_ns(el.tag) != "ETag":
            continue
        gid = ""
        lat = None
        lon = None
        road = ""
        direction = ""
        start = ""
        end = ""
        for c in el:
            tag = strip_ns(c.tag)
            txt = (c.text or "").strip()
            if tag == "ETagGantryID":
                gid = txt
            elif tag == "PositionLat":
                try:
                    lat = float(txt)
                except ValueError:
                    pass
            elif tag == "PositionLon":
                try:
                    lon = float(txt)
                except ValueError:
                    pass
            elif tag == "RoadName":
                road = txt
            elif tag == "RoadDirection":
                direction = txt
            elif tag == "RoadSection":
                for sub in c:
                    st = strip_ns(sub.tag)
                    stxt = (sub.text or "").strip()
                    if st == "Start":
                        start = stxt
                    elif st == "End":
                        end = stxt
        if not gid:
            continue
        label = f"{start}→{end}" if (start or end) else gid
        gantries[gid] = {
            "lat": lat,
            "lon": lon,
            "road": road,
            "dir": direction,
            "start": start,
            "end": end,
            "label": label,
        }

    out_path = Path("data/etag_gantries.json")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(gantries, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] Saved {len(gantries)} gantries -> {out_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
