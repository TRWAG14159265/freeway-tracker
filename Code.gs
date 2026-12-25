/**
 * 北台灣國道特定路段車速追蹤（基隆、新北、台北、宜蘭、桃園、新竹）— Google Apps Script
 *
 * 資料來源（高公局交通資料庫，免金鑰 XML）：
 * - 靜態路段表：https://tisvcloud.freeway.gov.tw/history/motc20/Section.xml
 * - 即時路況表：https://tisvcloud.freeway.gov.tw/history/motc20/LiveTraffic.xml
 *
 * 涵蓋路線（可自行在 CONFIG.FILTER_CONFIG 微調）：
 * - 國道1號（基隆端 ↔ 新竹/頭份）及 汐五高架 / 五楊高架
 * - 國道2號（桃園機場 ↔ 鶯歌系統）
 * - 國道3號（基金 ↔ 新竹/寶山）及 國道3甲
 * - 國道5號（南港系統 ↔ 蘇澳，含雪隧）
 *
 * 快速啟用：
 * 1. 到 https://script.google.com/ 開一個「新專案」（建議與台電專案分開），貼上本程式碼並儲存。
 * 2. 先執行 `testFreewayEndpoints` 確認 Google Apps Script 能順利讀取 HTTP 200。
 * 3. 再執行 `listMatchedSections` 查看抓到的路段名稱與 ID（可依需要縮小到特定交流道）。
 * 4. 執行 `collectFreewaySpeed` 驗證 Google Drive「國道北區車速追蹤/YYYY-MM/YYYY-MM-DD.csv」。
 * 5. 最後執行 `setupFreewayTriggers` 建立每 10 分鐘自動排程（電腦關機照跑）。
 */

const CONFIG = {
  ROOT_FOLDER_NAME: '國道北區車速追蹤',
  TIMEZONE: 'Asia/Taipei',
  SECTION_URL: 'https://tisvcloud.freeway.gov.tw/history/motc20/Section.xml',
  LIVE_URL: 'https://tisvcloud.freeway.gov.tw/history/motc20/LiveTraffic.xml',
  UTF8_BOM: '\uFEFF',
  // 要追蹤的國道路名（符合以下任一條件，且起迄關鍵字命中即納入）
  TARGET_ROADS: ['國道1號', '國道1號汐五高架', '國道1號五楊高架', '國道2號', '國道3號', '國道3甲', '國道5號'],
  // 基隆、新北、台北、宜蘭、桃園、新竹 常見交流道／路段關鍵字
  NORTH_KEYWORDS: [
    // 基隆
    '基隆', '八堵', '大華', '瑪東', '基金', '暖暖', '七堵', '五堵',
    // 台北 / 新北
    '汐止', '東湖', '內湖', '圓山', '台北', '三重', '五股', '泰山', '林口', '堤頂', '環北', '下塔悠',
    '南港', '木柵', '深坑', '石碇', '坪林', '新店', '安坑', '中和', '土城', '樹林', '三鶯', '鶯歌', '萬芳', '辛亥',
    // 宜蘭
    '頭城', '宜蘭', '羅東', '蘇澳', '雪山', '礁溪',
    // 桃園
    '龜山', '桃園', '南崁', '機場', '大園', '中壢', '內壢', '平鎮', '幼獅', '楊梅', '校前', '大溪', '龍潭', '高原', '八德', '大湳', '青埔', '蘆竹',
    // 新竹
    '湖口', '竹北', '新竹', '科學園區', '寶山', '關西', '竹林', '茄苳', '香山',
  ],
  // 進階：若只想追蹤少數特定路段，可將 SectionID 填入此陣列（非空時優先以此為準）
  ONLY_SECTION_IDS: [],
  CACHE_KEY_SECTIONS: 'FW_NORTH_SECTIONS_CACHE_V1',
  // 即時壅塞告警開關（預設關閉；改為 true 即可啟用 Gmail 告警）
  ENABLE_ALERT: false,
  ALERT_CONGESTION_LEVEL: 4,     // 壅塞等級 >= 4（4=壅塞、5=紫爆/重度壅塞）才通知
  ALERT_COOLDOWN_MINUTES: 60,    // 同一輪告警冷卻時間（分鐘），避免每 10 分鐘重複寄信
  ALERT_EMAIL: '',               // 留空則自動寄給目前 Google 帳號
  CACHE_KEY_LAST_ALERT: 'FW_LAST_ALERT_TS_V1',
};

