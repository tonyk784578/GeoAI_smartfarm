/**
 * charts.js — 차트 렌더링 및 생장 분석 요약
 *
 * 역할:
 *  1. GET /charts/{sensor_id}?chart_type=... API에서 Plotly 스펙을 가져옴
 *  2. Plotly.newPlot() 으로 #charts-container에 차트 렌더링
 *  3. GET /growth-analysis 로 생장 지수 요약을 가져와 표시
 *  4. 차트 탭 버튼 클릭 처리
 *
 * 의존성:
 *  - Plotly.js (index.html에서 CDN으로 로드)
 *  - map.js 에서 정의된 API_BASE, activeSensorId 전역 변수 참조
 *    (map.js가 먼저 로드되어야 합니다)
 */

"use strict";

// DOM 요소 참조
const CHART_CONTAINER = document.getElementById("charts-container");
const TAB_BAR         = document.getElementById("chart-tabs");
const GROWTH_SUMMARY  = document.getElementById("growth-summary");
const RANGE_BAR       = document.getElementById("range-bar");
const CUSTOM_RANGE    = document.getElementById("custom-range");

// 환경 상태별 색상 (map.js의 STATUS_COLOR와 동기화)
const STATUS_LABEL_COLOR = {
  Good:   "#16A34A",
  Normal: "#D97706",
  Stress: "#DC2626",
};

// ─────────────────────────────────────────────────────────────────────────────
// 조회 기간 상태 관리
// ─────────────────────────────────────────────────────────────────────────────

/**
 * 현재 선택된 조회 기간.
 *  - type='hours'  : hours 기준 상대 조회 (예: 최근 24시간)
 *  - type='custom' : 절대 시각 범위 조회 (start/end ISO 문자열)
 */
let currentRange = { type: "hours", hours: 24 };

/**
 * currentRange 상태를 API 쿼리 파라미터 문자열로 변환합니다.
 * 예) "hours=24"  또는  "start=2026-03-02T00%3A00&end=2026-03-09T23%3A59"
 * @returns {string}
 */
function buildRangeParams() {
  if (currentRange.type === "custom") {
    const parts = [];
    if (currentRange.start) parts.push(`start=${encodeURIComponent(currentRange.start)}`);
    if (currentRange.end)   parts.push(`end=${encodeURIComponent(currentRange.end)}`);
    return parts.join("&");
  }
  return `hours=${currentRange.hours}`;
}

// ── 기간 버튼 이벤트 ──────────────────────────────────────────────────────

RANGE_BAR.addEventListener("click", (e) => {
  const btn = e.target.closest(".range-btn");
  if (!btn) return;

  // 모든 버튼 비활성화 후 클릭된 버튼 활성화
  RANGE_BAR.querySelectorAll(".range-btn").forEach(b => b.classList.remove("active"));
  btn.classList.add("active");

  if (btn.dataset.custom) {
    // 직접 설정: 날짜 입력 영역 표시, currentRange는 조회 버튼 클릭 시 갱신
    CUSTOM_RANGE.style.display = "flex";
  } else {
    // 프리셋 선택: 날짜 입력 숨김 + 즉시 조회
    CUSTOM_RANGE.style.display = "none";
    currentRange = { type: "hours", hours: Number(btn.dataset.hours) };
    if (activeSensorId) {
      const activeTab = TAB_BAR.querySelector(".tab-btn.active");
      if (activeTab) loadChart(activeSensorId, activeTab.dataset.chart);
      loadGrowthSummary(activeSensorId);
    }
  }
});

// ── 직접 설정 '조회' 버튼 ─────────────────────────────────────────────────

document.getElementById("apply-range").addEventListener("click", () => {
  const startVal = document.getElementById("range-start").value;
  const endVal   = document.getElementById("range-end").value;

  if (!startVal || !endVal) {
    alert("시작 시각과 종료 시각을 모두 입력해주세요.");
    return;
  }
  if (startVal >= endVal) {
    alert("시작 시각이 종료 시각보다 앞이어야 합니다.");
    return;
  }

  // datetime-local 값(로컬 시각)을 ISO 형식으로 그대로 사용
  currentRange = { type: "custom", start: startVal, end: endVal };

  if (activeSensorId) {
    const activeTab = TAB_BAR.querySelector(".tab-btn.active");
    if (activeTab) loadChart(activeSensorId, activeTab.dataset.chart);
    loadGrowthSummary(activeSensorId);
  }
});


