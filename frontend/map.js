/**
 * map.js — OpenLayers 기반 VWorld 지도 + 센서 마커 관리
 *
 * 구성:
 *  - 2D 지도: OpenLayers + VWorld WMTS 타일 (일반/위성/위성+레이블)
 *  - 3D 지도: VWorld 3D 서비스 (iframe 오버레이 또는 새 탭)
 *  - 센서 마커: OL 벡터 레이어 + 커스텀 SVG 스타일
 *  - 농장 경계: OL 벡터 레이어 + 폴리곤 스타일
 *  - 자동 갱신: 30초 주기
 */

"use strict";

// ─────────────────────────────────────────────────────────────────────────────
// 설정 상수
// ─────────────────────────────────────────────────────────────────────────────

const API_BASE            = "";
const MAP_CENTER_LONLAT   = [126.528855, 33.504257]; // 제주도 [경도, 위도]
const MAP_ZOOM            = 14;
const REFRESH_INTERVAL_MS = 30_000;
const VWORLD_API_KEY      = "18D8C6D9-59FC-3CE6-931D-6027A8452634";

const STATUS_COLOR = {
  Good:    "#16A34A",
  Normal:  "#D97706",
  Stress:  "#DC2626",
  default: "#6B7280",
};

const STATUS_PALETTE = {
  Good:    { main: "#16A34A", light: "#4ADE80", dark: "#14532D" },
  Normal:  { main: "#D97706", light: "#FCD34D", dark: "#92400E" },
  Stress:  { main: "#DC2626", light: "#F87171", dark: "#991B1B" },
  default: { main: "#6B7280", light: "#9CA3AF", dark: "#374151" },
};


// ─────────────────────────────────────────────────────────────────────────────
// [보안] HTML 이스케이프 (XSS 방지)
// ─────────────────────────────────────────────────────────────────────────────

function escapeHtml(v) {
  if (v == null) return "";
  return String(v)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;")
    .replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#x27;");
}


// ─────────────────────────────────────────────────────────────────────────────
// VWorld WMTS 타일 소스 생성
// ─────────────────────────────────────────────────────────────────────────────

/**
 * VWorld WMTS 레이어 소스를 생성합니다.
 * @param {"Base"|"Satellite"|"Hybrid"} layerName
 * @param {"png"|"jpeg"} ext
 */
function makeVWorldSource(layerName, ext = "png") {
  return new ol.source.XYZ({
    // VWorld WMTS URL: {z}/{y}/{x} 순서 (OL의 {y}는 y=0 at top, VWorld와 동일)
    url: `https://api.vworld.kr/req/wmts/1.0.0/${VWORLD_API_KEY}/${layerName}/{z}/{y}/{x}.${ext}`,
    attributions: '© <a href="https://www.vworld.kr" target="_blank">VWorld</a> (국토지리정보원)',
    maxZoom: 19,
    minZoom: 6,
  });
}


// ─────────────────────────────────────────────────────────────────────────────
// OpenLayers 지도 초기화
// ─────────────────────────────────────────────────────────────────────────────

// 배경 레이어 3종 정의
const layerBase       = new ol.layer.Tile({ source: makeVWorldSource("Base"),      visible: true  });
const layerSatellite  = new ol.layer.Tile({ source: makeVWorldSource("Satellite", "jpeg"), visible: false });
const layerHybrid     = new ol.layer.Tile({ source: makeVWorldSource("Hybrid"),    visible: false });

// 센서 마커 벡터 레이어
const sensorSource = new ol.source.Vector();
const sensorLayer  = new ol.layer.Vector({ source: sensorSource });

// 농장 경계 벡터 레이어
const farmSource = new ol.source.Vector();
const farmLayer  = new ol.layer.Vector({ source: farmSource });

const olMap = new ol.Map({
  target: "map",
  layers: [layerBase, layerSatellite, layerHybrid, farmLayer, sensorLayer],
  view: new ol.View({
    center:     ol.proj.fromLonLat(MAP_CENTER_LONLAT),
    zoom:       MAP_ZOOM,
    minZoom:    6,
    maxZoom:    19,
    projection: "EPSG:3857",
  }),
  controls: ol.control.defaults.defaults({ attribution: true, zoom: true }),
});

// sensor_id → ol.Feature 매핑 (selectSensor에서 사용)
window.sensorFeatures = {};
let activeSensorId = null;


// ─────────────────────────────────────────────────────────────────────────────
// 레이어 선택 버튼 (일반 / 위성 / 위성+레이블)
// ─────────────────────────────────────────────────────────────────────────────

