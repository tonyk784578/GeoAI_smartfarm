"""
SmartFarm GeoAI Platform — 제주도 농장 및 센서 등록 스크립트

사용법:
    python scripts/setup_jeju_farm.py

실행 전 수정 항목:
    1. FARM_NAME, FARM_DESC, FARM_BOUNDARY — 농장 정보
    2. SENSORS 리스트 — 실제 센서 ID와 GPS 좌표

이 스크립트는 멱등성을 보장합니다.
같은 sensor_id가 이미 존재하면 건너뜁니다.
"""

import os
import sys
import logging

# 프로젝트 루트를 Python 경로에 추가
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, PROJECT_ROOT)

try:
    from dotenv import load_dotenv
    load_dotenv(override=False)
except ImportError:
    pass

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# ★ 여기를 실제 제주도 농장 정보로 수정하세요 ★
# ─────────────────────────────────────────────────────────────────────────────

FARM_NAME = "제주 스마트팜 1호"
FARM_DESC = "제주도 sandwitch 농장"

# 농장 경계 폴리곤 (WGS84 좌표계, 경도 위도 순서)
# 센서 위치(33.504257, 126.528855) 기준 약 500m 반경으로 설정
# 폴리곤은 시작점과 끝점이 같아야 합니다
FARM_BOUNDARY = (
    "SRID=4326;POLYGON("
    "(126.524 33.500, 126.534 33.500, "
    "126.534 33.509, 126.524 33.509, 126.524 33.500))"
)

# 센서 목록 — sensor_id, 위도, 경도, 센서 유형을 실제 값으로 수정하세요
# sensor_id는 데이터 파일의 센서 ID와 반드시 일치해야 합니다
SENSORS = [
    {
        "sensor_id":   "sandwitch-001",       # ← 데이터 파일의 sensor_id
        "latitude":    33.504257,          # ← 실제 위도
        "longitude":   126.528855,         # ← 실제 경도
        "sensor_type": "multi",            # multi / soil / weather
    },
    # 센서가 더 있으면 여기에 추가
    # {
    #     "sensor_id":   "jeju_sensor_02",
    #     "latitude":    33.504257,
    #     "longitude":   126.528855,
    #     "sensor_type": "multi",
    # },
]

# ─────────────────────────────────────────────────────────────────────────────


def main():
    from datetime import datetime
    from src.database.db_models import Farm, Sensor, init_db, get_session

    # 테이블 초기화 (없으면 생성)
    init_db()
    db = get_session()

    try:
        # ── 농장 등록 ─────────────────────────────────────────────────────────
        existing_farm = db.query(Farm).filter(Farm.name == FARM_NAME).first()
        if existing_farm:
            logger.info("[농장] 이미 등록됨: %s (id=%d)", FARM_NAME, existing_farm.id)
            farm = existing_farm
        else:
            farm = Farm(
                name        = FARM_NAME,
                description = FARM_DESC,
                boundary    = FARM_BOUNDARY,
            )
            db.add(farm)
            db.flush()  # farm.id 확보
            logger.info("[농장] 등록 완료: %s (id=%d)", FARM_NAME, farm.id)

        # ── 센서 등록 ─────────────────────────────────────────────────────────
        registered = 0
        skipped    = 0

        for s in SENSORS:
            existing = db.query(Sensor).filter(
                Sensor.sensor_id == s["sensor_id"]
            ).first()

            if existing:
                logger.info("[센서] 이미 등록됨: %s", s["sensor_id"])
                skipped += 1
                continue

            sensor = Sensor(
                sensor_id    = s["sensor_id"],
                farm_id      = farm.id,
                latitude     = s["latitude"],
                longitude    = s["longitude"],
                sensor_type  = s.get("sensor_type", "multi"),
                install_date = datetime.utcnow(),
                is_active    = 1,
            )
            db.add(sensor)
            registered += 1
            logger.info(
                "[센서] 등록 완료: %s (위도=%.4f, 경도=%.4f)",
                s["sensor_id"], s["latitude"], s["longitude"]
            )

        db.commit()
        logger.info("=" * 50)
        logger.info("완료 — 신규 등록: %d개, 건너뜀: %d개", registered, skipped)
        logger.info("다음 단계: python scripts/import_sensor_data.py <데이터파일경로>")

    except Exception as e:
        db.rollback()
        logger.error("오류 발생: %s", e)
        raise
    finally:
        db.close()


if __name__ == "__main__":
    main()
