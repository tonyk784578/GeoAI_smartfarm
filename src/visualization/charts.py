"""
SmartFarm GeoAI Platform — 차트 데이터 빌더

센서 DataFrame을 Plotly 호환 JSON 차트 스펙으로 변환합니다.
FastAPI가 이 스펙을 JSON으로 반환하면 프론트엔드의 Plotly.js가 렌더링합니다.

[버그 수정 이력]
  - _line_trace: fillna(None)이 pandas에서 NaN을 제거하지 못하는 문제 수정
    → float NaN을 Python None으로 변환하여 JSON null로 올바르게 직렬화
"""

import logging
import math
from typing import Any

import pandas as pd

logger = logging.getLogger(__name__)

# 채널별 표시 설정 (레이블, 단위, 색상)
CHANNEL_CONFIG: dict[str, dict[str, str]] = {
    "soil_moisture": {"label": "토양 수분",   "unit": "%",   "color": "#3B82F6"},  # 파란색
    "temperature":   {"label": "기온",         "unit": "°C",  "color": "#EF4444"},  # 빨간색
    "humidity":      {"label": "습도",         "unit": "%",   "color": "#10B981"},  # 초록색
    "light":         {"label": "광도",         "unit": "lux", "color": "#F59E0B"},  # 주황색
    "growth_index":  {"label": "생장 지수",   "unit": "",    "color": "#8B5CF6"},  # 보라색
}

# 환경 상태별 색상
STATUS_COLORS = {
    "Good":   "#10B981",  # 양호 - 초록
    "Normal": "#F59E0B",  # 보통 - 주황
    "Stress": "#EF4444",  # 스트레스 - 빨강
}


def _safe_value(v) -> Any:
    """
    float NaN / Infinity를 Python None으로 변환합니다.

    [버그 수정] pandas의 fillna(None)은 숫자 컬럼에서 None을 NaN으로
    다시 변환하므로 JSON 직렬화 시 오류가 납니다.
    tolist() 후 각 값을 명시적으로 None으로 치환해야 합니다.
    """
    if v is None:
        return None
    try:
        if math.isnan(v) or math.isinf(v):
            return None
    except (TypeError, ValueError):
        pass  # 숫자가 아닌 값은 그대로 반환
    return v


def _series_to_json_list(series: pd.Series) -> list:
    """
    pandas Series를 JSON 직렬화 안전한 파이썬 리스트로 변환합니다.
    NaN → None, Infinity → None으로 처리합니다.
    """
    return [_safe_value(v) for v in series.tolist()]


# ─────────────────────────────────────────────────────────────────────────────
# 내부 트레이스 빌더
# ─────────────────────────────────────────────────────────────────────────────

def _line_trace(
    df: pd.DataFrame,
    x_col: str,
    y_col: str,
    name: str,
    color: str,
) -> dict:
    """
    Plotly scatter(line mode) 트레이스 딕셔너리를 생성합니다.

    [버그 수정] NaN 값을 JSON null(None)로 올바르게 변환합니다.
    이전 코드의 fillna(None)은 숫자형 Series에서 효과가 없었습니다.
    """
    # X축: datetime이면 ISO 문자열로 포맷
    if hasattr(df[x_col], "dt"):
        x_values = df[x_col].dt.strftime("%Y-%m-%dT%H:%M:%S").tolist()
    else:
        x_values = df[x_col].tolist()

    # Y축: NaN/Inf → None으로 변환 (JSON null)
    y_raw    = df[y_col].round(2) if pd.api.types.is_numeric_dtype(df[y_col]) else df[y_col]
    y_values = _series_to_json_list(y_raw)

    return {
        "type": "scatter",
        "mode": "lines+markers",
        "name": name,
        "x":    x_values,
        "y":    y_values,
        "line":   {"color": color, "width": 2},
        "marker": {"size": 4},
    }


