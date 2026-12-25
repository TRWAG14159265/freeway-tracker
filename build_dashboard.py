#!/usr/bin/env python3
"""Build a standalone interactive HTML dashboard from Northern Taiwan M05A Parquet files.

Usage:
  python build_dashboard.py
  -> Generates data/dashboard.html (double-click to open in any browser, works offline with Chart.js CDN)
"""

from __future__ import annotations

import json
from pathlib import Path

import pandas as pd

VEHICLE_LABELS = {
    31: "小客車",
    32: "小貨車",
    41: "大客車",
    42: "大貨車",
    5: "聯結車",
}
HW_LABELS = {
    "01": "國道1號",
    "02": "國道2號",
    "03": "國道3號",
    "05": "國道5號",
}
WEEKDAY_LABELS = ["週一", "週二", "週三", "週四", "週五", "週六", "週日"]


def load_gantry_meta(data_dir: Path) -> dict[str, dict]:
    p = data_dir / "etag_gantries.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def format_pair_label(gf: str, gt: str, gmeta: dict[str, dict]) -> str:
    mf = gmeta.get(gf)
    mt = gmeta.get(gt)
    if mf and mt:
        sf = mf.get("start") or mf.get("label") or gf
        st = mt.get("end") or mt.get("start") or mt.get("label") or gt
        road = mf.get("road") or HW_LABELS.get(gf[:2], gf[:2])
        d = mf.get("dir") or gf[-1:]
        return f"{road}({d}) {sf}→{st}"
    return f"{gf} → {gt}"


def get_direction(gf: str, gmeta: dict[str, dict]) -> str:
    mf = gmeta.get(gf)
    d = (mf.get("dir") if mf else "") or ""
    d = d.strip().upper()
    if d in ("S", "N"):
        return d
    tail = gf.strip()[-1:].upper()
    return tail if tail in ("S", "N") else ""