// ─────────────────────────────────────────────────────────────────────────────
// 생장 분석 요약 카드
// ─────────────────────────────────────────────────────────────────────────────

/**
 * GET /growth-analysis?sensor_id=... 에서 분석 결과를 가져와
 * 상세 패널 상단의 요약 카드를 업데이트합니다.
 *
 * @param {string} sensorId - 분석할 센서 ID
 */
async function loadGrowthSummary(sensorId) {
  GROWTH_SUMMARY.style.display = "none";  // 로드 중에는 숨김

  try {
    const res = await fetch(
      `${API_BASE}/growth-analysis?sensor_id=${encodeURIComponent(sensorId)}&${buildRangeParams()}`
    );
    if (!res.ok) return;

    const data   = await res.json();
    const sensor = data.results?.find(r => r.sensor_id === sensorId);
    if (!sensor) return;

    // 생장 지수 표시
    const giVal = sensor.growth_index != null
      ? Number(sensor.growth_index).toFixed(1)
      : "—";
    document.getElementById("gi-value").textContent = giVal;

    // 환경 상태 표시 (색상 포함)
    const statusEl   = document.getElementById("gi-status");
    statusEl.textContent = sensor.environment_status || "—";
    statusEl.style.color = STATUS_LABEL_COLOR[sensor.environment_status] || "inherit";

    // 이상치 건수 표시
    document.getElementById("gi-anomalies").textContent =
      `${sensor.anomaly_count} / ${sensor.total_readings} 건`;

    GROWTH_SUMMARY.style.display = "block";

  } catch (err) {
    // 생장 분석 실패는 치명적이지 않으므로 조용히 무시
    console.warn("생장 분석 요약 로드 실패:", err.message);
  }
}


// ─────────────────────────────────────────────────────────────────────────────
// 차트 로드 및 렌더링
// ─────────────────────────────────────────────────────────────────────────────

/**
 * API에서 Plotly 차트 스펙을 가져와 #charts-container에 렌더링합니다.
 *
 * @param {string} sensorId  - 센서 ID
 * @param {string} chartType - 탭 버튼의 data-chart 값
 *   형식: "multi" | "growth" | "daily" | "weekly" | "trend&channel=soil_moisture"
 */
async function loadChart(sensorId, chartType) {
  // 로딩 스피너 표시
  CHART_CONTAINER.innerHTML = '<div class="spinner">차트 로딩 중...</div>';

  // chartType은 "trend&channel=temperature" 형태일 수 있으므로 분리
  const [type, ...extras] = chartType.split("&");
  const extraParams = extras.join("&");

  // API URL 조립 (차트 타입 + 채널 파라미터 + 조회 기간)
  let url = `${API_BASE}/charts/${encodeURIComponent(sensorId)}?chart_type=${type}`;
  if (extraParams) url += `&${extraParams}`;
  url += `&${buildRangeParams()}`;

  try {
    const res = await fetch(url);

    if (!res.ok) {
      // 에러 응답 본문에서 detail 메시지 추출
      const errBody = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(errBody.detail || `HTTP ${res.status}`);
    }

    const figure = await res.json();
    renderChart(figure);

  } catch (err) {
    // [보안] err.message는 서버 detail(sensor_id 포함)을 담을 수 있으므로 반드시 이스케이프
    CHART_CONTAINER.innerHTML = `
      <div class="spinner" style="color:#EF4444; flex-direction:column; gap:0.5rem">
        <span>⚠️ 차트 로드 실패</span>
        <small style="color:#94A3B8">${escapeHtml(err.message)}</small>
      </div>`;
  }
}

/**
 * Plotly 차트를 #charts-container에 렌더링합니다.
 * @param {object} figure - FastAPI /charts/ 엔드포인트가 반환한 {data, layout} 객체
 */
