"""
SmartFarm GeoAI Platform — 개발 서버 실행 스크립트

사용법:
    python scripts/run_server.py [--host HOST] [--port PORT] [--reload] [--no-seed]

옵션:
    --host     바인딩 IP (기본: 127.0.0.1 = 로컬호스트 전용)
    --port     포트 번호 (기본: 6500)
    --reload   코드 변경 시 자동 재시작 (개발 모드)
    --no-seed  최초 시작 시 데모 데이터 삽입 건너뜀

접속 URL:
    대시보드:   http://localhost:6500
    API 문서:   http://localhost:6500/docs
"""

import argparse
import logging
import os
import sys

# ─────────────────────────────────────────────────────────────────────────────
# Python 경로 설정
# 프로젝트 루트를 sys.path에 추가하여 'src' 패키지를 인식하게 합니다.
# scripts/ 하위에서 실행해도 올바르게 동작합니다.
# ─────────────────────────────────────────────────────────────────────────────
PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if PROJECT_ROOT not in sys.path:
    sys.path.insert(0, PROJECT_ROOT)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s: %(message)s",
)
logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# 데모 데이터 시딩 (최초 실행 시 DB가 비어있으면 샘플 데이터 삽입)
# ─────────────────────────────────────────────────────────────────────────────

def seed_demo_data():
    """
    DB가 비어있을 때 데모 농장과 센서를 생성합니다.
    이미 데이터가 있으면 아무 것도 하지 않습니다 (멱등성 보장).

    시딩 내용:
      - 농장 1개: "Demo Farm Alpha" (경기 광주 인근 좌표)
      - 센서 3개: sensor_01, sensor_02, sensor_03
    """
    from datetime import datetime
    from src.database.db_models import Farm, Sensor, init_db, get_session

    # 1. 테이블 초기화 (없으면 생성)
    init_db()
    db = get_session()

    try:
        # 2. 기존 데이터 있으면 시딩 건너뜀 (멱등성)
        if db.query(Farm).count() > 0:
            logger.info("DB already has data. Skipping seed.")
            return

        logger.info("Creating demo farm and sensors...")

        # 3. 데모 농장 생성 및 flush (farm.id 확보)
        farm = Farm(
            name        = "데모 농장 Alpha",
            description = "개발 및 테스트용 데모 농장입니다.",
            # WKT 폴리곤: SRID=4326 (GPS 좌표계)
            boundary    = (
                "SRID=4326;POLYGON("
                "(126.98 37.49, 127.02 37.49, "
                "127.02 37.51, 126.98 37.51, 126.98 37.49))"
            ),
        )
        db.add(farm)
        db.flush()  # farm.id 확보 (commit 전에 PK 필요)

        # 4. 데모 센서 3개 생성
        sensors = [
            Sensor(
                sensor_id   = "sensor_01",
                farm_id     = farm.id,
                latitude    = 37.500,
                longitude   = 127.000,
                sensor_type = "multi",
                install_date = datetime(2026, 1, 1),
            ),
            Sensor(
                sensor_id   = "sensor_02",
                farm_id     = farm.id,
                latitude    = 37.502,
                longitude   = 127.005,
                sensor_type = "multi",
                install_date = datetime(2026, 1, 15),
            ),
            Sensor(
                sensor_id   = "sensor_03",
                farm_id     = farm.id,
                latitude    = 37.498,
                longitude   = 127.003,
                sensor_type = "multi",
                install_date = datetime(2026, 2, 1),
            ),
        ]
        db.add_all(sensors)
        # 5. 커밋
        db.commit()

        logger.info("Seeded 1 demo farm and %d sensors.", len(sensors))
        logger.info(
            "Add test data from the browser console: "
            "await seedDemoData('sensor_01', 60)"
        )

    except Exception as e:
        db.rollback()
        logger.warning("Demo data seed failed (check DB connection): %s", e)
    finally:
        db.close()


# ─────────────────────────────────────────────────────────────────────────────
# CLI 인수 파싱
# ─────────────────────────────────────────────────────────────────────────────

def parse_args():
    parser = argparse.ArgumentParser(
        description="SmartFarm GeoAI Platform 개발 서버"
    )
    parser.add_argument(
        "--host",    default="127.0.0.1",
        help="바인딩 주소 (기본: 127.0.0.1 = 로컬호스트 전용)"
    )
    parser.add_argument(
        "--port",    default=6500, type=int,
        help="포트 번호 (기본: 6500)"
    )
    parser.add_argument(
        "--reload",  action="store_true",
        help="파일 변경 시 자동 재시작 (개발 모드)"
    )
    parser.add_argument(
        "--no-seed", action="store_true",
        help="시작 시 데모 데이터 삽입 건너뜀"
    )
    return parser.parse_args()


# ─────────────────────────────────────────────────────────────────────────────
# 메인 실행
# ─────────────────────────────────────────────────────────────────────────────

def main():
    args = parse_args()

    # 데모 데이터 시딩 (--no-seed 옵션이 없을 때만)
    if not args.no_seed:
        try:
            seed_demo_data()
        except Exception as e:
            logger.warning("Seed failed (continuing server startup): %s", e)

    import uvicorn

    logger.info("=" * 55)
    logger.info("  SmartFarm GeoAI Platform starting")
    logger.info("  Dashboard: http://localhost:%d", args.port)
    logger.info("  API Docs:  http://localhost:%d/docs", args.port)
    logger.info("=" * 55)

    uvicorn.run(
        "src.api.main:app",
        host      = args.host,
        port      = args.port,
        reload    = args.reload,
        log_level = "info",
    )


if __name__ == "__main__":
    main()
