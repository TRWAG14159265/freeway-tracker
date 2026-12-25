#!/usr/bin/env python3
"""Download and filter Freeway Bureau TDCS M05A daily archives for Northern Taiwan.

Archive URL format:
  https://tisvcloud.freeway.gov.tw/history/TDCS/M05A/M05A_YYYYMMDD.tar.gz

Each archive contains 288 5-minute CSV files (no header):
  TimeStamp, GantryFrom, GantryTo, VehicleType, SpaceMeanSpeed, Traffic

VehicleType codes:
  31=小客車, 32=小貨車, 41=大客車, 42=大貨車, 5=聯結車

Output layout (scales cleanly to 1-10 years):
  data/m05a/YYYY/MM/YYYY-MM-DD.parquet
  data/daily_summary.csv  (UTF-8 with BOM, deduplicated by date)
"""

from __future__ import annotations

import argparse
import csv
import io
import re
import tarfile
import time
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

TAIPEI_TZ = timezone(timedelta(hours=8), name="Asia/Taipei")
ARCHIVE_URL = "https://tisvcloud.freeway.gov.tw/history/TDCS/M05A/M05A_{ymd}.tar.gz"
HOURLY_DIR_URL = "https://tisvcloud.freeway.gov.tw/history/TDCS/M05A/{ymd}/{hh:02d}/"
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)

# Northern Taiwan eTag gantry km prefixes (基隆 / 台北 / 新北 / 桃園 / 新竹 / 宜蘭)
# Freeway gantry ID format: 01F0005N -> highway=01, km=0005 (0.5 km), dir=N/S
NORTH_GANTRY_MAX_KM = {
    "01": 1000,   # 國道1號：基隆端(0km) ~ 新竹/頭份(100km)，涵蓋 01F / 01H(高架)
    "02": 300,    # 國道2號：桃園機場 ~ 鶯歌系統（全線）
    "03": 1050,   # 國道3號：基金(0km) ~ 寶山/香山(105km)，涵蓋 03A(3甲)
    "05": 600,    # 國道5號：南港系統 ~ 蘇澳（全線）
}


def is_northern_gantry(gantry_id: str) -> bool:
    s = gantry_id.strip()
    if len(s) < 7:
        return False
    hw = s[:2]
    max_km = NORTH_GANTRY_MAX_KM.get(hw)
    if max_km is None:
        return False
    km_part = s[3:7]
    if not km_part.isdigit():
        return False
    return int(km_part) <= max_km


def download_archive(target_date: date, timeout: int = 90) -> bytes | None:
    ymd = target_date.strftime("%Y%m%d")
    url = ARCHIVE_URL.format(ymd=ymd)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            if resp.status != 200:
                print(f"[SKIP] {target_date}: HTTP {resp.status} ({url})")
                return None
            return resp.read()
    except urllib.error.HTTPError as e:
        print(f"[SKIP] {target_date}: HTTP {e.code} ({url})")
        return None
    except Exception as e:
        print(f"[ERR ] {target_date}: {e}")
        return None


def parse_csv_text_into(text: str, rows: list[tuple[str, str, str, int, float, int]]) -> None:
    reader = csv.reader(io.StringIO(text))
    for cols in reader:
        if len(cols) < 6:
            continue
        ts, g_from, g_to, vtype, speed, traffic = cols[:6]
        if not (is_northern_gantry(g_from) or is_northern_gantry(g_to)):
            continue
        try:
            vt = int(vtype)
            sp = float(speed)
            vol = int(traffic)
        except ValueError:
            continue
        rows.append((ts.strip(), g_from.strip(), g_to.strip(), vt, sp, vol))


def rows_to_df(rows: list[tuple[str, str, str, int, float, int]], target_date: date) -> pd.DataFrame:
    df = pd.DataFrame(
        rows,
        columns=["timestamp", "gantry_from", "gantry_to", "vehicle_type", "speed_kmh", "traffic"],
    )
    if not df.empty:
        df["timestamp"] = pd.to_datetime(df["timestamp"], errors="coerce")
        df["vehicle_type"] = df["vehicle_type"].astype("int16")
        df["speed_kmh"] = df["speed_kmh"].astype("float32")
        df["traffic"] = df["traffic"].astype("int32")
        df["gantry_from"] = df["gantry_from"].astype("category")
        df["gantry_to"] = df["gantry_to"].astype("category")
        df["date"] = target_date.isoformat()
    return df


def parse_tar_gz_to_df(blob: bytes, target_date: date) -> pd.DataFrame:
    rows: list[tuple[str, str, str, int, float, int]] = []
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tf:
        for member in tf.getmembers():
            if not member.isfile() or not member.name.lower().endswith(".csv"):
                continue
            extracted = tf.extractfile(member)
            if extracted is None:
                continue
            text = extracted.read().decode("utf-8-sig", errors="replace")
            parse_csv_text_into(text, rows)
    return rows_to_df(rows, target_date)