def _bar_trace(
    df: pd.DataFrame,
    x_col: str,
    y_col: str,
    name: str,
    color: str,
) -> dict:
    """Plotly bar 트레이스 딕셔너리를 생성합니다."""
    y_raw    = df[y_col].round(2) if pd.api.types.is_numeric_dtype(df[y_col]) else df[y_col]
    y_values = _series_to_json_list(y_raw)
    # None은 bar에서 0으로 대체 (bar 차트에 null이 있으면 렌더링 이상)
    y_values = [0 if v is None else v for v in y_values]

    return {
        "type": "bar",
        "name": name,
        "x":    df[x_col].tolist(),
        "y":    y_values,
        "marker": {"color": color},
    }


# ─────────────────────────────────────────────────────────────────────────────
# 공개 차트 빌더
# ─────────────────────────────────────────────────────────────────────────────

def build_sensor_trend_chart(
    df: pd.DataFrame,
    sensor_id: str,
    channel: str = "soil_moisture",
) -> dict[str, Any]:
    """
    단일 센서 채널의 시계열 라인 차트를 생성합니다.

    Args:
        df:        'timestamp'와 채널 컬럼을 포함한 DataFrame
        sensor_id: 차트 제목에 표시할 센서 ID
        channel:   표시할 채널 (soil_moisture/temperature/humidity/light)

    Returns:
        Plotly figure dict {data: [...], layout: {...}}
    """
    if channel not in CHANNEL_CONFIG:
        raise ValueError(f"알 수 없는 채널: '{channel}'. 사용 가능: {list(CHANNEL_CONFIG)}")

    cfg = CHANNEL_CONFIG[channel]
    df  = df.sort_values("timestamp")

    trace = _line_trace(df, "timestamp", channel, cfg["label"], cfg["color"])

    return {
        "data": [trace],
        "layout": {
            "title":  f"{cfg['label']} — 센서 {sensor_id}",
            "xaxis":  {"title": "시간", "type": "date"},
            "yaxis":  {"title": f"{cfg['label']} ({cfg['unit']})"},
            "margin": {"l": 50, "r": 20, "t": 40, "b": 40},
            "plot_bgcolor":  "#F9FAFB",
            "paper_bgcolor": "#FFFFFF",
        },
    }


def build_multi_channel_chart(df: pd.DataFrame, sensor_id: str) -> dict[str, Any]:
    """
    4개 센서 채널을 한 차트에 겹쳐 표시합니다.
    채널마다 스케일이 다르므로 독립적인 Y축을 사용합니다.
    """
    df     = df.sort_values("timestamp")
    traces = []
    y_axes: dict[str, Any] = {}

    channels = ["soil_moisture", "temperature", "humidity", "light"]

    for i, channel in enumerate(channels):
        if channel not in df.columns:
            continue

        cfg     = CHANNEL_CONFIG[channel]
        axis_id = "y" if i == 0 else f"y{i+1}"

        trace = _line_trace(df, "timestamp", channel, cfg["label"], cfg["color"])
        if i > 0:
            trace["yaxis"] = axis_id  # 보조 Y축 지정
        traces.append(trace)

        # Y축 설정
        y_key = "yaxis" if i == 0 else f"yaxis{i+1}"
        y_axes[y_key] = {
            "title":     f"{cfg['label']} ({cfg['unit']})",
            "side":      "left" if i % 2 == 0 else "right",
            "showgrid":  i == 0,  # 첫 번째 Y축만 그리드 표시
        }
        if i > 0:
            y_axes[y_key]["overlaying"] = "y"  # 메인 Y축에 겹침

    return {
        "data": traces,
        "layout": {
            "title":  f"전체 채널 — {sensor_id}",
            "xaxis":  {"title": "시간", "type": "date"},
            **y_axes,
            "legend": {"orientation": "h", "y": -0.25},
            "margin": {"l": 60, "r": 60, "t": 50, "b": 70},
        },
    }