function renderChart(figure) {
  // 차트를 담을 div 삽입
  CHART_CONTAINER.innerHTML =
    '<div id="plotly-chart" style="width:100%; height:340px;"></div>';

  const el = document.getElementById("plotly-chart");

  // 기본 레이아웃 옵션 (API 응답의 layout과 병합)
  const layout = Object.assign(
    {
      margin:          { l: 50, r: 30, t: 45, b: 55 },
      autosize:        true,
      plot_bgcolor:    "#F9FAFB",
      paper_bgcolor:   "#FFFFFF",
      font:            { family: "'Segoe UI', 'Malgun Gothic', sans-serif", size: 11 },
    },
    figure.layout || {}
  );

  Plotly.newPlot(el, figure.data || [], layout, {
    responsive:     true,    // 컨테이너 크기에 맞게 자동 조정
    displayModeBar: false,   // Plotly 툴바 숨김 (깔끔한 UI)
  });
}


// ─────────────────────────────────────────────────────────────────────────────
// 차트 탭 전환
// ─────────────────────────────────────────────────────────────────────────────

/**
 * 탭 바에서 버튼을 클릭하면 해당 차트를 로드합니다.
 * 이벤트 위임 방식: 탭 바 전체에 이벤트 리스너 1개만 등록합니다.
 */
TAB_BAR.addEventListener("click", (e) => {
  const btn = e.target.closest(".tab-btn");
  if (!btn) return;

  // 클릭된 탭 활성화 (active 클래스 전환)
  TAB_BAR.querySelectorAll(".tab-btn").forEach(b => b.classList.remove("active"));
  btn.classList.add("active");

  // 현재 선택된 센서의 차트를 해당 탭으로 로드
  const chartType = btn.dataset.chart;
  if (activeSensorId) {
    loadChart(activeSensorId, chartType);
  }
});


// ─────────────────────────────────────────────────────────────────────────────
// 개발용 헬퍼 함수 (브라우저 콘솔에서 호출 가능)
// ─────────────────────────────────────────────────────────────────────────────

// [보안] 개발용 데이터 시딩 함수 활성화 여부.
// 프로덕션 배포 시 false로 변경하거나 이 블록 전체를 제거하세요.
// 이 함수가 활성화되어 있으면 누구든 브라우저 콘솔에서 DB에 데이터를 삽입할 수 있습니다.
const DEV_SEED_ENABLED = true;  // ← 프로덕션에서는 false로 변경

/**
 * 테스트용 합성 센서 데이터를 생성하여 서버로 전송합니다.
 * 실제 IoT 장치 없이 대시보드를 테스트할 때 사용합니다.
 *
 * 사용법 (브라우저 콘솔에서):
 *   await seedDemoData("sensor_01", 60)  // sensor_01에 60분 분량 데이터 생성
 *
 * @param {string} sensorId - 데이터를 생성할 센서 ID
 * @param {number} count    - 생성할 측정값 건수 (기본: 20건, 1건 = 1분 간격)
 */
window.seedDemoData = async function(sensorId, count = 20) {
  // [보안] 프로덕션 환경에서 호출 시 차단
  if (!DEV_SEED_ENABLED) {
    console.warn("[seedDemoData] 프로덕션 환경에서는 비활성화되어 있습니다.");
    return null;
  }
  const now      = Date.now();
  const readings = [];

  for (let i = count - 1; i >= 0; i--) {
    // 과거 시각부터 현재 방향으로 1분 간격 타임스탬프 생성
    const ts = new Date(now - i * 60_000);

    readings.push({
      sensor_id:     sensorId,
      timestamp:     ts.toISOString().slice(0, 19),  // "2026-03-15T10:20:00"
      soil_moisture: +(30 + 20 * Math.random()).toFixed(1),
      temperature:   +(18 + 10 * Math.random()).toFixed(1),
      humidity:      +(50 + 20 * Math.random()).toFixed(1),
      light:         +(100 + 400 * Math.random()).toFixed(0),
    });
  }

  const res = await fetch(`${API_BASE}/sensor-data/batch`, {
    method:  "POST",
    headers: { "Content-Type": "application/json" },
    body:    JSON.stringify(readings),
  });

  const result = await res.json();
  console.log(`[seedDemoData] ${sensorId}에 ${result.accepted}건 저장 완료.`, result);

  // 저장 후 지도 데이터 즉시 갱신
  await loadSensors();
  return result;
};