def build_payload(data_dir: Path) -> dict:
    """Stream one daily Parquet file at a time so even 1-10 years fits in < 50 MB RAM."""
    parquet_files = sorted((data_dir / "m05a").rglob("*.parquet"))
    if not parquet_files:
        raise FileNotFoundError(f"No parquet files found under {data_dir / 'm05a'}")

    gmeta = load_gantry_meta(data_dir)
    dir_cache: dict[str, str] = {}

    def cached_dir(gf: str) -> str:
        val = dir_cache.get(gf)
        if val is None:
            val = get_direction(gf, gmeta)
            dir_cache[gf] = val
        return val

    total_rows = 0
    total_traffic = 0
    total_weighted_sp = 0.0
    total_cong_vol = 0
    dates: list[str] = []

    daily_acc: dict[str, list] = {}        # date -> [is_weekend, vol, w_sp, cong_vol]
    hr_acc: dict[tuple, list] = {}         # (hw, dir, is_wk, hour) -> [vol, w_sp]
    pair_acc: dict[tuple, list] = {}       # (hw, dir, gf, gt) -> [vol, w_sp, cong_vol]
    vt_acc: dict[int, list] = {}           # vt -> [vol, w_sp]
    hm_acc: dict[tuple, list] = {}         # (hw, dir, dow, hour) -> [vol, w_sp, cong_vol]
    # Compact monthly buckets for fast interactive date-range slicing in HTML
    m_pair: dict[str, dict[str, list]] = {}   # YYYY-MM -> pair_key -> [vol, w_sp, cong_vol]
    m_hr: dict[str, dict[str, list]] = {}     # YYYY-MM -> "hw|dir|wk|h" -> [vol, w_sp]
    m_vt: dict[str, dict[int, list]] = {}     # YYYY-MM -> vt -> [vol, w_sp]
    m_hm: dict[str, dict[str, list]] = {}     # YYYY-MM -> "hw|dir|dow|h" -> [vol, w_sp, cong_vol]

    for idx, p in enumerate(parquet_files, 1):
        df = pd.read_parquet(p)
        if df.empty:
            continue
        total_rows += len(df)
        date_str = str(df["date"].iloc[0]) if "date" in df.columns else p.stem
        dates.append(date_str)

        valid = df[(df["speed_kmh"] > 0) & (df["traffic"] > 0)]
        if valid.empty:
            continue

        ts = valid["timestamp"]
        hours = ts.dt.hour
        dows = ts.dt.day_of_week
        is_wk = bool(int(dows.iloc[0]) >= 5)

        gf_s = valid["gantry_from"].astype(str)
        gt_s = valid["gantry_to"].astype(str)
        hw_s = gf_s.str[:2]
        dir_s = gf_s.map(cached_dir)
        vol_s = valid["traffic"].astype("int64")
        wsp_s = valid["speed_kmh"].astype("float64") * vol_s
        cong_s = vol_s.where(valid["speed_kmh"] < 60, 0)

        # Global + daily
        d_vol = int(vol_s.sum())
        d_wsp = float(wsp_s.sum())
        d_cong = int(cong_s.sum())
        total_traffic += d_vol
        total_weighted_sp += d_wsp
        total_cong_vol += d_cong
        daily_acc[date_str] = [is_wk, d_vol, d_wsp, d_cong]
        ym = date_str[:7]
        mp = m_pair.setdefault(ym, {})
        mh = m_hr.setdefault(ym, {})
        mv = m_vt.setdefault(ym, {})
        mhm = m_hm.setdefault(ym, {})

        tmp = pd.DataFrame({
            "hw": hw_s, "dir": dir_s, "gf": gf_s, "gt": gt_s,
            "hour": hours, "dow": dows, "vt": valid["vehicle_type"].astype("int16"),
            "vol": vol_s, "wsp": wsp_s, "cong": cong_s,
        })

        # Hourly profile
        for (hw, d, h), g in tmp.groupby(["hw", "dir", "hour"], sort=False)[["vol", "wsp"]].sum().iterrows():
            gv, gw = int(g["vol"]), float(g["wsp"])
            k = (hw, d, is_wk, int(h))
            acc = hr_acc.setdefault(k, [0, 0.0])
            acc[0] += gv; acc[1] += gw
            mk = f"{hw}|{d}|{1 if is_wk else 0}|{int(h)}"
            ma = mh.setdefault(mk, [0, 0.0])
            ma[0] += gv; ma[1] += gw

        # Pairs
        for (hw, d, gf, gt), g in tmp.groupby(["hw", "dir", "gf", "gt"], sort=False)[["vol", "wsp", "cong"]].sum().iterrows():
            gv, gw, gc = int(g["vol"]), float(g["wsp"]), int(g["cong"])
            k = (hw, d, gf, gt)
            acc = pair_acc.setdefault(k, [0, 0.0, 0])
            acc[0] += gv; acc[1] += gw; acc[2] += gc
            pk = f"{gf}|{gt}"
            pa = mp.setdefault(pk, [0, 0.0, 0])
            pa[0] += gv; pa[1] += gw; pa[2] += gc

        # Vehicle types
        for vt, g in tmp.groupby("vt", sort=False)[["vol", "wsp"]].sum().iterrows():
            gv, gw = int(g["vol"]), float(g["wsp"])
            ivt = int(vt)
            acc = vt_acc.setdefault(ivt, [0, 0.0])
            acc[0] += gv; acc[1] += gw
            va = mv.setdefault(ivt, [0, 0.0])
            va[0] += gv; va[1] += gw

        # Heatmap (by highway + direction + day-of-week + hour)
        for (hw, d, dw, h), g in tmp.groupby(["hw", "dir", "dow", "hour"], sort=False)[["vol", "wsp", "cong"]].sum().iterrows():
            gv, gw, gc = int(g["vol"]), float(g["wsp"]), int(g["cong"])
            k = (hw, d, int(dw), int(h))
            acc = hm_acc.setdefault(k, [0, 0.0, 0])
            acc[0] += gv; acc[1] += gw; acc[2] += gc
            hmk = f"{hw}|{d}|{int(dw)}|{int(h)}"
            hma = mhm.setdefault(hmk, [0, 0.0, 0])
            hma[0] += gv; hma[1] += gw; hma[2] += gc

        if idx % 50 == 0 or idx == len(parquet_files):
            print(f"  processed {idx}/{len(parquet_files)} days ({date_str})...")

    dates = sorted(set(dates))
    avg_speed = round(total_weighted_sp / total_traffic, 2) if total_traffic else 0.0
    cong_pct = round(total_cong_vol / total_traffic * 100.0, 2) if total_traffic else 0.0

    daily = [
        {
            "date": d,
            "is_weekend": v[0],
            "traffic": v[1],
            "avg_speed": round(v[2] / v[1], 2) if v[1] else 0.0,
            "cong_pct": round(v[3] / v[1] * 100.0, 2) if v[1] else 0.0,
        }
        for d, v in sorted(daily_acc.items())
    ]

    hourly_profiles: dict[str, dict[str, dict[str, list[float | None]]]] = {}
    for hw in ["01", "03", "05"]:
        hourly_profiles[hw] = {}
        for d_key in ["ALL", "S", "N"]:
            hourly_profiles[hw][d_key] = {"weekday": [None] * 24, "weekend": [None] * 24}
            for is_wk, wk_label in [(False, "weekday"), (True, "weekend")]:
                for h in range(24):
                    tv, tw = 0, 0.0
                    for (khw, kd, kwk, kh), (av, aw) in hr_acc.items():
                        if khw == hw and kwk == is_wk and kh == h and (d_key == "ALL" or kd == d_key):
                            tv += av
                            tw += aw
                    if tv > 0:
                        hourly_profiles[hw][d_key][wk_label][h] = round(tw / tv, 1)

    pair_rows = []
    for (hw, d, gf, gt), (vol, wsp, cvol) in pair_acc.items():
        if vol <= 0:
            continue
        pair_rows.append({
            "hw": hw,
            "dir": d,
            "hw_label": HW_LABELS.get(hw, hw),
            "gantry_from": gf,
            "gantry_to": gt,
            "pair": f"{gf} → {gt}",
            "label": format_pair_label(gf, gt, gmeta),
            "traffic": vol,
            "avg_speed": round(wsp / vol, 1),
            "cong_pct": round(cvol / vol * 100.0, 1),
        })

    pair_vols = sorted(r["traffic"] for r in pair_rows)
    q25 = pair_vols[len(pair_vols) // 4] if pair_vols else 0
    congested_list = sorted(
        [r for r in pair_rows if r["traffic"] >= q25],
        key=lambda r: (r["cong_pct"], -r["avg_speed"]),
        reverse=True,
    )[:120]

    map_segments = []
    if gmeta:
        for r in pair_rows:
            mf = gmeta.get(r["gantry_from"])
            mt = gmeta.get(r["gantry_to"])
            if not mf or not mt or mf.get("lat") is None or mt.get("lat") is None:
                continue
            map_segments.append({
                "hw": r["hw"],
                "dir": r["dir"],
                "hw_label": r["hw_label"],
                "pair": r["pair"],
                "label": r["label"],
                "from": [mf["lat"], mf["lon"]],
                "to": [mt["lat"], mt["lon"]],
                "avg_speed": r["avg_speed"],
                "cong_pct": r["cong_pct"],
                "traffic": r["traffic"],
            })

    vehicles = [
        {
            "type": vt,
            "label": VEHICLE_LABELS.get(vt, str(vt)),
            "traffic": v[0],
            "share_pct": round(v[0] / total_traffic * 100.0, 2) if total_traffic else 0.0,
            "avg_speed": round(v[1] / v[0], 1) if v[0] else 0.0,
        }
        for vt, v in sorted(vt_acc.items(), key=lambda x: x[1][0], reverse=True)
    ]

    heatmap = {
        f"{hw}|{d}|{dw}|{h}": [v[0], round(v[1], 1), v[2]]
        for (hw, d, dw, h), v in hm_acc.items()
    }

    # Compact pair meta lookup for client-side month-range re-aggregation
    pair_meta = {}
    for r in pair_rows:
        gf, gt = r["gantry_from"], r["gantry_to"]
        mf = gmeta.get(gf) if gmeta else None
        mt = gmeta.get(gt) if gmeta else None
        pair_meta[f"{gf}|{gt}"] = {
            "hw": r["hw"],
            "dir": r["dir"],
            "hw_label": r["hw_label"],
            "pair": r["pair"],
            "label": r["label"],
            "from": [mf["lat"], mf["lon"]] if (mf and mf.get("lat") is not None) else None,
            "to": [mt["lat"], mt["lon"]] if (mt and mt.get("lat") is not None) else None,
        }

    # Round floats in monthly buckets to keep dashboard.html small
    m_pair_c = {ym: {k: [v[0], round(v[1], 1), v[2]] for k, v in d.items()} for ym, d in m_pair.items()}
    m_hr_c = {ym: {k: [v[0], round(v[1], 1)] for k, v in d.items()} for ym, d in m_hr.items()}
    m_vt_c = {ym: {str(k): [v[0], round(v[1], 1)] for k, v in d.items()} for ym, d in m_vt.items()}
    m_hm_c = {ym: {k: [v[0], round(v[1], 1), v[2]] for k, v in d.items()} for ym, d in m_hm.items()}

    return {
        "meta": {
            "date_count": len(dates),
            "date_start": dates[0],
            "date_end": dates[-1],
            "total_rows": total_rows,
            "total_traffic": total_traffic,
            "avg_speed": avg_speed,
            "cong_pct": cong_pct,
        },
        "daily": daily,
        "hourly_profiles": hourly_profiles,
        "congested_pairs": congested_list,
        "map_segments": map_segments,
        "vehicles": vehicles,
        "heatmap": heatmap,
        "weekdays": WEEKDAY_LABELS,
        "vehicle_labels": {str(k): v for k, v in VEHICLE_LABELS.items()},
        "pair_meta": pair_meta,
        "monthly": {
            "months": sorted(m_pair.keys()),
            "pair": m_pair_c,
            "hr": m_hr_c,
            "vt": m_vt_c,
            "hm": m_hm_c,
        },
    }


HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-Hant" data-theme="light">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>北台灣國道 M05A 車速分析儀表板</title>
  <link rel="icon" type="image/svg+xml" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 100 100'%3E%3Ctext y='.9em' font-size='88'%3E%F0%9F%9B%A3%EF%B8%8F%3C/text%3E%3C/svg%3E" />
  <script src="https://cdn.jsdelivr.net/npm/chart.js@4.4.4/dist/chart.umd.min.js"></script>
  <link rel="stylesheet" href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css" />
  <script src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js"></script>
  <style>
    :root {
      --bg:#f4f6f9; --surface:#fff; --surface2:#f8fafc; --border:#e5e7eb;
      --text:#111827; --muted:#6b7280; --accent:#2563eb; --grid:rgba(15,23,42,.08);
    }
    html[data-theme="dark"] {
      --bg:#0b1120; --surface:#111827; --surface2:#1e293b; --border:#263348;
      --text:#f3f4f6; --muted:#9ca3af; --accent:#60a5fa; --grid:rgba(148,163,184,.16);
    }
    *{box-sizing:border-box}
    body{margin:0;font-family:'Segoe UI','Microsoft JhengHei',sans-serif;background:var(--bg);color:var(--text)}
    .wrap{max-width:1240px;margin:0 auto;padding:18px}
    header{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:12px;margin-bottom:16px}
    h1{margin:0;font-size:22px}
    .sub{font-size:12px;color:var(--muted)}
    button,select{font:inherit;font-size:13px;padding:6px 12px;border-radius:8px;border:1px solid var(--border);background:var(--surface);color:var(--text);cursor:pointer}
    button.active{background:var(--accent);color:#fff;border-color:var(--accent)}
    .kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(190px,1fr));gap:12px;margin-bottom:16px}
    .kpi,.card{background:var(--surface);border:1px solid var(--border);border-radius:12px;padding:14px 16px}
    .kpi-label{font-size:12px;color:var(--muted)}
    .kpi-val{font-size:24px;font-weight:700;margin:4px 0}
    .card{margin-bottom:16px}
    .card-hd{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;gap:8px;margin-bottom:10px}
    .card-hd h3{margin:0;font-size:15px}
    .grid2{display:grid;grid-template-columns:repeat(auto-fit,minmax(360px,1fr));gap:16px}
    .chart-box{position:relative;height:300px}
    .chart-box.sm{height:250px}
    table{width:100%;border-collapse:collapse;font-size:13px}
    th,td{padding:7px 9px;border-bottom:1px solid var(--border);text-align:right}
    th:first-child,td:first-child,th:nth-child(2),td:nth-child(2){text-align:left}
    th{background:var(--surface2);color:var(--muted)}
    .hm{width:100%;border-collapse:separate;border-spacing:2px;font-size:11px}
    .hm td,.hm th{padding:4px 2px;text-align:center;border:none;border-radius:3px}
    .hm th{background:transparent;color:var(--muted)}
    .badge{display:inline-block;padding:2px 7px;border-radius:999px;font-size:11px;background:var(--surface2);border:1px solid var(--border)}
    html[data-theme="dark"] .leaflet-tile-pane{filter:invert(100%) hue-rotate(180deg) brightness(92%) contrast(92%)}
    #pairBody tr{cursor:pointer;transition:background .15s}
    #pairBody tr:hover{background:var(--surface2)}
    .modal-backdrop{position:fixed;inset:0;background:rgba(15,23,42,.58);display:none;align-items:center;justify-content:center;z-index:2000;padding:16px}
    .modal-backdrop.open{display:flex}
    .modal-card{background:var(--surface);border:1px solid var(--border);border-radius:14px;width:min(820px,100%);max-height:92vh;overflow:hidden;box-shadow:0 20px 50px rgba(0,0,0,.35);display:flex;flex-direction:column}
    .modal-hd{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;padding:14px 16px;border-bottom:1px solid var(--border)}
    .modal-stats{display:flex;flex-wrap:wrap;gap:10px;padding:10px 16px;background:var(--surface2);border-bottom:1px solid var(--border);font-size:13px;align-items:center;justify-content:space-between}
    #modalMap{height:400px;width:100%}
    .gantry-pin{width:24px;height:24px;border-radius:999px;color:#fff;font-weight:700;font-size:12px;display:flex;align-items:center;justify-content:center;border:2px solid #fff;box-shadow:0 2px 6px rgba(0,0,0,.35)}
  </style>
</head>
<body>
<div class="wrap">
  <header>
    <div>
      <h1>🛣️ 北台灣國道 M05A 車速分析儀表板</h1>
      <div class="sub" id="metaSub"></div>
    </div>
    <div>
      <button id="themeBtn" onclick="toggleTheme()">🌙 深色</button>
    </div>
  </header>

  <div class="card" style="padding:10px 14px;">
    <div style="display:flex;flex-wrap:wrap;gap:8px;align-items:center;justify-content:space-between;">
      <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;">
        <span class="sub" style="font-weight:600;">📅 時間區間：</span>
        <input type="date" id="startDate" onchange="applyDateRange()" style="font:inherit;font-size:13px;padding:5px 8px;border-radius:8px;border:1px solid var(--border);background:var(--surface);color:var(--text);" />
        <span class="sub">～</span>
        <input type="date" id="endDate" onchange="applyDateRange()" style="font:inherit;font-size:13px;padding:5px 8px;border-radius:8px;border:1px solid var(--border);background:var(--surface);color:var(--text);" />
      </div>
      <div style="display:flex;flex-wrap:wrap;gap:6px;align-items:center;">
        <button onclick="setPreset('ALL')">全部</button>
        <button onclick="setPreset(7)">近 7 天</button>
        <button onclick="setPreset(30)">近 30 天</button>
        <button onclick="setPreset(90)">近 90 天</button>
        <button onclick="setPreset('H1')">上半年</button>
        <button onclick="setPreset('H2')">下半年</button>
        <select id="monthQuick" onchange="pickMonth(this.value)">
          <option value="">選單月...</option>
        </select>
      </div>
    </div>
    <div class="sub" id="rangeNote" style="margin-top:6px;"></div>
  </div>

  <div class="kpis" id="kpiGrid"></div>

  <div class="card">
    <div class="card-hd">
      <h3>🗺️ 北台灣國道門架車速地圖（國土測繪中心 NLSC）</h3>
      <div style="display:flex;gap:6px;align-items:center;flex-wrap:wrap;">
        <button class="mdir-btn active" data-dir="ALL" onclick="setMapDir('ALL')">全部方向</button>
        <button class="mdir-btn" data-dir="S" onclick="setMapDir('S')">南下 (S)</button>
        <button class="mdir-btn" data-dir="N" onclick="setMapDir('N')">北上 (N)</button>
        <span class="sub" id="mapStatus"></span>
      </div>
    </div>
    <div id="map" style="height:440px;border-radius:10px;border:1px solid var(--border);"></div>
    <div class="sub" style="margin-top:8px;">圖例：<span style="color:#16a34a">●</span> &gt;80 km/h 順暢　<span style="color:#eab308">●</span> 60–80 車多　<span style="color:#f97316">●</span> 40–60 壅塞　<span style="color:#dc2626">●</span> &lt;40 嚴重壅塞（雙向同時顯示時已自動微幅分離，點擊路段查看方向與詳情）</div>
  </div>

  <div class="card">
    <div class="card-hd"><h3>每日加權均速 (km/h) 與壅塞比例 (&lt;60 km/h %)</h3></div>
    <div class="chart-box"><canvas id="dailyChart"></canvas></div>
  </div>

  <div class="grid2">
    <div class="card">
      <div class="card-hd">
        <h3>24 小時平均車速曲線（平日 vs. 假日）</h3>
        <div style="display:flex;gap:6px;flex-wrap:wrap;align-items:center;">
          <button class="hw-btn active" data-hw="01" onclick="setHw('01')">國1</button>
          <button class="hw-btn" data-hw="03" onclick="setHw('03')">國3</button>
          <button class="hw-btn" data-hw="05" onclick="setHw('05')">國5</button>
          <select id="hourlyDir" onchange="renderHourly()">
            <option value="ALL">全部方向</option>
            <option value="S">南下 (S)</option>
            <option value="N">北上 (N)</option>
          </select>
        </div>
      </div>
      <div class="chart-box sm"><canvas id="hourlyChart"></canvas></div>
    </div>
    <div class="card">
      <div class="card-hd"><h3>車種流量占比與平均車速</h3></div>
      <div class="chart-box sm"><canvas id="vehicleChart"></canvas></div>
    </div>
  </div>

  <div class="card">
    <div class="card-hd">
      <h3>星期 × 時段 壅塞比例熱力圖（&lt;60 km/h %）</h3>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <select id="hmHwFilter" onchange="renderHeatmap()">
          <option value="ALL">全部國道</option>
          <option value="01">國道1號</option>
          <option value="03">國道3號</option>
          <option value="05">國道5號</option>
        </select>
        <select id="hmDirFilter" onchange="renderHeatmap()">
          <option value="ALL">全部方向</option>
          <option value="S">南下 (S)</option>
          <option value="N">北上 (N)</option>
        </select>
      </div>
    </div>
    <div style="overflow-x:auto"><table class="hm" id="heatmapTable"></table></div>
  </div>

  <div class="card">
    <div class="card-hd">
      <h3>最易塞車門架區間 Top 15</h3>
      <div style="display:flex;gap:8px;flex-wrap:wrap;">
        <select id="hwFilter" onchange="renderPairs()">
          <option value="ALL">全部國道</option>
          <option value="01">國道1號</option>
          <option value="03">國道3號</option>
          <option value="05">國道5號</option>
        </select>
        <select id="dirFilter" onchange="renderPairs()">
          <option value="ALL">全部方向</option>
          <option value="S">南下 (S)</option>
          <option value="N">北上 (N)</option>
        </select>
      </div>
    </div>
    <table>
      <thead><tr><th>國道 / 方向</th><th>門架區間（點擊查看地圖）</th><th>平均車速 (km/h)</th><th>壅塞比例 (%)</th><th>總通行量</th></tr></thead>
      <tbody id="pairBody"></tbody>
    </table>
  </div>
</div>

<!-- 浮動地圖視窗（Modal） -->
<div class="modal-backdrop" id="gantryModal" onclick="if(event.target===this)closeGantryModal()">
  <div class="modal-card">
    <div class="modal-hd">
      <div>
        <div style="font-size:16px;font-weight:700;" id="modalTitle">-</div>
        <div class="sub" id="modalCode">-</div>
      </div>
      <button onclick="closeGantryModal()" style="font-size:16px;padding:4px 10px;">✕</button>
    </div>
    <div class="modal-stats">
      <div id="modalStatsText" style="display:flex;flex-wrap:wrap;gap:14px;"></div>
      <a id="modalGmapsLink" href="#" target="_blank" rel="noopener" style="font-size:12px;padding:5px 10px;border-radius:8px;border:1px solid var(--border);background:var(--surface);color:var(--accent);text-decoration:none;">📍 在 Google 地圖開啟</a>
    </div>
    <div id="modalMap"></div>
  </div>
</div>

<script>
const DATA = __PAYLOAD__;
let hourlyChart = null, dailyChart = null, vehicleChart = null, leafletMap = null, mapTile = null, mapLayer = null;
let curHw = '01';
let curMapDir = 'ALL';
let mapFitted = false;
let rangeStart = DATA.meta.date_start;
let rangeEnd = DATA.meta.date_end;
let VIEW = null;

function initDateControls(){
  const s = document.getElementById('startDate');
  const e = document.getElementById('endDate');
  s.min = e.min = DATA.meta.date_start;
  s.max = e.max = DATA.meta.date_end;
  s.value = rangeStart;
  e.value = rangeEnd;
  const mq = document.getElementById('monthQuick');
  (DATA.monthly?.months || []).forEach(ym => {
    const opt = document.createElement('option');
    opt.value = ym; opt.textContent = ym;
    mq.appendChild(opt);
  });
}

function setPreset(p){
  document.getElementById('monthQuick').value = '';
  const allDates = DATA.daily.map(d => d.date);
  if(p === 'ALL'){
    rangeStart = DATA.meta.date_start; rangeEnd = DATA.meta.date_end;
  } else if(p === 'H1'){
    const yr = DATA.meta.date_end.slice(0,4);
    rangeStart = yr + '-01-01'; rangeEnd = yr + '-06-30';
  } else if(p === 'H2'){
    const yr = DATA.meta.date_end.slice(0,4);
    rangeStart = yr + '-07-01'; rangeEnd = DATA.meta.date_end;
  } else {
    rangeEnd = allDates[allDates.length - 1];
    const startIdx = Math.max(0, allDates.length - Number(p));
    rangeStart = allDates[startIdx];
  }
  document.getElementById('startDate').value = rangeStart;
  document.getElementById('endDate').value = rangeEnd;
  applyDateRange();
}

function pickMonth(ym){
  if(!ym) return;
  const inMonth = DATA.daily.map(d=>d.date).filter(d=>d.startsWith(ym));
  if(!inMonth.length) return;
  rangeStart = inMonth[0];
  rangeEnd = inMonth[inMonth.length - 1];
  document.getElementById('startDate').value = rangeStart;
  document.getElementById('endDate').value = rangeEnd;
  applyDateRange();
}

function computeView(){
  const daily = DATA.daily.filter(d => d.date >= rangeStart && d.date <= rangeEnd);
  const selMonths = Array.from(new Set(daily.map(d => d.date.slice(0, 7))));
  const isFull = (rangeStart <= DATA.meta.date_start && rangeEnd >= DATA.meta.date_end);

  let totVol = 0, totWsp = 0, totCong = 0;
  daily.forEach(d => {
    totVol += d.traffic;
    totWsp += d.avg_speed * d.traffic;
    totCong += (d.cong_pct / 100) * d.traffic;
  });

  if(isFull || !DATA.monthly){
    return {
      daily,
      meta: { date_count: daily.length, date_start: rangeStart, date_end: rangeEnd, total_rows: DATA.meta.total_rows, total_traffic: totVol, avg_speed: totVol ? Number((totWsp/totVol).toFixed(2)) : 0, cong_pct: totVol ? Number((totCong/totVol*100).toFixed(2)) : 0 },
      hourly_profiles: DATA.hourly_profiles,
      congested_pairs: DATA.congested_pairs,
      map_segments: DATA.map_segments,
      vehicles: DATA.vehicles,
      heatmap: DATA.heatmap,
      note: `目前顯示完整區間：${DATA.meta.date_start} ～ ${DATA.meta.date_end}（共 ${daily.length} 天）`,
    };
  }

  // Re-aggregate monthly buckets for selected months
  const pAcc = {}, hAcc = {}, vAcc = {}, hmAcc = {};
  selMonths.forEach(ym => {
    const mp = DATA.monthly.pair[ym] || {};
    for(const k in mp){
      if(!pAcc[k]) pAcc[k]=[0,0,0];
      pAcc[k][0]+=mp[k][0]; pAcc[k][1]+=mp[k][1]; pAcc[k][2]+=mp[k][2];
    }
    const mh = DATA.monthly.hr[ym] || {};
    for(const k in mh){
      if(!hAcc[k]) hAcc[k]=[0,0];
      hAcc[k][0]+=mh[k][0]; hAcc[k][1]+=mh[k][1];
    }
    const mv = DATA.monthly.vt[ym] || {};
    for(const k in mv){
      if(!vAcc[k]) vAcc[k]=[0,0];
      vAcc[k][0]+=mv[k][0]; vAcc[k][1]+=mv[k][1];
    }
    const mhm = DATA.monthly.hm[ym] || {};
    for(const k in mhm){
      if(!hmAcc[k]) hmAcc[k]=[0,0,0];
      hmAcc[k][0]+=mhm[k][0]; hmAcc[k][1]+=mhm[k][1]; hmAcc[k][2]+=mhm[k][2];
    }
  });

  const hourly_profiles = {};
  ['01','03','05'].forEach(hw => {
    hourly_profiles[hw] = {};
    ['ALL','S','N'].forEach(dk => {
      hourly_profiles[hw][dk] = { weekday: Array(24).fill(null), weekend: Array(24).fill(null) };
      [0,1].forEach(isWk => {
        const wkKey = isWk ? 'weekend' : 'weekday';
        for(let h=0; h<24; h++){
          let tv=0, tw=0;
          const dirs = dk==='ALL' ? ['S','N',''] : [dk];
          dirs.forEach(d => {
            const a = hAcc[`${hw}|${d}|${isWk}|${h}`];
            if(a){ tv+=a[0]; tw+=a[1]; }
          });
          if(tv>0) hourly_profiles[hw][dk][wkKey][h] = Number((tw/tv).toFixed(1));
        }
      });
    });
  });

  const pairRows = [];
  for(const k in pAcc){
    const pm = DATA.pair_meta[k];
    const [vol, wsp, cvol] = pAcc[k];
    if(!pm || vol<=0) continue;
    pairRows.push({
      hw: pm.hw, dir: pm.dir, hw_label: pm.hw_label, pair: pm.pair, label: pm.label,
      from: pm.from, to: pm.to,
      traffic: vol, avg_speed: Number((wsp/vol).toFixed(1)), cong_pct: Number((cvol/vol*100).toFixed(1)),
    });
  }
  const vols = pairRows.map(r=>r.traffic).sort((a,b)=>a-b);
  const q25 = vols.length ? vols[Math.floor(vols.length/4)] : 0;
  const congested_pairs = pairRows.filter(r=>r.traffic>=q25).sort((a,b)=>(b.cong_pct-a.cong_pct)||(a.avg_speed-b.avg_speed)).slice(0,120);
  const map_segments = pairRows.filter(r=>r.from && r.to);

  let vtTot = 0;
  for(const k in vAcc) vtTot += vAcc[k][0];
  const vehicles = Object.keys(vAcc).map(k => ({
    type: Number(k), label: (DATA.vehicle_labels||{})[k] || k,
    traffic: vAcc[k][0], share_pct: vtTot ? Number((vAcc[k][0]/vtTot*100).toFixed(2)) : 0,
    avg_speed: vAcc[k][0] ? Number((vAcc[k][1]/vAcc[k][0]).toFixed(1)) : 0,
  })).sort((a,b)=>b.traffic-a.traffic);

  const heatmap = {};
  for(const k in hmAcc){
    const [vol, wsp, cvol] = hmAcc[k];
    if(vol>0) heatmap[k] = [vol, wsp, cvol];
  }

  return {
    daily,
    meta: { date_count: daily.length, date_start: rangeStart, date_end: rangeEnd, total_rows: DATA.meta.total_rows, total_traffic: totVol, avg_speed: totVol ? Number((totWsp/totVol).toFixed(2)) : 0, cong_pct: totVol ? Number((totCong/totVol*100).toFixed(2)) : 0 },
    hourly_profiles, congested_pairs, map_segments, vehicles, heatmap,
    note: `KPI 與每日趨勢已精確篩選 ${rangeStart} ～ ${rangeEnd}（${daily.length} 天）；地圖／24h 曲線／熱力圖／排行依對應月份彙總（${selMonths.join('、')}）`,
  };
}

function applyDateRange(){
  rangeStart = document.getElementById('startDate').value || DATA.meta.date_start;
  rangeEnd = document.getElementById('endDate').value || DATA.meta.date_end;
  if(rangeStart > rangeEnd){ const t=rangeStart; rangeStart=rangeEnd; rangeEnd=t; }
  renderAll();
}

function css(n){return getComputedStyle(document.documentElement).getPropertyValue(n).trim();}
function fmt(n){return Number(n).toLocaleString('en-US',{maximumFractionDigits:1});}
function toggleTheme(){
  const cur=document.documentElement.getAttribute('data-theme');
  const nxt=cur==='dark'?'light':'dark';
  document.documentElement.setAttribute('data-theme',nxt);
  document.getElementById('themeBtn').textContent=nxt==='dark'?'☀️ 淺色':'🌙 深色';
  renderAll();
}

function renderKPIs(){
  const m=VIEW.meta;
  document.getElementById('metaSub').textContent=`完整收錄：${DATA.meta.date_start} ~ ${DATA.meta.date_end}（共 ${DATA.meta.date_count} 天｜${fmt(DATA.meta.total_rows)} 筆 5 分鐘紀錄）`;
  document.getElementById('rangeNote').textContent=VIEW.note;
  const items=[
    ['選取天數', `${m.date_count} 天`, `${m.date_start} ~ ${m.date_end}`],
    ['區間通行門架次數', fmt(m.total_traffic), '含 5 種車種'],
    ['區間加權均速', `${m.avg_speed} km/h`, '依車流量加權'],
    ['區間壅塞比例', `${m.cong_pct}%`, '車速 < 60 km/h 占比'],
  ];
  document.getElementById('kpiGrid').innerHTML=items.map(([l,v,s])=>
    `<div class="kpi"><div class="kpi-label">${l}</div><div class="kpi-val">${v}</div><div class="kpi-label">${s}</div></div>`
  ).join('');
}

function renderDaily(){
  if(dailyChart) dailyChart.destroy();
  const labels=VIEW.daily.map(d=>d.date.slice(5)+(d.is_weekend?' (休)':''));
  dailyChart=new Chart(document.getElementById('dailyChart'),{
    type:'bar',
    data:{labels,datasets:[
      {type:'line',label:'加權均速 (km/h)',yAxisID:'y',data:VIEW.daily.map(d=>d.avg_speed),borderColor:'#2563eb',backgroundColor:'#2563eb',tension:0.25},
      {type:'bar',label:'壅塞比例 (%)',yAxisID:'y1',data:VIEW.daily.map(d=>d.cong_pct),backgroundColor:'#f9731688',borderRadius:4}
    ]},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:'index',intersect:false},
      plugins:{legend:{labels:{color:css('--text')}}},
      scales:{
        x:{ticks:{color:css('--muted')},grid:{color:css('--grid')}},
        y:{position:'left',ticks:{color:'#2563eb'},grid:{color:css('--grid')}},
        y1:{position:'right',ticks:{color:'#f97316'},grid:{drawOnChartArea:false}}
      }}
  });
}