def build_growth_index_chart(df: pd.DataFrame, sensor_id: str) -> dict[str, Any]:
    """
    생장 지수 시계열 차트를 생성합니다.
    Good/Stress 임계값을 점선으로 표시합니다.
    """
    df = df.sort_values("timestamp")

    if "growth_index" not in df.columns:
        return {"data": [], "layout": {"title": "생장 지수 데이터 없음"}}

    cfg   = CHANNEL_CONFIG["growth_index"]
    trace = _line_trace(df, "timestamp", "growth_index", cfg["label"], cfg["color"])

    # 상태 임계값 수평 기준선
    shapes = [
        {
            "type": "line", "x0": 0, "x1": 1, "xref": "paper",
            "y0": 70, "y1": 70,
            "line": {"color": STATUS_COLORS["Good"], "dash": "dot", "width": 1.5},
        },
        {
            "type": "line", "x0": 0, "x1": 1, "xref": "paper",
            "y0": 40, "y1": 40,
            "line": {"color": STATUS_COLORS["Stress"], "dash": "dot", "width": 1.5},
        },
    ]

    return {
        "data": [trace],
        "layout": {
            "title":  f"생장 지수 — 센서 {sensor_id}",
            "xaxis":  {"title": "시간", "type": "date"},
            "yaxis":  {"title": "생장 지수 (0~100)", "range": [0, 100]},
            "shapes": shapes,
            "annotations": [
                {"x": 1.02, "xref": "paper", "y": 70, "yref": "y",
                 "text": "양호", "showarrow": False,
                 "font": {"color": STATUS_COLORS["Good"], "size": 11}},
                {"x": 1.02, "xref": "paper", "y": 40, "yref": "y",
                 "text": "스트레스", "showarrow": False,
                 "font": {"color": STATUS_COLORS["Stress"], "size": 11}},
            ],
        },
    }


def build_daily_averages_chart(df: pd.DataFrame, sensor_id: str) -> dict[str, Any]:
    """
    일별 평균값 막대 차트를 생성합니다.
    """
    df = df.copy()
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df["date"]      = df["timestamp"].dt.date

    # 존재하는 채널만 집계
    available = [c for c in ["soil_moisture", "temperature", "humidity", "light"] if c in df.columns]
    if not available:
        return {"data": [], "layout": {"title": "데이터 없음"}}

    daily = df.groupby("date")[available].mean().reset_index()
    daily["date"] = daily["date"].astype(str)

    traces = []
    for channel in available:
        cfg = CHANNEL_CONFIG[channel]
        traces.append(_bar_trace(daily, "date", channel, cfg["label"], cfg["color"]))

    return {
        "data": traces,
        "layout": {
            "title":   f"일별 평균 — 센서 {sensor_id}",
            "barmode": "group",
            "xaxis":   {"title": "날짜"},
            "yaxis":   {"title": "측정값"},
            "legend":  {"orientation": "h", "y": -0.3},
        },
    }


def build_weekly_summary(df: pd.DataFrame, sensor_id: str) -> dict[str, Any]:
    """
    주별 평균값 막대 차트를 생성합니다 (생장 지수 포함).
    """
    df = df.copy()
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df["week"]      = df["timestamp"].dt.to_period("W").astype(str)

    channels  = ["soil_moisture", "temperature", "humidity", "light", "growth_index"]
    available = [c for c in channels if c in df.columns]

    if not available:
        return {"data": [], "layout": {"title": "데이터 없음"}}

    weekly = df.groupby("week")[available].mean().reset_index()

    traces = []
    for channel in available:
        cfg = CHANNEL_CONFIG[channel]
        traces.append(_bar_trace(weekly, "week", channel, cfg["label"], cfg["color"]))

    return {
        "data": traces,
        "layout": {
            "title":   f"주별 평균 — 센서 {sensor_id}",
            "barmode": "group",
            "xaxis":   {"title": "주차"},
            "yaxis":   {"title": "측정값"},
            "legend":  {"orientation": "h", "y": -0.3},
        },
    }
