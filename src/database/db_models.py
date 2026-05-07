"""
SmartFarm GeoAI Platform — 데이터베이스 모델 정의

SQLAlchemy ORM과 GeoAlchemy2를 사용하여 PostgreSQL + PostGIS 테이블을 정의합니다.

테이블 구조:
  - farms        : 농장 정보 (경계 폴리곤 포함)
  - sensors      : IoT 센서 장치 정보 (GPS 위치 포함)
  - sensor_data  : 센서 원시 측정값 (시계열)
  - aggregated_data : 집계된 평균 데이터 (1분/10분/1시간)
"""

import os
from datetime import datetime

# .env 파일의 DATABASE_URL을 자동으로 로드합니다.
# 환경변수가 이미 설정되어 있으면 덮어쓰지 않습니다 (override=False).
try:
    from dotenv import load_dotenv
    load_dotenv(override=False)
except ImportError:
    pass  # python-dotenv 미설치 환경에서는 무시

from sqlalchemy import (
    Column, String, Float, DateTime, Integer,
    ForeignKey, Text, create_engine
)
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
from geoalchemy2 import Geometry

# ─────────────────────────────────────────────────────────────────────────────
# 데이터베이스 연결 설정
# DATABASE_URL 환경변수가 반드시 설정되어 있어야 합니다 (.env 파일 참조).
# [보안] 기본값에 비밀번호를 하드코딩하지 않습니다.
# ─────────────────────────────────────────────────────────────────────────────
Base = declarative_base()

DATABASE_URL = os.getenv("DATABASE_URL")
if not DATABASE_URL:
    raise RuntimeError(
        "DATABASE_URL 환경변수가 설정되지 않았습니다. "
        ".env 파일을 확인하세요. (.env.example 참조)"
    )


# ─────────────────────────────────────────────────────────────────────────────
# Farm 모델 — 농장 정보
# ─────────────────────────────────────────────────────────────────────────────
class Farm(Base):
    """
    농장 정보를 저장하는 테이블.
    boundary 컬럼에 PostGIS POLYGON으로 농장 경계를 저장합니다.
    """
    __tablename__ = "farms"

    id          = Column(Integer, primary_key=True, autoincrement=True)
    name        = Column(String(100), nullable=False)          # 농장 이름
    description = Column(Text, nullable=True)                  # 농장 설명
    # PostGIS 폴리곤: SRID=4326 (WGS84 좌표계, GPS 표준)
    boundary    = Column(Geometry("POLYGON", srid=4326), nullable=True)
    created_at  = Column(DateTime, default=datetime.utcnow)    # 등록 일시

    # 관계: 이 농장에 속한 센서 목록
    sensors = relationship("Sensor", back_populates="farm")

    def __repr__(self):
        return f"<Farm(id={self.id}, name='{self.name}')>"


# ─────────────────────────────────────────────────────────────────────────────
# Sensor 모델 — IoT 센서 장치 정보
# ─────────────────────────────────────────────────────────────────────────────
class Sensor(Base):
    """
    농장에 설치된 IoT 센서 장치 정보.
    GPS 좌표(latitude/longitude)와 PostGIS POINT 지오메트리를 함께 저장합니다.
    """
    __tablename__ = "sensors"

    sensor_id   = Column(String(50), primary_key=True)         # 센서 고유 ID (예: sensor_01)
    farm_id     = Column(Integer, ForeignKey("farms.id"), nullable=False)  # 소속 농장 ID
    latitude    = Column(Float, nullable=False)                 # 위도 (예: 37.5)
    longitude   = Column(Float, nullable=False)                 # 경도 (예: 127.0)
    # PostGIS 포인트: 공간 쿼리(반경 검색 등)에 사용
    location    = Column(Geometry("POINT", srid=4326), nullable=True)
    sensor_type = Column(String(50), default="multi", nullable=False)  # 센서 종류 (기본: 복합)
    install_date = Column(DateTime, default=datetime.utcnow)   # 설치 일시
    is_active   = Column(Integer, default=1)                   # 활성 여부 (1=활성, 0=비활성)

    # 관계 정의
    farm     = relationship("Farm", back_populates="sensors")
    readings = relationship("SensorData", back_populates="sensor")

    def __repr__(self):
        return f"<Sensor(id='{self.sensor_id}', farm={self.farm_id})>"