function setHw(hw){
  curHw=hw;
  document.querySelectorAll('.hw-btn').forEach(b=>b.classList.toggle('active',b.dataset.hw===hw));
  renderHourly();
}

function renderHourly(){
  if(hourlyChart) hourlyChart.destroy();
  const dKey = document.getElementById('hourlyDir').value || 'ALL';
  const p=VIEW.hourly_profiles[curHw][dKey];
  hourlyChart=new Chart(document.getElementById('hourlyChart'),{
    type:'line',
    data:{labels:Array.from({length:24},(_,i)=>String(i).padStart(2,'0')+':00'),datasets:[
      {label:'平日',data:p.weekday,borderColor:'#2563eb',tension:0.25,spanGaps:true},
      {label:'假日',data:p.weekend,borderColor:'#e11d48',tension:0.25,spanGaps:true}
    ]},
    options:{responsive:true,maintainAspectRatio:false,interaction:{mode:'index',intersect:false},
      plugins:{legend:{labels:{color:css('--text')}}},
      scales:{x:{ticks:{color:css('--muted')},grid:{color:css('--grid')}},y:{ticks:{color:css('--muted')},grid:{color:css('--grid')},suggestedMin:40,suggestedMax:110}}}
  });
}

function renderVehicles(){
  if(vehicleChart) vehicleChart.destroy();
  vehicleChart=new Chart(document.getElementById('vehicleChart'),{
    type:'doughnut',
    data:{labels:VIEW.vehicles.map(v=>`${v.label} (${v.share_pct}% / ${v.avg_speed} km/h)`),
      datasets:[{data:VIEW.vehicles.map(v=>v.traffic),backgroundColor:['#2563eb','#10b981','#f59e0b','#ef4444','#8b5cf6']}]},
    options:{responsive:true,maintainAspectRatio:false,plugins:{legend:{position:'right',labels:{color:css('--text'),boxWidth:12}}}}
  });
}

