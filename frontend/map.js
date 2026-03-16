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
 * @param {string} labelText - 마커 위에 표시할 텍스트
 */
function makeSensorStyle(status, labelText) {
  const color = STATUS_COLOR[status] || STATUS_COLOR.default;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="28" height="36" viewBox="0 0 28 36">
    <path d="M14 0C6.268 0 0 6.268 0 14c0 9.333 14 22 14 22S28 23.333 28 14C28 6.268 21.732 0 14 0z"
          fill="${color}" stroke="#fff" stroke-width="2"/>
    <circle cx="14" cy="14" r="5" fill="#fff" opacity="0.9"/>
  </svg>`;

  return new ol.style.Style({
    image: new ol.style.Icon({
      src:    "data:image/svg+xml;base64," + btoa(svg),
      anchor: [0.5, 1.0],  // 핀 끝이 좌표에 위치
      scale:  1.0,
    }),
    text: new ol.style.Text({
      text:         labelText,
      offsetY:      -44,
      font:         "bold 12px Malgun Gothic, sans-serif",
      fill:         new ol.style.Fill({ color: "#fff" }),
      stroke:       new ol.style.Stroke({ color: "#000", width: 2 }),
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
  const color  = escapeHtml(STATUS_COLOR[p.environment_status] || "#000");
  return `
    <div style="line-height:1.6;min-width:140px">
      <strong>${escapeHtml(p.sensor_id)}</strong><br/>
      생장 지수: <strong>${gi}</strong><br/>
      환경 상태: <strong style="color:${color}">${status}</strong><br/>
      기온: ${p.temperature != null ? Number(p.temperature).toFixed(1) + " °C" : "—"}<br/>
      토양 수분: ${p.soil_moisture != null ? Number(p.soil_moisture).toFixed(1) + " %" : "—"}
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
  list.innerHTML = features.map(f => {
    const p    = f.properties;
    const sid  = escapeHtml(p.sensor_id);
    const stat = escapeHtml(p.environment_status || "");
    const gi   = p.growth_index != null ? Number(p.growth_index).toFixed(1) : "—";
    return `
      <div class="sensor-card" id="card-${sid}" data-sensor-id="${sid}">
        <h3>${sid}</h3>
        <div class="meta">
          <span>기온: ${fmt(p.temperature, " °C")}</span>
          <span>토양: ${fmt(p.soil_moisture, " %")}</span>
          <span>습도: ${fmt(p.humidity, " %")}</span>
          <span>광도: ${fmt(p.light, " lux", 0)}</span>
        </div>
        ${stat ? `<span class="status-badge badge-${stat}">${stat} · GI ${gi}</span>` : ""}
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
 * 현재 지도 중심 좌표를 포함한 VWorld 3D 지도 URL 반환.
 * VWorld 디지털트윈국토(3D) 포털: https://map.vworld.kr
 */
function getVWorld3DUrl() {
  const view   = olMap.getView();
  const center = ol.proj.toLonLat(view.getCenter());
  const lon    = center[0].toFixed(6);
  const lat    = center[1].toFixed(6);
  const zoom   = Math.round(view.getZoom());
  // VWorld 3D 포털에 중심 좌표 및 줌 레벨 전달
  return `https://map.vworld.kr/map/vworldMap.do?apiKey=${VWORLD_API_KEY}&lon=${lon}&lat=${lat}&zoom=${zoom}`;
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
