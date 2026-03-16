"""
SmartFarm GeoAI Platform — 지도 / 공간 데이터 서비스

농장과 센서 데이터를 GeoJSON 형식으로 변환하고
공간 쿼리(바운딩박스 검색, 최근접 센서 탐색)를 제공합니다.

[버그 수정 이력]
  - 미사용 import 'Polygon' 제거 (shapely.geometry에서 사용하지 않음)
"""

import logging
from typing import Any, Optional

from geoalchemy2.shape import to_shape
from shapely.geometry import mapping  # [수정] 실제 사용하는 것만 import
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
    features = []
    for sensor in sensors:
        # 해당 센서의 가장 최근 측정값 조회
        latest_row = (
            db.query(SensorData)
            .filter(SensorData.sensor_id == sensor.sensor_id)
            .order_by(SensorData.timestamp.desc())
            .first()
        )

        latest = None
        if latest_row:
            latest = {
                "soil_moisture":      latest_row.soil_moisture,
                "temperature":        latest_row.temperature,
                "humidity":           latest_row.humidity,
                "light":              latest_row.light,
                "growth_index":       latest_row.growth_index,
                "environment_status": latest_row.environment_status,
                "timestamp":          latest_row.timestamp.isoformat(),
            }

        features.append(sensor_to_geojson_feature(sensor, latest))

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


# ─────────────────────────────────────────────────────────────────────────────
# 공간 쿼리 함수
# ─────────────────────────────────────────────────────────────────────────────

def get_sensors_in_bbox(
    db:      Session,
    min_lon: float,
    min_lat: float,
    max_lon: float,
    max_lat: float,
) -> list[Sensor]:
    """
    바운딩박스(경계 사각형) 내의 활성 센서를 반환합니다.

    대규모 데이터셋에서는 PostGIS ST_Within을 사용하면 더 빠릅니다.

    Args:
        db:      DB 세션
        min_lon: 최소 경도
        min_lat: 최소 위도
        max_lon: 최대 경도
        max_lat: 최대 위도
    """
    return (
        db.query(Sensor)
        .filter(
            Sensor.longitude >= min_lon,
            Sensor.longitude <= max_lon,
            Sensor.latitude  >= min_lat,
            Sensor.latitude  <= max_lat,
            Sensor.is_active == 1,
        )
        .all()
    )


def get_nearest_sensors(
    db:    Session,
    lat:   float,
    lon:   float,
    limit: int = 5,
) -> list[tuple[Sensor, float]]:
    """
    특정 좌표에서 가장 가까운 센서를 거리 순으로 반환합니다.

    유클리드 근사법 사용 (50km 이내의 소규모 농장에 적합).
    정확한 미터 단위 거리가 필요하면 PostGIS ST_Distance를 사용하세요.

    Returns:
        [(Sensor, 거리_도), ...] 형태의 리스트
    """
    sensors = db.query(Sensor).filter(Sensor.is_active == 1).all()

    def euclidean(s: Sensor) -> float:
        """위경도 기반 유클리드 거리 (도 단위)."""
        return ((s.latitude - lat) ** 2 + (s.longitude - lon) ** 2) ** 0.5

    # 거리 기준 정렬 후 상위 limit개 반환
    ranked = sorted(sensors, key=euclidean)[:limit]
    return [(s, euclidean(s)) for s in ranked]


# ─────────────────────────────────────────────────────────────────────────────
# 좌표 변환 헬퍼
# ─────────────────────────────────────────────────────────────────────────────

def wkb_to_lonlat(geometry) -> Optional[tuple[float, float]]:
    """
    PostGIS WKB 지오메트리를 (경도, 위도) 튜플로 변환합니다.
    변환 실패 시 None을 반환합니다.
    """
    if geometry is None:
        return None
    try:
        shape = to_shape(geometry)
        return (shape.x, shape.y)  # (longitude, latitude)
    except Exception as e:
        logger.warning("WKB 좌표 변환 실패: %s", e)
        return None


def build_point_wkt(lat: float, lon: float) -> str:
    """
    PostGIS 삽입에 사용할 WKT POINT 문자열을 반환합니다.
    예: 'SRID=4326;POINT(127.0 37.5)'
    """
    return f"SRID=4326;POINT({lon} {lat})"