function renderHeatmap(){
  const selHw = document.getElementById('hmHwFilter').value;
  const selDir = document.getElementById('hmDirFilter').value;
  const hws = selHw === 'ALL' ? ['01','03','05','02'] : [selHw];
  const dirs = selDir === 'ALL' ? ['S','N',''] : [selDir];
  let html='<tr><th></th>'+Array.from({length:24},(_,h)=>`<th>${String(h).padStart(2,'0')}</th>`).join('')+'</tr>';
  for(let d=0;d<7;d++){
    html+=`<tr><th>${DATA.weekdays[d]}</th>`;
    for(let h=0;h<24;h++){
      let tv=0, tw=0, tc=0;
      for(const hw of hws){
        for(const dr of dirs){
          const a = VIEW.heatmap[`${hw}|${dr}|${d}|${h}`];
          if(a){ tv+=a[0]; tw+=a[1]; tc+=a[2]; }
        }
      }
      if(tv<=0){html+='<td style="background:var(--surface2);color:var(--muted)">-</td>';continue;}
      const speed = (tw/tv).toFixed(1);
      const cong = tc/tv*100;
      const bg=cong>=40?'#dc2626cc':cong>=25?'#f97316bb':cong>=12?'#facc15aa':cong>=5?'#86efacaa':'#bbf7d066';
      html+=`<td style="background:${bg};color:#111" title="${DATA.weekdays[d]} ${h}:00｜均速 ${speed} km/h｜壅塞 ${cong.toFixed(1)}%">${Math.round(cong)}</td>`;
    }
    html+='</tr>';
  }
  document.getElementById('heatmapTable').innerHTML=html;
}