def fetch_hourly_csvs_to_df(target_date: date, file_sleep: float = 0.1, timeout: int = 30) -> pd.DataFrame:
    """Fallback when daily tar.gz is not yet packaged: read YYYYMMDD/HH/*.csv."""
    ymd = target_date.strftime("%Y%m%d")
    rows: list[tuple[str, str, str, int, float, int]] = []
    files_read = 0

    for hh in range(24):
        dir_url = HOURLY_DIR_URL.format(ymd=ymd, hh=hh)
        req = urllib.request.Request(dir_url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                html = resp.read().decode("utf-8", errors="replace")
        except urllib.error.HTTPError:
            continue
        except Exception as e:
            print(f"  [WARN] {dir_url}: {e}")
            continue

        csv_names = sorted(set(re.findall(r'href="([^"]+\.csv)"', html, flags=re.IGNORECASE)))
        for name in csv_names:
            csv_url = name if name.startswith("http") else (dir_url + name.lstrip("/"))
            try:
                creq = urllib.request.Request(csv_url, headers={"User-Agent": USER_AGENT})
                with urllib.request.urlopen(creq, timeout=timeout) as cresp:
                    text = cresp.read().decode("utf-8-sig", errors="replace")
                parse_csv_text_into(text, rows)
                files_read += 1
                if file_sleep > 0:
                    time.sleep(file_sleep)
            except Exception as e:
                print(f"  [WARN] {csv_url}: {e}")
        if csv_names:
            print(f"  hour {hh:02d}: {len(csv_names)} files (total rows so far: {len(rows):,})")

    print(f"  [FALLBACK] {target_date}: read {files_read} CSV files from YYYYMMDD/HH/")
    return rows_to_df(rows, target_date)


def update_daily_summary(summary_path: Path, target_date: date, df: pd.DataFrame) -> None:
    if df.empty:
        return
    valid = df[(df["speed_kmh"] > 0) & (df["traffic"] > 0)]
    total_vol = int(valid["traffic"].sum())
    weighted_speed = (
        float((valid["speed_kmh"] * valid["traffic"]).sum() / total_vol) if total_vol > 0 else 0.0
    )
    congested_vol = int(valid[valid["speed_kmh"] < 60]["traffic"].sum())
    congested_pct = round(congested_vol / total_vol * 100.0, 2) if total_vol > 0 else 0.0

    # Passenger car (31) vs heavy vehicles (41, 42, 5)
    car_vol = int(valid[valid["vehicle_type"] == 31]["traffic"].sum())
    heavy_vol = int(valid[valid["vehicle_type"].isin([41, 42, 5])]["traffic"].sum())

    new_row = {
        "date": target_date.isoformat(),
        "rows": int(len(df)),
        "total_traffic": total_vol,
        "weighted_avg_speed_kmh": round(weighted_speed, 2),
        "congested_below60_pct": congested_pct,
        "car_type31_traffic": car_vol,
        "heavy_type41_42_5_traffic": heavy_vol,
        "is_weekend": int(target_date.weekday() >= 5),
    }

    summary_path.parent.mkdir(parents=True, exist_ok=True)
    if summary_path.exists():
        old_df = pd.read_csv(summary_path, encoding="utf-8-sig")
        old_df = old_df[old_df["date"] != target_date.isoformat()]
        out_df = pd.concat([old_df, pd.DataFrame([new_row])], ignore_index=True)
    else:
        out_df = pd.DataFrame([new_row])

    out_df = out_df.sort_values("date").reset_index(drop=True)
    out_df.to_csv(summary_path, index=False, encoding="utf-8-sig")


def build_date_list(args: argparse.Namespace) -> list[date]:
    today = datetime.now(TAIPEI_TZ).date()
    if args.date:
        return [date.fromisoformat(args.date)]
    if args.start and args.end:
        s = date.fromisoformat(args.start)
        e = date.fromisoformat(args.end)
        if s > e:
            raise ValueError("start date must be <= end date")
        out = []
        cur = s
        while cur <= e:
            out.append(cur)
            cur += timedelta(days=1)
        return out
    days = args.days or 1
    end_d = today - timedelta(days=1)
    start_d = end_d - timedelta(days=days - 1)
    return [start_d + timedelta(days=i) for i in range(days)]


def main() -> int:
    parser = argparse.ArgumentParser(description="Fetch TDCS M05A Northern Taiwan freeway data.")
    parser.add_argument("--date", help="Single date YYYY-MM-DD.")
    parser.add_argument("--days", type=int, help="Fetch the past N days ending yesterday.")
    parser.add_argument("--start", help="Start date YYYY-MM-DD for backfill.")
    parser.add_argument("--end", help="End date YYYY-MM-DD for backfill.")
    parser.add_argument("--out-dir", default="data/m05a", help="Root dir for YYYY/MM/YYYY-MM-DD.parquet.")
    parser.add_argument("--summary-csv", default="data/daily_summary.csv", help="Path to daily_summary.csv.")
    parser.add_argument("--sleep", type=float, default=42.0, help="Seconds to wait between archive requests (rate limit safety).")
    parser.add_argument("--force", action="store_true", help="Re-download even if parquet already exists.")
    args = parser.parse_args()

    out_root = Path(args.out_dir)
    summary_path = Path(args.summary_csv)
    dates = build_date_list(args)
    print(f"Target dates: {len(dates)} ({dates[0]} .. {dates[-1]})")

    fetched_any = False
    for idx, d in enumerate(dates):
        parquet_path = out_root / f"{d.year:04d}" / f"{d.month:02d}" / f"{d.isoformat()}.parquet"
        if parquet_path.exists() and not args.force:
            print(f"[EXIST] {d} -> {parquet_path} (skipped)")
            continue

        if fetched_any and args.sleep > 0:
            print(f"Sleeping {args.sleep:.1f}s to respect Freeway Bureau rate limit...")
            time.sleep(args.sleep)

        blob = download_archive(d)
        fetched_any = True
        if blob is not None:
            df = parse_tar_gz_to_df(blob, d)
        else:
            print(f"[INFO] {d}: falling back to hourly CSV directory...")
            df = fetch_hourly_csvs_to_df(d)
        if df.empty:
            print(f"[WARN] {d}: 0 Northern Taiwan rows matched.")
            continue

        parquet_path.parent.mkdir(parents=True, exist_ok=True)
        df.to_parquet(parquet_path, index=False, compression="zstd")
        update_daily_summary(summary_path, d, df)
        print(f"[OK] {d}: {len(df):,} rows -> {parquet_path} ({parquet_path.stat().st_size / 1024:.1f} KB)")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
