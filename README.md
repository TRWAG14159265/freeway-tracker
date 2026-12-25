# 北台灣國道車速分析儀表板（TDCS M05A）

涵蓋 **基隆、新北、台北、宜蘭、桃園、新竹** 國道 1 號（含汐五／五楊高架）、國道 3 號（含 3 甲）、國道 5 號（含雪隧），收錄 **2026 年 358 天**（約 **9,382 萬筆** 5 分鐘紀錄）彙整之互動分析儀表板。

## 主要功能
- **時間區間篩選**：自訂起迄日期、`近 7/30/90 天`、`上半年／下半年` 或單一月份
- **NLSC 台灣電子地圖**：依平均車速著色，支援 **`全部方向`／`南下 (S)`／`北上 (N)`**（雙向顯示時自動微幅分離）
- **24 小時平均車速曲線**：平日 vs. 假日對照，支援切換國道與方向
- **星期 × 時段壅塞比例熱力圖**：支援依國道與南下／北上篩選
- **最易塞車門架區間 Top 15**：點擊任一列跳出 **浮動放大地圖（Modal）**，標示起終點門架並附 Google 地圖連結

## 資料來源
- [交通部高速公路局交通資料庫（TISVCLOUD）](https://tisvcloud.freeway.gov.tw/) — `TDCS/M05A`、`ETag.xml`、`Section.xml`、`LiveTraffic.xml`
- 圖資：國土測繪中心 NLSC 通用電子地圖（免 API Key）

## 本機重跑
```bash
pip install -r requirements.txt
python fetch_etag_meta.py
python fetch_m05a.py --days 30 --sleep 10
python build_dashboard.py
```
