"""
SmartFarm GeoAI Platform — 지도 / 공간 데이터 서비스

농장과 센서 데이터를 GeoJSON 형식으로 변환합니다.

[버그 수정 이력]
  - 미사용 import 'Polygon' 제거 (shapely.geometry에서 사용하지 않음)
"""

import logging
from typing import Any, Optional

from geoalchemy2.shape import to_shape
from shapely.geometry import mapping  # [수정] 실제 사용하는 것만 import
from sqlalchemy import func
from sqlalchemy.orm import Session

from src.database.db_models import Farm, Sensor, SensorData

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# GeoJSON 변환 함수
# ─────────────────────────────────────────────────────────────────────────────

def sensor_to_geojson_feature(
    sensor: Sensor,
    latest: Optional[dict] = None,
) -> dict:
    """
    Sensor ORM 객체를 GeoJSON Feature 딕셔너리로 변환합니다.

    Args:
        sensor: Sensor ORM 인스턴스
        latest: 최근 센서 측정값 딕셔너리 (없으면 None)

    Returns:
        GeoJSON Feature (geometry: Point, properties: 센서 정보 + 최신 측정값)
    """
    # 기본 속성 (센서 메타데이터)
    properties: dict[str, Any] = {
        "sensor_id":   sensor.sensor_id,
        "farm_id":     sensor.farm_id,
        "sensor_type": sensor.sensor_type,
        "install_date": sensor.install_date.isoformat() if sensor.install_date else None,
        "is_active":   bool(sensor.is_active),
    }

    # 최신 측정값이 있으면 properties에 병합
    if latest:
        properties.update({
            "soil_moisture":      latest.get("soil_moisture"),
            "temperature":        latest.get("temperature"),
            "humidity":           latest.get("humidity"),
            "light":              latest.get("light"),
            "growth_index":       latest.get("growth_index"),
            "environment_status": latest.get("environment_status"),
            "last_reading":       latest.get("timestamp"),
        })

    return {
        "type": "Feature",
        "geometry": {
            "type":        "Point",
            # GeoJSON 좌표 순서: [경도(longitude), 위도(latitude)]
            "coordinates": [sensor.longitude, sensor.latitude],
        },
        "properties": properties,
    }


def sensors_to_geojson(sensors: list[Sensor], db: Session) -> dict:
    """
    센서 목록을 GeoJSON FeatureCollection으로 변환합니다.
    각 센서의 최신 측정값을 함께 포함합니다.

    Args:
        sensors: Sensor ORM 인스턴스 목록
        db:      DB 세션 (최신 측정값 쿼리에 사용)

    Returns:
        GeoJSON FeatureCollection
    """
    if not sensors:
        return {"type": "FeatureCollection", "features": []}

    sensor_ids = [s.sensor_id for s in sensors]

    # [성능] N+1 방지: 1회 서브쿼리로 모든 센서의 최신 timestamp를 가져온 후 JOIN
    # 1. 센서별 최신 timestamp 서브쿼리
    subq = (
        db.query(
            SensorData.sensor_id,
            func.max(SensorData.timestamp).label("max_ts"),
        )
        .filter(SensorData.sensor_id.in_(sensor_ids))
        .group_by(SensorData.sensor_id)
        .subquery()
    )
    # 2. 최신 timestamp에 해당하는 전체 행 JOIN
    latest_rows = (
        db.query(SensorData)
        .join(
            subq,
            (SensorData.sensor_id == subq.c.sensor_id)
            & (SensorData.timestamp == subq.c.max_ts),
        )
        .all()
    )
    # 3. sensor_id → 최신 측정값 딕셔너리로 변환
    latest_map: dict[str, dict] = {
        row.sensor_id: {
            "soil_moisture":      row.soil_moisture,
            "temperature":        row.temperature,
            "humidity":           row.humidity,
            "light":              row.light,
            "growth_index":       row.growth_index,
            "environment_status": row.environment_status,
            "timestamp":          row.timestamp.isoformat(),
        }
        for row in latest_rows
    }

    features = [
        sensor_to_geojson_feature(sensor, latest_map.get(sensor.sensor_id))
        for sensor in sensors
    ]
    return {"type": "FeatureCollection", "features": features}


def farm_to_geojson_feature(farm: Farm) -> dict:
    """
    Farm ORM 객체(PostGIS boundary 포함)를 GeoJSON Feature로 변환합니다.

    boundary 컬럼이 없거나 변환 실패 시 geometry를 None으로 설정합니다.
    """
    geometry = None
    if farm.boundary is not None:
        try:
            # WKB 형식의 PostGIS 지오메트리를 Shapely 객체로 변환
            shape    = to_shape(farm.boundary)
            geometry = mapping(shape)  # GeoJSON 딕셔너리로 변환
        except Exception as e:
            logger.warning("농장 %d 경계 변환 실패: %s", farm.id, e)

    return {
        "type": "Feature",
        "geometry": geometry,
        "properties": {
            "farm_id":     farm.id,
            "name":        farm.name,
            "description": farm.description,
        },
    }


def farms_to_geojson(farms: list[Farm]) -> dict:
    """농장 목록을 GeoJSON FeatureCollection으로 변환합니다."""
    return {
        "type":     "FeatureCollection",
        "features": [farm_to_geojson_feature(f) for f in farms],
    }

