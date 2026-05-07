"""
SmartFarm GeoAI Platform — FastAPI 애플리케이션 메인

API 엔드포인트 목록:
  POST /sensor-data          : 센서 데이터 단건 수신
  POST /sensor-data/batch    : 센서 데이터 배치 수신
  GET  /sensors              : 센서 목록 (최신 측정값 포함)
  GET  /sensor-data          : 원시 시계열 데이터 조회 (페이징)
  GET  /growth-analysis      : AI 생장 지수 및 이상치 분석
  GET  /charts/{sensor_id}   : Plotly 차트 스펙 반환
  GET  /geo/sensors          : GeoJSON 센서 위치
  GET  /geo/farms            : GeoJSON 농장 경계

[버그 수정 이력]
  - @app.on_event("startup") deprecated → lifespan 컨텍스트 매니저로 교체
  - 미사용 import AggregatedData 제거
"""

import logging
from contextlib import asynccontextmanager
from datetime import datetime, timedelta
from typing import Optional

import pandas as pd
from fastapi import FastAPI, HTTPException, Depends, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import func
from sqlalchemy.orm import Session

from src.ai.anomaly_detection import detect_anomalies
from src.ai.growth_model import calculate_growth_index
from src.database.db_models import Farm, Sensor, SensorData, get_db, init_db
from src.geo.map_service import farms_to_geojson, sensors_to_geojson
from src.ingestion.sensor_api import router as ingestion_router
from src.visualization.charts import (
    build_daily_averages_chart,
    build_growth_index_chart,
    build_multi_channel_chart,
    build_sensor_trend_chart,
    build_weekly_summary,
)