/**
 * 步驟 1 測試：檢查高公局 XML 是否回傳 HTTP 200
 */
function testFreewayEndpoints() {
  [CONFIG.SECTION_URL, CONFIG.LIVE_URL].forEach((url) => {
    const resp = UrlFetchApp.fetch(url, { method: 'get', muteHttpExceptions: true });
    Logger.log('HTTP %s | len=%s | %s', resp.getResponseCode(), resp.getContentText().length, url);
  });
}

/**
 * 步驟 2 測試：列出篩選後的北台灣國道路段（方便挑選自己常走的路段）
 */
function listMatchedSections() {
  const sections = loadSectionMap_(true);
  const ids = Object.keys(sections).sort();
  Logger.log('共篩選出 %s 個北台灣國道路段：', ids.length);
  ids.slice(0, 120).forEach((id) => {
    const s = sections[id];
    Logger.log('%s | %s (%s) | %s | %skm', id, s.roadName, s.direction, s.sectionName, s.lengthKm);
  });
  if (ids.length > 120) {
    Logger.log('... 其餘 %s 筆省略，建議可填入 CONFIG.ONLY_SECTION_IDS 縮小範圍', ids.length - 120);
  }
}

/**
 * 每 10 分鐘執行：抓取即時車速並附加到當日 CSV（UTF-8 with BOM）
 */
