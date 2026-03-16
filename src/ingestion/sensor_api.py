"""
SmartFarm GeoAI Platform — IoT 센서 데이터 수신 API

IoT 장치로부터 센서 측정값을 POST로 받아 유효성 검사 후 PostgreSQL에 저장합니다.

엔드포인트:
  POST /sensor-data        : 단건 센서 데이터 수신
  POST /sensor-data/batch  : 배치(다건) 센서 데이터 수신

[버그 수정 이력]
  - Pydantic v2 호환: @validator → @field_validator, class Config → model_config
"""

import math
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, HTTPException, Depends
# Pydantic v2 방식: field_validator, model_config 사용
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy.orm import Session

from src.database.db_models import SensorData, Sensor, get_session

# API 라우터 생성 (main.py에서 include_router로 등록)
router = APIRouter(tags=["ingestion"])


# ─────────────────────────────────────────────────────────────────────────────
# 요청 본문 스키마 (Pydantic v2)
# ─────────────────────────────────────────────────────────────────────────────

class SensorPayload(BaseModel):
    """
    IoT 장치가 POST /sensor-data로 전송하는 JSON 본문 스키마.

    예시:
        {
            "sensor_id": "sensor_01",
            "timestamp": "2026-03-15T10:20:00",
            "soil_moisture": 45,
            "temperature": 23.5,
            "humidity": 60,
            "light": 350
        }
    """
    # Pydantic v2: ConfigDict로 스키마 예시 설정
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "sensor_id": "sensor_01",
                "timestamp": "2026-03-15T10:20:00",
                "soil_moisture": 45,
                "temperature": 23.5,
                "humidity": 60,
                "light": 350
            }
        }
    )

    sensor_id:     str            = Field(..., min_length=1, max_length=50,
                                          description="센서 고유 ID")
    timestamp:     datetime       = Field(..., description="ISO-8601 형식의 측정 시각")
    soil_moisture: Optional[float] = Field(None, ge=0, le=100,
                                           description="토양 수분 (% VWC)")
    temperature:   Optional[float] = Field(None, ge=-50, le=100,
                                           description="기온 (°C)")
    humidity:      Optional[float] = Field(None, ge=0, le=100,
                                           description="상대 습도 (%)")
    light:         Optional[float] = Field(None, ge=0, le=200_000,
                                           description="광도 (lux)")

    # ── 유효성 검사기 (Pydantic v2: @field_validator) ────────────────────────

    @field_validator("timestamp", mode="before")
    @classmethod
    def parse_timestamp(cls, v):
        """
        타임스탬프 파싱:
        문자열("2026-03-15T10:20:00")과 datetime 객체 모두 허용합니다.
        """
        if isinstance(v, str):
            return datetime.fromisoformat(v)
        return v

    @field_validator("soil_moisture", "temperature", "humidity", "light", mode="before")
    @classmethod
    def reject_nan_inf(cls, v):
        """
        NaN / Infinity 값을 거부합니다.
        센서 오류로 인해 비정상 부동소수점이 들어오는 경우를 방어합니다.
        """
        if v is not None:
            if not isinstance(v, (int, float)):
                return v  # 타입 오류는 Pydantic이 처리
            if math.isnan(v) or math.isinf(v):
                raise ValueError("센서 값은 유한한 숫자여야 합니다 (NaN/Inf 불가).")
        return v


class SensorPayloadResponse(BaseModel):
    """POST /sensor-data 응답 스키마."""
    status:    str
    message:   str
    sensor_id: str
    timestamp: str
    record_id: Optional[int] = None  # DB에 저장된 레코드 PK


# ─────────────────────────────────────────────────────────────────────────────
# 의존성: 요청 당 DB 세션
# ─────────────────────────────────────────────────────────────────────────────

def get_db():
    """
    FastAPI Depends에서 사용하는 DB 세션 생성기.
    요청이 끝나면 자동으로 세션을 닫습니다.
    """
    db = get_session()
    try:
        yield db
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────────────────────
# 단건 수신 엔드포인트
# ─────────────────────────────────────────────────────────────────────────────