document.getElementById("layer-control").addEventListener("click", (e) => {
  const btn = e.target.closest(".layer-btn");
  if (!btn) return;

  // 버튼 active 상태 전환
  document.querySelectorAll(".layer-btn").forEach(b => b.classList.remove("active"));
  btn.classList.add("active");

  const selected = btn.dataset.layer;
  layerBase.setVisible(selected === "Base");
  layerSatellite.setVisible(selected === "Satellite" || selected === "Hybrid");
  layerHybrid.setVisible(selected === "Hybrid");
});


// ─────────────────────────────────────────────────────────────────────────────
// 마커 SVG 스타일 생성
// ─────────────────────────────────────────────────────────────────────────────

/**
 * 환경 상태에 따른 SVG 핀 마커 스타일을 반환합니다.
 * @param {string} status - "Good" | "Normal" | "Stress"
 * @param {string} labelText - 마커 레이블 텍스트 (sensor_id)
 */
function makeSensorStyle(status, labelText) {
  const c = STATUS_PALETTE[status] || STATUS_PALETTE.default;

  // 센서 ID만 추출 (첫 줄 = sensor_id, 두 번째 줄 = GI 정보)
  const sensorId = labelText.split("\n")[0];

  // 모던 그라디언트 핀 마커
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="44" height="58" viewBox="0 0 44 58">
    <defs>
      <linearGradient id="pinGrad" x1="30%" y1="0%" x2="70%" y2="100%">
        <stop offset="0%" stop-color="${c.light}"/>
        <stop offset="100%" stop-color="${c.main}"/>
      </linearGradient>
      <filter id="pinShadow" x="-40%" y="-20%" width="180%" height="160%">
        <feGaussianBlur in="SourceAlpha" stdDeviation="2.5"/>
        <feOffset dx="0" dy="3"/>
        <feComponentTransfer>
          <feFuncA type="linear" slope="0.35"/>
        </feComponentTransfer>
        <feMerge><feMergeNode/><feMergeNode in="SourceGraphic"/></feMerge>
      </filter>
    </defs>
    <!-- 핀 외곽 (그림자) -->
    <path d="M22 3C12.059 3 4 11.059 4 21c0 13.5 18 34 18 34S40 34.5 40 21C40 11.059 31.941 3 22 3z"
          fill="url(#pinGrad)" filter="url(#pinShadow)"/>
    <!-- 흰색 외곽 링 -->
    <circle cx="22" cy="21" r="11" fill="white" opacity="0.95"/>
    <!-- 내부 컬러 원 -->
    <circle cx="22" cy="21" r="7.5" fill="${c.main}"/>
    <!-- 내부 아이콘 (작은 잎 모양) -->
    <path d="M22 15 C19 17 17 20 18.5 23 C20 25 24 24.5 25.5 22 C27 19.5 25 16 22 15 Z"
          fill="white" opacity="0.9"/>
    <line x1="22" y1="22" x2="22" y2="25.5" stroke="white" stroke-width="1.2" stroke-linecap="round" opacity="0.7"/>
    <!-- 하이라이트 -->
    <ellipse cx="19.5" cy="17.5" rx="2.2" ry="1.3" fill="white" opacity="0.4"/>
  </svg>`;

  return new ol.style.Style({
    image: new ol.style.Icon({
      src:    "data:image/svg+xml," + encodeURIComponent(svg),
      anchor: [0.5, 1.0],
      scale:  1.0,
    }),
    text: new ol.style.Text({
      text:         sensorId,
      offsetY:      -68,
      font:         "bold 11px 'Segoe UI', Malgun Gothic, sans-serif",
      fill:         new ol.style.Fill({ color: "#fff" }),
      stroke:       new ol.style.Stroke({ color: c.dark, width: 3 }),
      padding:      [3, 6, 3, 6],
      backgroundFill:   new ol.style.Fill({ color: c.dark + "CC" }),
      backgroundStroke: new ol.style.Stroke({ color: c.main, width: 1 }),
      textBaseline: "bottom",
    }),
  });
}

/** 농장 경계 스타일 */
function makeFarmStyle(name) {
  return new ol.style.Style({
    fill:   new ol.style.Fill({ color: "rgba(22, 101, 52, 0.05)" }),
    stroke: new ol.style.Stroke({ color: "#166534", width: 2, lineDash: [6, 4] }),
    text:   new ol.style.Text({
      text:   name || "",
      font:   "bold 13px Malgun Gothic, sans-serif",
      fill:   new ol.style.Fill({ color: "#166534" }),
      stroke: new ol.style.Stroke({ color: "#fff", width: 3 }),
    }),
  });
}


// ─────────────────────────────────────────────────────────────────────────────
// 툴팁 오버레이
// ─────────────────────────────────────────────────────────────────────────────

const tooltipEl = document.createElement("div");
tooltipEl.className = "map-tooltip";
tooltipEl.style.display = "none";

const tooltipOverlay = new ol.Overlay({
  element:     tooltipEl,
  positioning: "bottom-center",
  stopEvent:   false,
  offset:      [0, -8],
});
olMap.addOverlay(tooltipOverlay);

// 마우스 호버 시 툴팁 표시
olMap.on("pointermove", (evt) => {
  const feature = olMap.forEachFeatureAtPixel(evt.pixel, f => f,
    { layerFilter: l => l === sensorLayer }
  );
  if (feature) {
    tooltipOverlay.setPosition(evt.coordinate);
    tooltipEl.innerHTML  = buildTooltipHtml(feature.getProperties());
    tooltipEl.style.display = "block";
    olMap.getTargetElement().style.cursor = "pointer";
  } else {
    tooltipEl.style.display = "none";
    tooltipOverlay.setPosition(undefined);
    olMap.getTargetElement().style.cursor = "";
  }
});

function buildTooltipHtml(p) {
  const gi     = p.growth_index != null ? Number(p.growth_index).toFixed(1) : "—";
  const status = escapeHtml(p.environment_status) || "—";
  const color  = STATUS_COLOR[p.environment_status] || STATUS_COLOR.default;
  const temp   = p.temperature  != null ? Number(p.temperature).toFixed(1)  + " °C" : "—";
  const soil   = p.soil_moisture != null ? Number(p.soil_moisture).toFixed(1) + " %"  : "—";
  const hum    = p.humidity     != null ? Number(p.humidity).toFixed(1)     + " %"  : "—";
  return `
    <div style="min-width:160px">
      <strong>${escapeHtml(p.sensor_id)}</strong>
      <div class="tooltip-divider"></div>
      <div style="display:grid;grid-template-columns:auto 1fr;gap:0.15rem 0.55rem">
        <span style="color:rgba(255,255,255,.5)">생장 지수</span><strong>${gi}</strong>
        <span style="color:rgba(255,255,255,.5)">환경 상태</span><strong style="color:${color}">${status}</strong>
        <span style="color:rgba(255,255,255,.5)">기온</span><span>${temp}</span>
        <span style="color:rgba(255,255,255,.5)">토양</span><span>${soil}</span>
        <span style="color:rgba(255,255,255,.5)">습도</span><span>${hum}</span>
      </div>
    </div>`;
}


// ─────────────────────────────────────────────────────────────────────────────
// 마커 클릭 이벤트
// ─────────────────────────────────────────────────────────────────────────────

olMap.on("singleclick", (evt) => {
  const feature = olMap.forEachFeatureAtPixel(evt.pixel, f => f,
    { layerFilter: l => l === sensorLayer }
  );
  if (feature) selectSensor(feature.get("sensor_id"));
});


// ─────────────────────────────────────────────────────────────────────────────
// 센서 데이터 로드 및 마커 렌더링
// ─────────────────────────────────────────────────────────────────────────────

async function loadSensors() {
  try {
    const res = await fetch(`${API_BASE}/geo/sensors`);
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const geojson = await res.json();

    sensorSource.clear();
    window.sensorFeatures = {};

    geojson.features.forEach(feature => {
      const [lon, lat] = feature.geometry.coordinates;
      const p          = feature.properties;
      const gi         = p.growth_index != null ? Number(p.growth_index).toFixed(1) : "—";

      const olFeature = new ol.Feature({
        geometry: new ol.geom.Point(ol.proj.fromLonLat([lon, lat])),
        // 속성으로 props 저장 (툴팁/클릭에서 사용)
        ...p,
      });
      olFeature.setStyle(makeSensorStyle(p.environment_status, `${p.sensor_id}\nGI: ${gi}`));

      sensorSource.addFeature(olFeature);
      window.sensorFeatures[p.sensor_id] = olFeature;
    });

    updateSidebar(geojson.features);
  } catch (err) {
    console.error("센서 데이터 로드 실패:", err);
  }
}


// ─────────────────────────────────────────────────────────────────────────────
// 농장 경계 로드 및 렌더링
// ─────────────────────────────────────────────────────────────────────────────

async function loadFarms() {
  try {
    const res = await fetch(`${API_BASE}/geo/farms`);
    if (!res.ok) return;
    const geojson = await res.json();

    farmSource.clear();

    geojson.features.forEach(feature => {
      if (feature.geometry.type !== "Polygon") return;
      const coords = feature.geometry.coordinates[0];
      const ring   = coords.map(([lon, lat]) => ol.proj.fromLonLat([lon, lat]));

      const olFeature = new ol.Feature({
        geometry: new ol.geom.Polygon([ring]),
      });
      olFeature.setStyle(makeFarmStyle(feature.properties?.name));
      farmSource.addFeature(olFeature);
    });
  } catch (err) {
    console.warn("농장 경계 로드 실패:", err.message);
  }
}


// ─────────────────────────────────────────────────────────────────────────────
// 사이드바 업데이트
// ─────────────────────────────────────────────────────────────────────────────

function updateSidebar(features) {
  const list  = document.getElementById("sensor-list");
  const count = document.getElementById("sensor-count");
  count.textContent = features.length;

  if (features.length === 0) {
    list.innerHTML = '<div class="spinner">등록된 센서가 없습니다.</div>';
    return;
  }

  const fmt = (v, unit = "", d = 1) => v != null ? `${Number(v).toFixed(d)}${unit}` : "—";

  // [보안] data-sensor-id + 이벤트 위임으로 XSS 방지
  // [보안] environment_status는 클래스명으로 사용되므로 화이트리스트로 검증
  const VALID_STATUSES = new Set(["Good", "Normal", "Stress"]);
  list.innerHTML = features.map(f => {
    const p    = f.properties;
    const sid  = escapeHtml(p.sensor_id);
    const stat = VALID_STATUSES.has(p.environment_status) ? p.environment_status : "default";
    const gi   = p.growth_index != null ? Number(p.growth_index).toFixed(1) : "—";
    return `
      <div class="sensor-card" id="card-${sid}" data-sensor-id="${sid}">
        <div class="card-row1">
          <h3>${sid}</h3>
          <div class="status-dot-card dot-${stat}"></div>
        </div>
        <div class="meta">
          <span>기온 <span class="meta-val">${fmt(p.temperature, " °C")}</span></span>
          <span>토양 <span class="meta-val">${fmt(p.soil_moisture, " %")}</span></span>
          <span>습도 <span class="meta-val">${fmt(p.humidity, " %")}</span></span>
          <span>광도 <span class="meta-val">${fmt(p.light, " lux", 0)}</span></span>
        </div>
        <span class="gi-badge gi-${stat}">GI ${gi} · ${stat}</span>
      </div>`;
  }).join("");

  list.onclick = (e) => {
    const card = e.target.closest(".sensor-card");
    if (card?.dataset.sensorId) selectSensor(card.dataset.sensorId);
  };
}


// ─────────────────────────────────────────────────────────────────────────────
// 센서 선택
// ─────────────────────────────────────────────────────────────────────────────

window.selectSensor = function(sensorId) {
  activeSensorId = sensorId;

  // 사이드바 active 처리
  document.querySelectorAll(".sensor-card").forEach(el => el.classList.remove("active"));
  const card = document.getElementById(`card-${sensorId}`);
  if (card) { card.classList.add("active"); card.scrollIntoView({ block: "nearest", behavior: "smooth" }); }

  // 지도 해당 마커로 이동
  const feature = window.sensorFeatures[sensorId];
  if (feature) {
    const geom = feature.getGeometry();
    olMap.getView().animate({ center: geom.getCoordinates(), zoom: Math.max(olMap.getView().getZoom(), 15), duration: 500 });
  }

  // 우측 패널 열기
  document.getElementById("detail-title").textContent = `📡 ${sensorId}`;
  document.getElementById("detail-panel").classList.add("open");

  // 차트 로드 (charts.js)
  loadGrowthSummary(sensorId);
  document.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
  document.querySelector("[data-chart='multi']")?.classList.add("active");
  loadChart(sensorId, "multi");
};

document.getElementById("close-detail").addEventListener("click", () => {
  document.getElementById("detail-panel").classList.remove("open");
  document.querySelectorAll(".sensor-card").forEach(el => el.classList.remove("active"));
  activeSensorId = null;
});


// ─────────────────────────────────────────────────────────────────────────────
// VWorld 3D 지도 오버레이
// ─────────────────────────────────────────────────────────────────────────────

/**
 * 현재 지도 중심 좌표를 포함한 VWorld 3D 포털 URL 반환.
 * VWorld 포털 지도는 기본값이 3D 모드입니다.
 * 올바른 엔드포인트: /map/maps.do (vworldMap.do 아님)
 */
function getVWorld3DUrl() {
  const view   = olMap.getView();
  const center = ol.proj.toLonLat(view.getCenter());
  const params = new URLSearchParams({
    basemap: "map",
    zoom:    Math.round(view.getZoom()),
    lat:     center[1].toFixed(6),
    lon:     center[0].toFixed(6),
    coord:   "WGS84",
  });
  return `https://map.vworld.kr/map/maps.do?${params.toString()}`;
}

const btn3d = document.getElementById("btn-3d");

// 3D 버튼 클릭 → VWorld 3D 지도를 새 탭으로 열기
btn3d.addEventListener("click", () => {
  window.open(getVWorld3DUrl(), "_blank", "noopener,noreferrer");
});


// ─────────────────────────────────────────────────────────────────────────────
// 초기화 및 자동 갱신
// ─────────────────────────────────────────────────────────────────────────────

loadFarms();
loadSensors();
setInterval(loadSensors, REFRESH_INTERVAL_MS);