# ─────────────────────────────────────────────────────────────────────────────
# 로깅 설정
# ─────────────────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
)
logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# 애플리케이션 수명주기 (lifespan)
# [버그 수정] @app.on_event("startup")은 FastAPI 0.111+에서 deprecated
#            asynccontextmanager 기반 lifespan으로 교체합니다.
# ─────────────────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    애플리케이션 시작/종료 시 실행되는 수명주기 핸들러.
    yield 이전: 서버 시작 시 실행 (DB 초기화 등)
    yield 이후: 서버 종료 시 실행 (리소스 정리 등)
    """
    # ── 서버 시작 시 ──────────────────────────────────────────────────────────
    logger.info("SmartFarm GeoAI server starting...")
    try:
        init_db()   # 테이블이 없으면 생성, 있으면 건너뜀
        logger.info("Database initialized successfully.")
    except Exception as e:
        # DB가 없는 환경(테스트 등)에서도 서버가 기동되도록 예외 처리
        logger.warning("DB initialization skipped (connection unavailable): %s", e)

    yield  # ← 이 시점부터 서버가 요청을 처리합니다

    # ── 서버 종료 시 (현재는 별도 정리 작업 없음) ─────────────────────────────
    logger.info("SmartFarm GeoAI server stopped.")


# ─────────────────────────────────────────────────────────────────────────────
# FastAPI 앱 초기화
# ─────────────────────────────────────────────────────────────────────────────

app = FastAPI(
    title       = "SmartFarm GeoAI Platform",
    description = "IoT 센서 관리 및 AI 기반 작물 생장 분석 플랫폼",
    version     = "1.0.0",
    lifespan    = lifespan,  # 수명주기 핸들러 등록
)

# CORS 설정
# [보안] allow_origins=["*"] + allow_credentials=True 동시 사용 금지.
#   - 자격증명(쿠키/Authorization 헤더)을 사용할 경우 반드시 특정 오리진을 명시해야 합니다.
#   - 현재는 쿠키 기반 인증을 사용하지 않으므로 allow_credentials=False 로 설정합니다.
#   - 프로덕션 배포 시 allow_origins를 실제 도메인으로 제한하세요.
#     예: allow_origins=["https://your-domain.com"]
app.add_middleware(
    CORSMiddleware,
    allow_origins     = ["*"],
    allow_credentials = False,  # [보안] 쿠키 인증 미사용 → False
    allow_methods     = ["GET", "POST"],  # [보안] 필요한 메서드만 허용
    allow_headers     = ["Content-Type"],
)

# 프론트엔드 정적 파일 서빙
# /static/ 경로로 frontend/ 디렉터리를 서빙합니다.
app.mount("/static", StaticFiles(directory="frontend"), name="static")

# 수신 라우터 등록 (POST /sensor-data, POST /sensor-data/batch)
app.include_router(ingestion_router)


# ─────────────────────────────────────────────────────────────────────────────
# 루트: 대시보드 HTML 서빙
# ─────────────────────────────────────────────────────────────────────────────

@app.get("/", include_in_schema=False)
def root():
    """
    브라우저로 루트 경로(/) 접속 시 대시보드 HTML을 반환합니다.
    """
    return FileResponse("frontend/index.html")


# ─────────────────────────────────────────────────────────────────────────────
# GET /sensors — 센서 목록
# ─────────────────────────────────────────────────────────────────────────────

@app.get("/sensors", tags=["sensors"])
def list_sensors(
    farm_id:     Optional[int] = Query(None, description="농장 ID로 필터링"),
    active_only: bool          = Query(True,  description="활성 센서만 조회"),
    db:          Session       = Depends(get_db),
):
    """
    등록된 센서 목록과 각 센서의 최신 측정값을 반환합니다.

    Query Parameters:
      - farm_id:     특정 농장의 센서만 조회 (기본: 전체)
      - active_only: True이면 활성 센서만 반환 (기본: True)
    """
    q = db.query(Sensor)
    if farm_id is not None:
        q = q.filter(Sensor.farm_id == farm_id)
    if active_only:
        q = q.filter(Sensor.is_active == 1)

    sensors = q.all()
    if not sensors:
        return {"sensors": [], "count": 0}

    # [성능] N+1 방지: 한 번의 서브쿼리로 모든 센서의 최신 측정값 일괄 조회
    sensor_ids = [s.sensor_id for s in sensors]
    subq = (
        db.query(
            SensorData.sensor_id,
            func.max(SensorData.timestamp).label("max_ts"),
        )
        .filter(SensorData.sensor_id.in_(sensor_ids))
        .group_by(SensorData.sensor_id)
        .subquery()
    )
    latest_rows = (
        db.query(SensorData)
        .join(
            subq,
            (SensorData.sensor_id == subq.c.sensor_id)
            & (SensorData.timestamp == subq.c.max_ts),
        )
        .all()
    )
    latest_map = {row.sensor_id: row for row in latest_rows}

    result = []
    for s in sensors:
        latest = latest_map.get(s.sensor_id)
        result.append({
            "sensor_id":   s.sensor_id,
            "farm_id":     s.farm_id,
            "latitude":    s.latitude,
            "longitude":   s.longitude,
            "sensor_type": s.sensor_type,
            "install_date": s.install_date.isoformat() if s.install_date else None,
            "is_active":   bool(s.is_active),
            "latest_reading": {
                "timestamp":          latest.timestamp.isoformat(),
                "soil_moisture":      latest.soil_moisture,
                "temperature":        latest.temperature,
                "humidity":           latest.humidity,
                "light":              latest.light,
                "growth_index":       latest.growth_index,
                "environment_status": latest.environment_status,
            } if latest else None,
        })

    return {"sensors": result, "count": len(result)}


# ─────────────────────────────────────────────────────────────────────────────
# GET /sensor-data — 원시 시계열 데이터 조회
# ─────────────────────────────────────────────────────────────────────────────

@app.get("/sensor-data", tags=["data"])
def get_sensor_data(
    sensor_id: Optional[str]      = Query(None, description="센서 ID 필터"),
    start:     Optional[datetime] = Query(None, description="조회 시작 시각 (ISO 형식)"),
    end:       Optional[datetime] = Query(None, description="조회 종료 시각 (ISO 형식)"),
    limit:     int                = Query(500,  ge=1, le=5000, description="최대 반환 건수"),
    offset:    int                = Query(0,    ge=0,          description="페이징 오프셋"),
    db:        Session            = Depends(get_db),
):
    """
    원시 센서 측정값을 페이징하여 반환합니다.
    시간 범위를 지정하지 않으면 최근 24시간 데이터를 반환합니다.
    """
    # 기본 시간 범위: 최근 24시간
    if end is None:
        end = datetime.utcnow()
    if start is None:
        start = end - timedelta(hours=24)

    q = db.query(SensorData).filter(
        SensorData.timestamp >= start,
        SensorData.timestamp <= end,
    )
    if sensor_id:
        q = q.filter(SensorData.sensor_id == sensor_id)

    total = q.count()
    rows  = q.order_by(SensorData.timestamp.desc()).offset(offset).limit(limit).all()

    return {
        "total":  total,
        "offset": offset,
        "limit":  limit,
        "data": [
            {
                "id":                 r.id,
                "timestamp":          r.timestamp.isoformat(),
                "sensor_id":          r.sensor_id,
                "soil_moisture":      r.soil_moisture,
                "temperature":        r.temperature,
                "humidity":           r.humidity,
                "light":              r.light,
                "is_anomaly":         bool(r.is_anomaly),
                "growth_index":       r.growth_index,
                "environment_status": r.environment_status,
            }
            for r in rows
        ],
    }


# ─────────────────────────────────────────────────────────────────────────────
# GET /growth-analysis — AI 생장 분석
# ─────────────────────────────────────────────────────────────────────────────

@app.get("/growth-analysis", tags=["analytics"])
def growth_analysis(
    sensor_id: Optional[str]      = Query(None, description="센서 ID (없으면 전체)"),
    hours:     int                 = Query(168,  ge=1, le=8760,
                                          description="분석 기간 (시간, start/end 미지정 시 사용)"),
    start:     Optional[datetime]  = Query(None, description="조회 시작 시각 (ISO 형식)"),
    end:       Optional[datetime]  = Query(None, description="조회 종료 시각 (ISO 형식)"),
    db:        Session             = Depends(get_db),
):
    """
    AI 파이프라인(생장 지수 + 이상치 탐지)을 실행하여 센서별 요약을 반환합니다.

    조회 기간 우선순위:
      1. start / end 파라미터가 모두 있으면 해당 범위 사용
      2. 둘 다 없으면 end=현재시각, start=end-hours 로 계산

    반환 항목:
      - growth_index       : 최신 생장 지수 (0~100)
      - environment_status : 환경 상태 (Good/Normal/Stress)
      - anomaly_count      : 기간 내 이상치 건수
      - total_readings     : 기간 내 총 측정 건수
    """
    # 1. 시간 범위 결정 (start/end 파라미터 우선, 없으면 hours로 계산)
    if end is None:
        end = datetime.utcnow()
    if start is None:
        start = end - timedelta(hours=hours)

    # 2. DB에서 원시 센서 데이터 조회
    q = db.query(SensorData).filter(
        SensorData.timestamp >= start,
        SensorData.timestamp <= end,
    )
    if sensor_id:
        q = q.filter(SensorData.sensor_id == sensor_id)

    rows = q.order_by(SensorData.timestamp.asc()).all()

    if not rows:
        return {"message": "요청 기간 내 데이터가 없습니다.", "results": []}

    # 3. ORM 행 → pandas DataFrame 변환
    df = pd.DataFrame([{
        "timestamp":     r.timestamp,
        "sensor_id":     r.sensor_id,
        "soil_moisture": r.soil_moisture,
        "temperature":   r.temperature,
        "humidity":      r.humidity,
        "light":         r.light,
    } for r in rows])

    # 4. AI 파이프라인 실행 (생장 지수 계산 → 이상치 탐지)
    df = calculate_growth_index(df)
    df = detect_anomalies(df)

    # 5. 센서별 요약 집계 후 반환
    period_hours = round((end - start).total_seconds() / 3600, 1)
    summary = []
    for sid, group in df.groupby("sensor_id"):
        latest = group.sort_values("timestamp").iloc[-1]  # 최신 행
        summary.append({
            "sensor_id":          sid,
            "growth_index":       round(float(latest["growth_index"]), 2),
            "environment_status": latest["environment_status"],
            "anomaly_count":      int(group["is_anomaly"].sum()),
            "total_readings":     len(group),
            "period_hours":       period_hours,
        })

    return {"results": summary}


# ─────────────────────────────────────────────────────────────────────────────
# GET /charts/{sensor_id} — 차트 스펙 반환
# ─────────────────────────────────────────────────────────────────────────────

# 허용되는 chart_type 및 channel 값 (화이트리스트)
_VALID_CHART_TYPES = {"trend", "multi", "growth", "daily", "weekly"}
_VALID_CHANNELS    = {"soil_moisture", "temperature", "humidity", "light"}


@app.get("/charts/{sensor_id}", tags=["charts"])
def get_charts(
    sensor_id:  str,
    chart_type: str = Query(
        "trend",
        description="차트 종류: trend(트렌드), multi(전체채널), "
                    "growth(생장지수), daily(일별), weekly(주별)",
    ),
    channel: str              = Query("soil_moisture", description="trend 차트 채널 선택"),
    hours:   int              = Query(168, ge=1, le=8760, description="데이터 조회 기간 (시간, start/end 미지정 시)"),
    start:   Optional[datetime] = Query(None, description="조회 시작 시각 (ISO 형식)"),
    end:     Optional[datetime] = Query(None, description="조회 종료 시각 (ISO 형식)"),
    db:      Session          = Depends(get_db),
):
    """
    요청한 sensor_id와 chart_type에 맞는 Plotly 차트 스펙(JSON)을 반환합니다.
    프론트엔드의 Plotly.js가 이 스펙을 받아 차트를 렌더링합니다.

    조회 기간 우선순위:
      1. start / end 파라미터가 모두 있으면 해당 범위 사용
      2. 둘 다 없으면 end=현재시각, start=end-hours 로 계산
    """
    # [보안] chart_type 화이트리스트 검증 (API 레이어에서 선제 차단)
    if chart_type not in _VALID_CHART_TYPES:
        raise HTTPException(
            status_code=400,
            detail=f"허용되지 않는 chart_type: '{chart_type}'. "
                   f"사용 가능: {sorted(_VALID_CHART_TYPES)}",
        )
    # [보안] channel 화이트리스트 검증
    if chart_type == "trend" and channel not in _VALID_CHANNELS:
        raise HTTPException(
            status_code=400,
            detail=f"허용되지 않는 channel: '{channel}'. "
                   f"사용 가능: {sorted(_VALID_CHANNELS)}",
        )

    # 시간 범위 결정
    if end is None:
        end = datetime.utcnow()
    if start is None:
        start = end - timedelta(hours=hours)

    rows = (
        db.query(SensorData)
        .filter(
            SensorData.sensor_id == sensor_id,
            SensorData.timestamp >= start,
            SensorData.timestamp <= end,
        )
        .order_by(SensorData.timestamp.asc())
        .all()
    )

    if not rows:
        raise HTTPException(
            status_code=404,
            detail=f"센서 '{sensor_id}'의 선택 기간({start.strftime('%m/%d %H:%M')} ~ {end.strftime('%m/%d %H:%M')}) 데이터가 없습니다.",
        )

    # ORM 행 → pandas DataFrame
    df = pd.DataFrame([{
        "timestamp":          r.timestamp,
        "sensor_id":          r.sensor_id,
        "soil_moisture":      r.soil_moisture,
        "temperature":        r.temperature,
        "humidity":           r.humidity,
        "light":              r.light,
        "growth_index":       r.growth_index,
        "environment_status": r.environment_status,
    } for r in rows])

    # 차트 타입별 빌더 맵핑
    chart_builders = {
        "trend":  lambda: build_sensor_trend_chart(df, sensor_id, channel),
        "multi":  lambda: build_multi_channel_chart(df, sensor_id),
        "growth": lambda: build_growth_index_chart(df, sensor_id),
        "daily":  lambda: build_daily_averages_chart(df, sensor_id),
        "weekly": lambda: build_weekly_summary(df, sensor_id),
    }

    # chart_type은 이미 위에서 화이트리스트 검증됨
    return chart_builders[chart_type]()


# ─────────────────────────────────────────────────────────────────────────────
# GET /geo/sensors — GeoJSON 센서 위치
# ─────────────────────────────────────────────────────────────────────────────

@app.get("/geo/sensors", tags=["geo"])
def geo_sensors(
    farm_id: Optional[int] = Query(None, description="농장 ID로 필터링"),
    db:      Session       = Depends(get_db),
):
    """
    활성 센서의 위치와 최신 측정값을 GeoJSON FeatureCollection으로 반환합니다.
    Leaflet.js 지도에서 마커를 그리는 데 사용됩니다.
    """
    q = db.query(Sensor).filter(Sensor.is_active == 1)
    if farm_id is not None:
        q = q.filter(Sensor.farm_id == farm_id)
    sensors = q.all()
    return sensors_to_geojson(sensors, db)


# ─────────────────────────────────────────────────────────────────────────────
# GET /geo/farms — GeoJSON 농장 경계
# ─────────────────────────────────────────────────────────────────────────────

@app.get("/geo/farms", tags=["geo"])
def geo_farms(db: Session = Depends(get_db)):
    """
    전체 농장의 경계 폴리곤을 GeoJSON FeatureCollection으로 반환합니다.
    Leaflet.js에서 농장 경계선을 그리는 데 사용됩니다.
    """
    farms = db.query(Farm).all()
    return farms_to_geojson(farms)