function collectFreewaySpeed() {
  const sectionMap = loadSectionMap_(false);
  const resp = UrlFetchApp.fetch(CONFIG.LIVE_URL, { method: 'get', muteHttpExceptions: true });
  const code = resp.getResponseCode();
  if (code !== 200) {
    throw new Error(`抓取高公局即時路況失敗（HTTP ${code}）`);
  }

  const xmlText = resp.getContentText('UTF-8');
  const doc = XmlService.parse(xmlText);
  const root = doc.getRootElement();
  const ns = root.getNamespace();

  const updateTimeRaw = getChildText_(root, 'UpdateTime', ns) || '';
  const now = new Date();
  const dateStr = updateTimeRaw.length >= 10 ? updateTimeRaw.slice(0, 10) : Utilities.formatDate(now, CONFIG.TIMEZONE, 'yyyy-MM-dd');
  const timeStr = updateTimeRaw.length >= 16 ? updateTimeRaw.slice(11, 16) : Utilities.formatDate(now, CONFIG.TIMEZONE, 'HH:mm');
  const monthStr = dateStr.slice(0, 7);

  const liveTrafficsEl = getChildByLocalName_(root, 'LiveTraffics');
  const items = liveTrafficsEl ? getChildrenByLocalName_(liveTrafficsEl, 'LiveTraffic') : [];

  const newRows = [];
  const congestedAlerts = [];
  items.forEach((el) => {
    const sid = getChildText_(el, 'SectionID', ns);
    const meta = sectionMap[sid];
    if (!meta) return;

    const speed = getChildText_(el, 'TravelSpeed', ns);
    const travelTime = getChildText_(el, 'TravelTime', ns);
    const congLevel = getChildText_(el, 'CongestionLevel', ns);
    const dataTime = getChildText_(el, 'DataCollectTime', ns) || `${dateStr}T${timeStr}:00`;

    // 過濾無效偵測值（高公局常見 -1 或空白代表暫無資料）
    const speedNum = Number(speed);
    if (speed === '' || isNaN(speedNum) || speedNum < 0) return;

    if (CONFIG.ENABLE_ALERT && Number(congLevel) >= CONFIG.ALERT_CONGESTION_LEVEL) {
      congestedAlerts.push({
        roadName: meta.roadName,
        direction: meta.direction,
        sectionName: meta.sectionName,
        speed: speedNum,
        congLevel: Number(congLevel),
      });
    }

    newRows.push([
      dateStr,
      timeStr,
      sid,
      meta.roadName,
      meta.direction,
      meta.sectionName,
      meta.lengthKm,
      speed,
      travelTime,
      congLevel,
      dataTime,
    ]);
  });

  if (newRows.length === 0) {
    Logger.log('[%s %s] 本次無有效北區路段資料', dateStr, timeStr);
    return;
  }

  const rootFolder = getOrCreateFolder_(DriveApp.getRootFolder(), CONFIG.ROOT_FOLDER_NAME);
  const monthFolder = getOrCreateFolder_(rootFolder, monthStr);
  const filename = `${dateStr}.csv`;
  const existing = findFileByName_(monthFolder, filename);

  const header = 'date,time,section_id,road_name,direction,section_name,length_km,speed_kmh,travel_time_sec,congestion_level,data_time';
  const linesToAppend = newRows.map((row) => row.map(csvEscape_).join(',')).join('\r\n');

  if (existing) {
    const current = existing.getBlob().getDataAsString('UTF-8');
    // 簡易防重複：若已包含相同 HH:mm 則略過
    if (current.includes(`\n${dateStr},${timeStr},`) || current.includes(`\r\n${dateStr},${timeStr},`)) {
      Logger.log('[%s %s] 此時段已記錄過，略過重複寫入', dateStr, timeStr);
      return;
    }
    existing.setContent(current.replace(/\s*$/, '') + '\r\n' + linesToAppend + '\r\n');
  } else {
    monthFolder.createFile(filename, CONFIG.UTF8_BOM + header + '\r\n' + linesToAppend + '\r\n', MimeType.CSV);
  }

  Logger.log('[%s %s] 已記錄 %s 個路段車速至 %s/%s', dateStr, timeStr, newRows.length, monthStr, filename);

  // 若開啟告警開關且有壅塞路段，依冷卻時間寄送 Gmail 提醒
  if (CONFIG.ENABLE_ALERT && congestedAlerts.length > 0) {
    maybeSendCongestionAlert_(dateStr, timeStr, congestedAlerts);
  }
}

function maybeSendCongestionAlert_(dateStr, timeStr, alerts) {
  const props = PropertiesService.getScriptProperties();
  const lastTs = Number(props.getProperty(CONFIG.CACHE_KEY_LAST_ALERT) || 0);
  const cooldownMs = CONFIG.ALERT_COOLDOWN_MINUTES * 60 * 1000;
  if (Date.now() - lastTs < cooldownMs) {
    Logger.log('告警冷卻中（距上次未滿 %s 分鐘），略過寄信', CONFIG.ALERT_COOLDOWN_MINUTES);
    return;
  }

  const sorted = alerts.sort((a, b) => b.congLevel - a.congLevel || a.speed - b.speed);
  const lines = sorted.slice(0, 30).map(
    (a) => `- [${a.roadName} ${a.direction}] ${a.sectionName}：${a.speed} km/h（壅塞等級 ${a.congLevel}）`
  );
  const recipient = CONFIG.ALERT_EMAIL || Session.getEffectiveUser().getEmail();
  const subject = `🚨 北區國道壅塞提醒（${dateStr} ${timeStr}｜共 ${alerts.length} 路段）`;
  const body = `偵測到 ${alerts.length} 個北台灣國道路段壅塞等級 >= ${CONFIG.ALERT_CONGESTION_LEVEL}：\n\n${lines.join('\n')}\n\n（如需關閉通知，將 Code.gs 中 ENABLE_ALERT 改為 false 即可。）`;
  MailApp.sendEmail(recipient, subject, body);
  props.setProperty(CONFIG.CACHE_KEY_LAST_ALERT, String(Date.now()));
  Logger.log('已寄送壅塞告警至 %s（共 %s 路段）', recipient, alerts.length);
}