@router.post("/sensor-data", response_model=SensorPayloadResponse, status_code=201)
def ingest_sensor_data(payload: SensorPayload, db: Session = Depends(get_db)):
    """
    IoT 장치에서 센서 데이터 1건을 수신합니다.

    유효성 검사 항목:
      1. 타임스탬프가 현재 시각보다 24시간 이상 미래이면 거부 (장치 시계 이상 방어)
      2. sensors 테이블에 등록된 센서 ID만 허용 (미등록 장치 차단)
      3. 비활성 센서는 거부
    """
    # ── 검사 1: 타임스탬프가 너무 먼 미래인지 확인 ───────────────────────────
    now   = datetime.utcnow()
    delta = (payload.timestamp - now).total_seconds()
    if delta > 86_400:  # 24시간(초 단위)
        raise HTTPException(
            status_code=422,
            detail="타임스탬프가 현재 시각보다 24시간 이상 미래입니다. 장치 시계를 확인하세요."
        )

    # ── 검사 2: 등록된 센서인지 확인 ─────────────────────────────────────────
    sensor = db.query(Sensor).filter(Sensor.sensor_id == payload.sensor_id).first()
    if sensor is None:
        raise HTTPException(
            status_code=404,
            detail=f"센서 '{payload.sensor_id}'가 등록되지 않았습니다. "
                   "먼저 관리자 API를 통해 센서를 등록하세요."
        )

    # ── 검사 3: 활성 센서인지 확인 ───────────────────────────────────────────
    if not sensor.is_active:
        raise HTTPException(
            status_code=409,
            detail=f"센서 '{payload.sensor_id}'는 비활성 상태입니다."
        )

    # ── DB에 원시 측정값 저장 ─────────────────────────────────────────────────
    record = SensorData(
        timestamp     = payload.timestamp,
        sensor_id     = payload.sensor_id,
        soil_moisture = payload.soil_moisture,
        temperature   = payload.temperature,
        humidity      = payload.humidity,
        light         = payload.light,
    )
    db.add(record)
    db.commit()
    db.refresh(record)  # 저장된 record.id를 가져옴

    return SensorPayloadResponse(
        status    = "ok",
        message   = "센서 데이터가 성공적으로 저장되었습니다.",
        sensor_id = payload.sensor_id,
        timestamp = payload.timestamp.isoformat(),
        record_id = record.id,
    )


# ─────────────────────────────────────────────────────────────────────────────
# 배치(다건) 수신 엔드포인트
# ─────────────────────────────────────────────────────────────────────────────

# [보안] 배치 요청 최대 허용 건수
BATCH_MAX_ITEMS = 500


@router.post("/sensor-data/batch", status_code=201)
def ingest_batch(payloads: list[SensorPayload], db: Session = Depends(get_db)):
    """
    여러 센서 데이터를 한 번의 요청으로 수신합니다.
    개별 레코드 실패는 건너뛰고 성공/실패 집계를 반환합니다.

    [보안] 최대 500건까지만 허용합니다.
    """
    # [보안] 배치 크기 제한 — 무제한 요청으로 DB 과부하 방지
    if len(payloads) > BATCH_MAX_ITEMS:
        raise HTTPException(
            status_code=400,
            detail=f"배치 요청은 최대 {BATCH_MAX_ITEMS}건까지 허용됩니다. "
                   f"요청 건수: {len(payloads)}",
        )

    # [성능/보안] N+1 쿼리 방지: 한 번의 쿼리로 모든 활성 센서 ID를 미리 로드합니다.
    # 이전 코드는 payload마다 개별 쿼리를 실행했습니다 (N+1 문제).
    active_sensor_ids: set[str] = {
        row.sensor_id
        for row in db.query(Sensor.sensor_id).filter(Sensor.is_active == 1).all()
    }

    accepted: list[str] = []   # 저장 성공한 sensor_id 목록
    rejected: list[dict] = []  # 실패한 항목과 사유

    for payload in payloads:
        # 등록 여부 및 활성 상태 확인 (메모리 내 set 조회 — O(1))
        if payload.sensor_id not in active_sensor_ids:
            rejected.append({
                "sensor_id": payload.sensor_id,
                "reason": "미등록 또는 비활성 센서"
            })
            continue

        # 정상 데이터는 DB에 추가
        db.add(SensorData(
            timestamp     = payload.timestamp,
            sensor_id     = payload.sensor_id,
            soil_moisture = payload.soil_moisture,
            temperature   = payload.temperature,
            humidity      = payload.humidity,
            light         = payload.light,
        ))
        accepted.append(payload.sensor_id)

    db.commit()  # 수락된 데이터 일괄 커밋

    return {
        "status":           "ok",
        "accepted":         len(accepted),
        "rejected":         len(rejected),
        "rejected_details": rejected,
    }