# ─────────────────────────────────────────────────────────────────────────────
# SensorData 모델 — 센서 원시 측정값 (시계열)
# ─────────────────────────────────────────────────────────────────────────────
class SensorData(Base):
    """
    IoT 센서에서 수신된 원시 측정값 저장 테이블.

    측정 항목:
      - soil_moisture  : 토양 수분 (% VWC)
      - temperature    : 기온 (°C)
      - humidity       : 습도 (% RH)
      - light          : 광도 (lux)

    AI 파이프라인이 채워주는 파생 필드:
      - is_anomaly         : 이상치 여부 (0=정상, 1=이상)
      - growth_index       : 작물 생장 지수 (0~100)
      - environment_status : 환경 상태 (Good / Normal / Stress)
    """
    __tablename__ = "sensor_data"

    id             = Column(Integer, primary_key=True, autoincrement=True)
    timestamp      = Column(DateTime, nullable=False, index=True)          # 측정 시각 (인덱스)
    sensor_id      = Column(String(50), ForeignKey("sensors.sensor_id"),
                            nullable=False, index=True)                    # 센서 ID (인덱스)
    soil_moisture  = Column(Float, nullable=True)   # 토양 수분 (%)
    temperature    = Column(Float, nullable=True)   # 기온 (°C)
    humidity       = Column(Float, nullable=True)   # 습도 (%)
    light          = Column(Float, nullable=True)   # 광도 (lux)
    is_anomaly     = Column(Integer, default=0)     # 이상치 플래그
    growth_index   = Column(Float, nullable=True)   # 생장 지수 (0~100)
    environment_status = Column(String(20), nullable=True)  # Good / Normal / Stress

    sensor = relationship("Sensor", back_populates="readings")

    def __repr__(self):
        return (
            f"<SensorData(sensor='{self.sensor_id}', ts='{self.timestamp}', "
            f"temp={self.temperature}, moisture={self.soil_moisture})>"
        )


# ─────────────────────────────────────────────────────────────────────────────
# AggregatedData 모델 — 집계 데이터
# ─────────────────────────────────────────────────────────────────────────────
class AggregatedData(Base):
    """
    집계 파이프라인이 생성하는 다해상도 평균 데이터 테이블.

    interval_minutes 값에 따라 세 가지 해상도를 관리합니다:
      - 1분 평균  (interval_minutes=1)
      - 10분 평균 (interval_minutes=10)
      - 1시간 평균 (interval_minutes=60)

    대시보드가 원시 데이터를 직접 집계하지 않고 이 테이블을 읽으면
    조회 속도가 크게 향상됩니다.
    """
    __tablename__ = "aggregated_data"

    id               = Column(Integer, primary_key=True, autoincrement=True)
    sensor_id        = Column(String(50), ForeignKey("sensors.sensor_id"),
                              nullable=False, index=True)     # 센서 ID
    bucket_start     = Column(DateTime, nullable=False, index=True)   # 버킷 시작 시각
    interval_minutes = Column(Integer, nullable=False)         # 집계 간격 (분)
    avg_soil_moisture = Column(Float, nullable=True)           # 평균 토양 수분
    avg_temperature  = Column(Float, nullable=True)            # 평균 기온
    avg_humidity     = Column(Float, nullable=True)            # 평균 습도
    avg_light        = Column(Float, nullable=True)            # 평균 광도
    avg_growth_index = Column(Float, nullable=True)            # 평균 생장 지수
    reading_count    = Column(Integer, default=0)              # 해당 버킷 내 원시 측정 횟수

    def __repr__(self):
        return (
            f"<AggregatedData(sensor='{self.sensor_id}', "
            f"bucket='{self.bucket_start}', interval={self.interval_minutes}m)>"
        )


# ─────────────────────────────────────────────────────────────────────────────
# 헬퍼 함수
# ─────────────────────────────────────────────────────────────────────────────

# [보안] 엔진과 세션 팩토리를 모듈 수준 싱글톤으로 유지합니다.
# 매 호출마다 새로 생성하면 연결 고갈(connection exhaustion) DoS에 취약합니다.
_engine         = None
_SessionFactory = None


def get_engine():
    """
    SQLAlchemy 엔진 싱글톤을 반환합니다.
    처음 호출 시 생성되고, 이후에는 동일한 엔진(연결풀)을 재사용합니다.
    """
    global _engine
    if _engine is None:
        _engine = create_engine(
            DATABASE_URL,
            echo=False,
            pool_size=5,        # 기본 연결 유지 수
            max_overflow=10,    # 최대 추가 연결 수
            pool_pre_ping=True, # 연결 유효성 자동 확인
        )
    return _engine


def get_session():
    """
    새로운 데이터베이스 세션을 열어 반환합니다.
    세션 팩토리는 싱글톤으로 캐싱합니다 (매 호출마다 재생성 방지).
    """
    global _SessionFactory
    if _SessionFactory is None:
        _SessionFactory = sessionmaker(bind=get_engine())
    return _SessionFactory()


def get_db():
    """
    FastAPI Depends()에서 사용하는 DB 세션 제너레이터.
    요청 처리가 끝나면 자동으로 세션을 닫습니다.
    main.py, sensor_api.py 등 모든 라우터에서 공통으로 사용합니다.
    """
    db = get_session()
    try:
        yield db
    finally:
        db.close()


def init_db():
    """
    데이터베이스에 모든 테이블을 생성합니다.
    테이블이 이미 존재하면 건너뜁니다 (checkfirst=True).
    """
    engine = get_engine()
    Base.metadata.create_all(engine)
    print("[DB] Database tables initialized successfully.")