/**
 * 建立每 10 分鐘自動排程（會清除舊的同名觸發條件，避免重複）
 */
function setupFreewayTriggers() {
  const handler = 'collectFreewaySpeed';
  ScriptApp.getProjectTriggers().forEach((t) => {
    if (t.getHandlerFunction() === handler) {
      ScriptApp.deleteTrigger(t);
    }
  });
  ScriptApp.newTrigger(handler)
    .timeBased()
    .everyMinutes(10)
    .create();
  Logger.log('已建立排程：%s（每 10 分鐘自動執行一次）', handler);
}

function loadSectionMap_(forceRefresh) {
  const props = PropertiesService.getScriptProperties();
  if (!forceRefresh) {
    const cached = props.getProperty(CONFIG.CACHE_KEY_SECTIONS);
    if (cached) {
      try {
        const obj = JSON.parse(cached);
        if (obj.savedAt && Date.now() - obj.savedAt < 24 * 60 * 60 * 1000 && obj.map) {
          return obj.map;
        }
      } catch (err) {
        // 重新下載靜態路段表
      }
    }
  }

  const resp = UrlFetchApp.fetch(CONFIG.SECTION_URL, { method: 'get', muteHttpExceptions: true });
  if (resp.getResponseCode() !== 200) {
    throw new Error(`抓取靜態路段表失敗（HTTP ${resp.getResponseCode()}）`);
  }

  const doc = XmlService.parse(resp.getContentText('UTF-8'));
  const root = doc.getRootElement();
  const ns = root.getNamespace();
  const sectionsEl = getChildByLocalName_(root, 'Sections');
  const items = sectionsEl ? getChildrenByLocalName_(sectionsEl, 'Section') : [];

  const map = {};
  const onlySet = new Set(CONFIG.ONLY_SECTION_IDS || []);
  items.forEach((el) => {
    const sid = getChildText_(el, 'SectionID', ns);
    const roadName = getChildText_(el, 'RoadName', ns);
    const sectionName = getChildText_(el, 'SectionName', ns);
    const direction = getChildText_(el, 'RoadDirection', ns);
    const lengthKm = getChildText_(el, 'SectionLength', ns);

    if (onlySet.size > 0) {
      if (!onlySet.has(sid)) return;
    } else {
      const roadMatch = CONFIG.TARGET_ROADS.some((r) => roadName.includes(r));
      if (!roadMatch) return;
      const kwMatch = CONFIG.NORTH_KEYWORDS.some((kw) => sectionName.includes(kw));
      if (!kwMatch) return;
    }

    map[sid] = { roadName, sectionName, direction, lengthKm };
  });

  // PropertiesService 單筆值上限 9 KB；僅當精簡後小於 8000 字元才快取
  const serialized = JSON.stringify({ savedAt: Date.now(), map });
  if (serialized.length < 8500) {
    props.setProperty(CONFIG.CACHE_KEY_SECTIONS, serialized);
  }
  return map;
}

function getChildByLocalName_(parent, name) {
  const children = parent.getChildren();
  for (let i = 0; i < children.length; i++) {
    if (children[i].getName() === name) return children[i];
  }
  return null;
}

function getChildrenByLocalName_(parent, name) {
  return parent.getChildren().filter((c) => c.getName() === name);
}

function getChildText_(parent, name, ns) {
  const el = parent.getChild(name, ns) || getChildByLocalName_(parent, name);
  return el ? el.getText().trim() : '';
}

function getOrCreateFolder_(parentFolder, name) {
  const iter = parentFolder.getFoldersByName(name);
  return iter.hasNext() ? iter.next() : parentFolder.createFolder(name);
}

function findFileByName_(folder, name) {
  const iter = folder.getFilesByName(name);
  return iter.hasNext() ? iter.next() : null;
}

function csvEscape_(value) {
  const s = value === null || value === undefined ? '' : String(value);
  if (/[",\r\n]/.test(s)) {
    return '"' + s.replace(/"/g, '""') + '"';
  }
  return s;
}
