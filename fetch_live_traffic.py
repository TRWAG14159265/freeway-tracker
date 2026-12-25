#!/usr/bin/env python3
"""Fetch Freeway Bureau real-time LiveTraffic.xml for Northern Taiwan (free, Taiwan IP).

Standard library only — no third-party packages required.
Output:
  data/live/YYYY/MM/YYYY-MM-DD.csv  (UTF-8 with BOM, deduplicated by timestamp)
"""

from __future__ import annotations

import argparse
import csv
import json
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from pathlib import Path

TAIPEI_TZ = timezone(timedelta(hours=8), name="Asia/Taipei")
SECTION_URL = "https://tisvcloud.freeway.gov.tw/history/motc20/Section.xml"
LIVE_URL = "https://tisvcloud.freeway.gov.tw/history/motc20/LiveTraffic.xml"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

TARGET_ROADS = [
    "國道1號", "國道1號汐五高架", "國道1號五楊高架",
    "國道2號", "國道3號", "國道3甲", "國道5號",
]
NORTH_KEYWORDS = [
    "基隆", "八堵", "大華", "瑪東", "基金", "暖暖", "七堵", "五堵",
    "汐止", "東湖", "內湖", "圓山", "台北", "三重", "五股", "泰山", "林口", "堤頂", "環北", "下塔悠",
    "南港", "木柵", "深坑", "石碇", "坪林", "新店", "安坑", "中和", "土城", "樹林", "三鶯", "鶯歌", "萬芳", "辛亥",
    "頭城", "宜蘭", "羅東", "蘇澳", "雪山", "礁溪",
    "龜山", "桃園", "南崁", "機場", "大園", "中壢", "內壢", "平鎮", "幼獅", "楊梅", "校前", "大溪", "龍潭", "高原", "八德", "大湳", "青埔", "蘆竹",
    "湖口", "竹北", "新竹", "科學園區", "寶山", "關西", "竹林", "茄苳", "香山",
]

# 即時壅塞告警開關（預設關閉；改為 True 可在終端機列出壅塞路段或自行接 Notify）
ENABLE_ALERT = False
ALERT_CONGESTION_LEVEL = 4

CSV_HEADER = [
    "date", "time", "section_id", "road_name", "direction",
    "section_name", "length_km", "speed_kmh", "travel_time_sec",
    "congestion_level", "data_time",
]


def strip_ns(tag: str) -> str:
    return tag.split("}", 1)[-1] if "}" in tag else tag


def fetch_xml(url: str, timeout: int = 30) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def load_section_map(cache_path: Path, force: bool = False) -> dict[str, dict[str, str]]:
    if not force and cache_path.exists():
        age_sec = time.time() - cache_path.stat().st_mtime
        if age_sec < 24 * 3600:
            return json.loads(cache_path.read_text(encoding="utf-8"))

    xml_text = fetch_xml(SECTION_URL)
    root = ET.fromstring(xml_text)
    section_map: dict[str, dict[str, str]] = {}

    for el in root.iter():
        if strip_ns(el.tag) != "Section":
            continue
        fields = {strip_ns(c.tag): (c.text or "").strip() for c in el}
        sid = fields.get("SectionID", "")
        road = fields.get("RoadName", "")
        name = fields.get("SectionName", "")
        if not sid:
            continue
        if not any(r in road for r in TARGET_ROADS):
            continue
        if not any(kw in name for kw in NORTH_KEYWORDS):
            continue
        section_map[sid] = {
            "road_name": road,
            "direction": fields.get("RoadDirection", ""),
            "section_name": name,
            "length_km": fields.get("SectionLength", ""),
        }

    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(section_map, ensure_ascii=False, indent=2), encoding="utf-8")
    return section_map


def collect_once(out_root: Path, cache_path: Path, force_sections: bool = False) -> int:
    section_map = load_section_map(cache_path, force=force_sections)
    xml_text = fetch_xml(LIVE_URL)
    root = ET.fromstring(xml_text)

    update_time = ""
    for c in root:
        if strip_ns(c.tag) == "UpdateTime":
            update_time = (c.text or "").strip()
            break

    now = datetime.now(TAIPEI_TZ)
    date_str = update_time[:10] if len(update_time) >= 10 else now.strftime("%Y-%m-%d")
    time_str = update_time[11:16] if len(update_time) >= 16 else now.strftime("%H:%M")

    rows: list[list[str]] = []
    alerts: list[str] = []

    for el in root.iter():
        if strip_ns(el.tag) != "LiveTraffic":
            continue
        fields = {strip_ns(c.tag): (c.text or "").strip() for c in el}
        sid = fields.get("SectionID", "")
        meta = section_map.get(sid)
        if not meta:
            continue
        speed = fields.get("TravelSpeed", "")
        try:
            sp_num = float(speed)
        except ValueError:
            continue
        if sp_num < 0:
            continue

        cong = fields.get("CongestionLevel", "")
        if ENABLE_ALERT and cong.isdigit() and int(cong) >= ALERT_CONGESTION_LEVEL:
            alerts.append(f"[{meta['road_name']} {meta['direction']}] {meta['section_name']}: {speed} km/h (L{cong})")

        rows.append([
            date_str, time_str, sid,
            meta["road_name"], meta["direction"], meta["section_name"], meta["length_km"],
            speed, fields.get("TravelTime", ""), cong,
            fields.get("DataCollectTime", f"{date_str}T{time_str}:00"),
        ])

    if not rows:
        print(f"[{date_str} {time_str}] 無有效北區路段資料")
        return 0

    out_csv = out_root / date_str[:4] / date_str[5:7] / f"{date_str}.csv"
    out_csv.parent.mkdir(parents=True, exist_ok=True)

    exists = out_csv.exists()
    if exists:
        existing_text = out_csv.read_text(encoding="utf-8-sig")
        if f"\n{date_str},{time_str}," in existing_text:
            print(f"[{date_str} {time_str}] 已存在，略過重複寫入")
            return 0

    with out_csv.open("a" if exists else "w", encoding="utf-8-sig" if not exists else "utf-8", newline="") as f:
        writer = csv.writer(f)
        if not exists:
            writer.writerow(CSV_HEADER)
        writer.writerows(rows)

    print(f"[OK] {date_str} {time_str}: {len(rows)} 路段 -> {out_csv}")
    if alerts:
        print(f"[ALERT] 壅塞等級 >= {ALERT_CONGESTION_LEVEL}（共 {len(alerts)} 路段）：")
        for line in alerts[:20]:
            print("  " + line)
    return len(rows)


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch Northern Taiwan Freeway LiveTraffic.xml.")
    parser.add_argument("--out-dir", default="data/live", help="Output dir for YYYY/MM/YYYY-MM-DD.csv.")
    parser.add_argument("--cache", default="data/north_sections.json", help="Cached Section.xml mapping.")
    parser.add_argument("--refresh-sections", action="store_true", help="Force re-download Section.xml.")
    args = parser.parse_args()
    collect_once(Path(args.out_dir), Path(args.cache), force_sections=args.refresh_sections)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