function setMapDir(dir){
  curMapDir = dir;
  document.querySelectorAll('.mdir-btn').forEach(b=>b.classList.toggle('active', b.dataset.dir===dir));
  renderMap();
}

function offsetSegment(fromPt, toPt, dir){
  if(curMapDir !== 'ALL' || !dir) return [fromPt, toPt];
  const dx = toPt[1] - fromPt[1];
  const dy = toPt[0] - fromPt[0];
  const len = Math.hypot(dx, dy) || 1;
  // Perpendicular offset (~0.0025 deg) so Southbound & Northbound sit cleanly side-by-side
  const shift = 0.0025 * (dir === 'S' ? 1 : -1);
  const ox = (-dy / len) * shift;
  const oy = (dx / len) * shift;
  return [[fromPt[0] + ox, fromPt[1] + oy], [toPt[0] + ox, toPt[1] + oy]];
}

function renderMap(){
  const allSegs = VIEW.map_segments || [];
  const segs = allSegs.filter(s => curMapDir === 'ALL' || s.dir === curMapDir);
  const statusEl = document.getElementById('mapStatus');
  if(!leafletMap){
    leafletMap = L.map('map').setView([25.00, 121.35], 10);
    mapLayer = L.layerGroup().addTo(leafletMap);
  }
  const tileUrl = 'https://wmts.nlsc.gov.tw/wmts/EMAP/default/GoogleMapsCompatible/{z}/{y}/{x}';
  if(!mapTile){
    mapTile = L.tileLayer(tileUrl, { maxZoom: 18, attribution: '&copy; 國土測繪中心 NLSC' }).addTo(leafletMap);
  }
  mapLayer.clearLayers();
  if(segs.length === 0){
    statusEl.textContent = allSegs.length === 0
      ? '尚未載入座標（請先執行 python fetch_etag_meta.py 再重新執行 build_dashboard.py）'
      : '此方向無資料';
    return;
  }
  const dirText = curMapDir === 'S' ? '南下' : curMapDir === 'N' ? '北上' : '雙向';
  statusEl.textContent = `已繪製 ${segs.length} 個門架區間（${dirText}）`;
  const bounds = [];
  segs.forEach(s => {
    const color = s.avg_speed >= 80 ? '#16a34a' : s.avg_speed >= 60 ? '#eab308' : s.avg_speed >= 40 ? '#f97316' : '#dc2626';
    const [p1, p2] = offsetSegment(s.from, s.to, s.dir);
    const line = L.polyline([p1, p2], { color, weight: curMapDir==='ALL' ? 4 : 6, opacity: 0.9 }).addTo(mapLayer);
    const dBadge = s.dir === 'S' ? '南下 (S)' : s.dir === 'N' ? '北上 (N)' : s.dir;
    line.bindPopup(`<b>${s.label}</b><br>方向：<b>${dBadge}</b><br>代碼：${s.pair}<br>平均車速：<b>${s.avg_speed} km/h</b><br>壅塞比例：<b>${s.cong_pct}%</b><br>總通行量：${fmt(s.traffic)}`);
    bounds.push(s.from, s.to);
  });
  if(bounds.length && !mapFitted){
    leafletMap.fitBounds(bounds, { padding: [24, 24] });
    mapFitted = true;
  }
}

let curPairRows = [];
let modalMap = null, modalLayer = null;

function renderPairs(){
  const hw=document.getElementById('hwFilter').value;
  const dir=document.getElementById('dirFilter').value;
  curPairRows=VIEW.congested_pairs.filter(p=>(hw==='ALL'||p.hw===hw)&&(dir==='ALL'||p.dir===dir)).slice(0,15);
  document.getElementById('pairBody').innerHTML=curPairRows.map((r,idx)=>{
    const dColor = r.dir==='S' ? 'color:#2563eb;border-color:#93c5fd;' : r.dir==='N' ? 'color:#0d9488;border-color:#5eead4;' : '';
    const dLabel = r.dir==='S' ? '南下' : r.dir==='N' ? '北上' : (r.dir||'-');
    return `<tr onclick="openGantryModal(${idx})"><td><span class="badge">${r.hw_label}</span> <span class="badge" style="${dColor}">${dLabel}</span></td><td><div>${r.label||r.pair}</div><div class="sub">${r.pair}</div></td><td>${r.avg_speed}</td><td><strong>${r.cong_pct}%</strong></td><td>${fmt(r.traffic)}</td></tr>`;
  }).join('');
}

function openGantryModal(idx){
  const r = curPairRows[idx];
  if(!r) return;
  const seg = (VIEW.map_segments || []).find(s => s.pair === r.pair);
  const fromPt = r.from || (seg && seg.from);
  const toPt = r.to || (seg && seg.to);
  const dLabel = r.dir==='S' ? '南下 (S)' : r.dir==='N' ? '北上 (N)' : (r.dir||'-');

  document.getElementById('modalTitle').textContent = `${r.hw_label} ${dLabel}｜${r.label || r.pair}`;
  document.getElementById('modalCode').textContent = `門架代碼：${r.pair}`;
  document.getElementById('modalStatsText').innerHTML =
    `<span>平均車速：<b>${r.avg_speed} km/h</b></span>` +
    `<span>壅塞比例：<b>${r.cong_pct}%</b></span>` +
    `<span>總通行量：<b>${fmt(r.traffic)}</b></span>`;

  const gLink = document.getElementById('modalGmapsLink');
  if(fromPt && toPt){
    gLink.href = `https://www.google.com/maps/dir/${fromPt[0]},${fromPt[1]}/${toPt[0]},${toPt[1]}`;
    gLink.style.display = 'inline-block';
  } else {
    gLink.style.display = 'none';
  }

  document.getElementById('gantryModal').classList.add('open');

  if(!modalMap){
    modalMap = L.map('modalMap').setView([25.00, 121.35], 11);
    L.tileLayer('https://wmts.nlsc.gov.tw/wmts/EMAP/default/GoogleMapsCompatible/{z}/{y}/{x}', {
      maxZoom: 18, attribution: '&copy; 國土測繪中心 NLSC'
    }).addTo(modalMap);
    modalLayer = L.layerGroup().addTo(modalMap);
  }
  modalLayer.clearLayers();
  setTimeout(()=>{
    modalMap.invalidateSize();
    if(fromPt && toPt){
      const color = r.avg_speed >= 80 ? '#16a34a' : r.avg_speed >= 60 ? '#eab308' : r.avg_speed >= 40 ? '#f97316' : '#dc2626';
      L.polyline([fromPt, toPt], { color, weight: 8, opacity: 0.92 }).addTo(modalLayer);
      const startIcon = L.divIcon({ className:'', html:'<div class="gantry-pin" style="background:#16a34a;">起</div>', iconSize:[24,24], iconAnchor:[12,12] });
      const endIcon = L.divIcon({ className:'', html:'<div class="gantry-pin" style="background:#dc2626;">迄</div>', iconSize:[24,24], iconAnchor:[12,12] });
      L.marker(fromPt, { icon: startIcon }).addTo(modalLayer).bindPopup(`起點門架<br>${fromPt[0].toFixed(5)}, ${fromPt[1].toFixed(5)}`);
      L.marker(toPt, { icon: endIcon }).addTo(modalLayer).bindPopup(`終點門架<br>${toPt[0].toFixed(5)}, ${toPt[1].toFixed(5)}`);
      modalMap.fitBounds([fromPt, toPt], { padding: [55, 55], maxZoom: 14 });
    }
  }, 60);
}

function closeGantryModal(){
  document.getElementById('gantryModal').classList.remove('open');
}

document.addEventListener('keydown', (e)=>{ if(e.key==='Escape') closeGantryModal(); });

function renderAll(){VIEW=computeView();renderKPIs();renderMap();renderDaily();renderHourly();renderVehicles();renderHeatmap();renderPairs();}
initDateControls();
renderAll();
</script>
</body>
</html>
"""


def main() -> int:
    data_dir = Path("data")
    payload = build_payload(data_dir)
    out_path = data_dir / "dashboard.html"
    out_path.write_text(
        HTML_TEMPLATE.replace("__PAYLOAD__", json.dumps(payload, ensure_ascii=False)),
        encoding="utf-8",
    )
    print(f"[OK] Generated {out_path} ({out_path.stat().st_size / 1024:.1f} KB) | {payload['meta']['date_count']} days")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
