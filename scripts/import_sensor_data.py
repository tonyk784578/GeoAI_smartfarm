"""
SmartFarm GeoAI Platform — 센서 데이터 파일 임포트 스크립트

CSV 파일을 읽어서 배치 API로 데이터를 투입합니다.

사용법:
    python scripts/import_sensor_data.py <파일경로> [옵션]

예시:
    python scripts/import_sensor_data.py data/jeju_sensors.csv
    python scripts/import_sensor_data.py data/jeju_sensors.csv --port 6500
    python scripts/import_sensor_data.py data/jeju_sensors.csv --dry-run

CSV 컬럼 형식 (첫 줄 헤더):
    sensor_id,timestamp,soil_moisture,temperature,humidity,light

    - sensor_id     : 센서 ID (setup_jeju_farm.py에 등록한 ID와 동일)
    - timestamp     : ISO-8601 형식 (예: 2026-03-15T10:20:00)
                      또는 날짜+시간 (예: 2026-03-15 10:20:00)
    - soil_moisture : 토양 수분 (0~100 %, 없으면 빈칸)
    - temperature   : 기온 (-50~100 °C, 없으면 빈칸)
    - humidity      : 습도 (0~100 %, 없으면 빈칸)
    - light         : 광도 (0~200000 lux, 없으면 빈칸)

컬럼명이 다를 경우:
    아래 COLUMN_MAP 딕셔너리에서 실제 컬럼명을 매핑하세요.
"""

import argparse
import csv
import json
import logging
import math
import os
import sys
from datetime import datetime
from urllib.request import urlopen, Request
from urllib.error import HTTPError, URLError

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s: %(message)s")
logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────────────────────
# ★ CSV 컬럼명 매핑 — 실제 파일의 컬럼명이 다를 경우 여기서 수정하세요 ★
#
# 형식: { "시스템 필드명": "실제 CSV 컬럼명" }
# 실제 컬럼명과 시스템 필드명이 같으면 그대로 두세요.
# ─────────────────────────────────────────────────────────────────────────────
COLUMN_MAP = {
    "sensor_id":     "device_id",        # CSV 컬럼: device_id
    "timestamp":     "ts",               # CSV 컬럼: ts (ISO-8601 + Z)
    "soil_moisture": "soil_moisture",    # CSV 컬럼: soil_moisture (원시 ADC 값)
    "temperature":   "temperature",      # CSV 컬럼: temperature
    "humidity":      "humidity",         # CSV 컬럼: humidity
    "light":         "light_intensity",  # CSV 컬럼: light_intensity
}

# 배치 크기 (한 번에 API로 전송할 최대 레코드 수, 최대 500)
BATCH_SIZE = 200

# ─────────────────────────────────────────────────────────────────────────────
# ★ soil_moisture ADC → % 변환 설정 ★
#
# 이 센서는 원시 ADC 값(0~4095, 12비트)을 출력합니다.
# 변환 공식: pct = (DRY - raw) / (DRY - WET) * 100
#
# 캘리브레이션 방법:
#   ADC_DRY : 센서를 공기 중(완전 건조)에 뒀을 때 읽히는 값 → 0%
#   ADC_WET : 센서를 물에 담갔을 때 읽히는 값              → 100%
#
# 현재 데이터(2638~2644)를 기준으로 실측 캘리브레이션 후 아래 값을 수정하세요.
# ─────────────────────────────────────────────────────────────────────────────
ADC_DRY = 3500   # 건조 기준값 (공기 중 ADC 최대값) — 실측 후 수정
ADC_WET = 1200   # 포화 기준값 (물 속 ADC 최소값)   — 실측 후 수정


def adc_to_soil_pct(raw: float) -> float:
    """
    원시 ADC 값을 토양 수분 % (0.0 ~ 100.0)로 변환합니다.
    캘리브레이션 범위 밖의 값은 0 또는 100으로 클리핑합니다.

    변환 공식: pct = (ADC_DRY - raw) / (ADC_DRY - ADC_WET) * 100
    """
    if ADC_DRY == ADC_WET:
        return 0.0
    pct = (ADC_DRY - raw) / (ADC_DRY - ADC_WET) * 100.0
    return round(max(0.0, min(100.0, pct)), 2)  # 0~100 클리핑

# ─────────────────────────────────────────────────────────────────────────────


def safe_float(value: str):
    """
    문자열을 float으로 변환합니다.
    빈 값, NaN, Inf이면 None을 반환합니다.
    """
    if value is None or str(value).strip() == "":
        return None
    try:
        v = float(str(value).strip())
        if math.isnan(v) or math.isinf(v):
            return None
        return v
    except (ValueError, TypeError):
        return None


def parse_timestamp(value: str) -> str:
    """
    다양한 날짜/시간 형식을 ISO-8601 문자열로 변환합니다.
    지원 형식:
        2026-03-02T00:27:35.977Z  ← IoT 장치 UTC 포맷 (밀리초 + Z)
        2026-03-15T10:20:00
        2026-03-15 10:20:00
        2026-03-15 10:20
        20260315102000
    """
    value = str(value).strip()

    # Z(UTC) 접미사 + 밀리초 처리: "2026-03-02T00:27:35.977Z"
    if value.endswith("Z"):
        value = value[:-1]  # Z 제거
        # 밀리초가 포함된 경우
        formats_with_ms = ["%Y-%m-%dT%H:%M:%S.%f", "%Y-%m-%dT%H:%M:%S"]
        for fmt in formats_with_ms:
            try:
                return datetime.strptime(value, fmt).isoformat()
            except ValueError:
                continue

    formats = [
        "%Y-%m-%dT%H:%M:%S.%f",
        "%Y-%m-%dT%H:%M:%S",
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y%m%d%H%M%S",
        "%Y-%m-%dT%H:%M",
    ]
    for fmt in formats:
        try:
            return datetime.strptime(value, fmt).isoformat()
        except ValueError:
            continue
    raise ValueError(f"타임스탬프 파싱 실패: '{value}' — COLUMN_MAP의 timestamp 컬럼을 확인하세요.")


def read_csv(filepath: str) -> list[dict]:
    """
    CSV 파일을 읽어 레코드 리스트로 변환합니다.
    COLUMN_MAP에 따라 컬럼명을 매핑합니다.
    """
    records = []
    errors  = 0

    with open(filepath, encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)

        # 컬럼 존재 여부 확인
        headers = reader.fieldnames or []
        for sys_field, csv_col in COLUMN_MAP.items():
            if sys_field in ("sensor_id", "timestamp") and csv_col not in headers:
                logger.error(
                    "필수 컬럼 '%s'을 찾을 수 없습니다. "
                    "파일의 실제 컬럼명: %s",
                    csv_col, headers
                )
                logger.error("COLUMN_MAP을 수정하거나 CSV 헤더를 확인하세요.")
                sys.exit(1)

        for line_num, row in enumerate(reader, start=2):
            try:
                # 원시 ADC soil_moisture → % 변환 (파생변수)
                raw_sm = safe_float(row.get(COLUMN_MAP.get("soil_moisture", "")))
                sm_pct = adc_to_soil_pct(raw_sm) if raw_sm is not None else None

                record = {
                    "sensor_id":     row.get(COLUMN_MAP["sensor_id"], "").strip(),
                    "timestamp":     parse_timestamp(row.get(COLUMN_MAP["timestamp"], "")),
                    "soil_moisture": sm_pct,        # ADC → % 변환된 파생값 (0~100)
                    "temperature":   safe_float(row.get(COLUMN_MAP.get("temperature", ""))),
                    "humidity":      safe_float(row.get(COLUMN_MAP.get("humidity", ""))),
                    "light":         safe_float(row.get(COLUMN_MAP.get("light", ""))),
                }

                if not record["sensor_id"]:
                    logger.warning("  줄 %d: sensor_id가 비어있어 건너뜁니다.", line_num)
                    errors += 1
                    continue

                # None인 필드 제거 (API 전송 페이로드 최소화)
                record = {k: v for k, v in record.items() if v is not None}

                # sensor_id, timestamp는 필수
                if "sensor_id" not in record or "timestamp" not in record:
                    errors += 1
                    continue

                records.append(record)

            except ValueError as e:
                logger.warning("  줄 %d 파싱 오류 (건너뜀): %s", line_num, e)
                errors += 1

    logger.info("CSV 읽기 완료 — 유효: %d건, 오류: %d건", len(records), errors)
    return records


def send_batch(records: list[dict], base_url: str, dry_run: bool) -> tuple[int, int]:
    """
    레코드 리스트를 BATCH_SIZE 단위로 나눠 API로 전송합니다.
    dry_run=True이면 실제 전송 없이 첫 5건만 출력합니다.
    """
    # 1. dry_run이면 첫 5건 출력 후 반환
    if dry_run:
        logger.info("[DRY RUN] 실제 전송 없이 처음 5건만 출력합니다:")
        for r in records[:5]:
            print("  ", json.dumps(r, ensure_ascii=False))
        return 0, 0

    url      = f"{base_url}/sensor-data/batch"
    total_ok = 0
    total_ng = 0

    # 2. BATCH_SIZE 단위로 배치 분할
    total_batches = (len(records) + BATCH_SIZE - 1) // BATCH_SIZE
    for i in range(0, len(records), BATCH_SIZE):
        batch     = records[i : i + BATCH_SIZE]
        batch_num = i // BATCH_SIZE + 1

        # 3. 각 배치 JSON 직렬화 후 POST 요청 생성
        body = json.dumps(batch, ensure_ascii=False).encode("utf-8")
        req = Request(
            url,
            data    = body,
            headers = {"Content-Type": "application/json"},
            method  = "POST",
        )

        try:
            with urlopen(req, timeout=30) as resp:
                # 4. 응답 파싱 → 수락/거부 건수 누적
                result   = json.loads(resp.read().decode("utf-8"))
                accepted = result.get("accepted", 0)
                rejected = result.get("rejected", 0)
                total_ok += accepted
                total_ng += rejected

                logger.info(
                    "  배치 %d/%d — 수락: %d, 거부: %d",
                    batch_num, total_batches, accepted, rejected
                )

                for detail in result.get("rejected_details", []):
                    logger.warning(
                        "    거부: sensor=%s, 사유=%s",
                        detail.get("sensor_id"), detail.get("reason")
                    )

        # 5. HTTP 오류 / 연결 실패 각각 처리
        except HTTPError as e:
            body_text = e.read().decode("utf-8", errors="replace")
            logger.error("  배치 %d HTTP %d 오류: %s", batch_num, e.code, body_text)
            total_ng += len(batch)

        except URLError as e:
            logger.error(
                "  서버 연결 실패: %s\n"
                "  서버가 실행 중인지 확인하세요: python scripts/run_server.py",
                e.reason
            )
            sys.exit(1)

    return total_ok, total_ng


def main():
    parser = argparse.ArgumentParser(description="센서 데이터 CSV 임포트")
    parser.add_argument("filepath",         help="임포트할 CSV 파일 경로")
    parser.add_argument("--host",  default="localhost", help="서버 호스트 (기본: localhost)")
    parser.add_argument("--port",  default=6500, type=int, help="서버 포트 (기본: 6500)")
    parser.add_argument("--dry-run", action="store_true",
                        help="실제 전송 없이 파싱 결과만 확인")
    args = parser.parse_args()

    if not os.path.isfile(args.filepath):
        logger.error("파일을 찾을 수 없습니다: %s", args.filepath)
        sys.exit(1)

    base_url = f"http://{args.host}:{args.port}"
    logger.info("대상 서버: %s", base_url)
    logger.info("파일 읽는 중: %s", args.filepath)

    records = read_csv(args.filepath)
    if not records:
        logger.error("투입할 유효한 데이터가 없습니다.")
        sys.exit(1)

    logger.info("총 %d건 투입 시작 (배치 크기: %d)", len(records), BATCH_SIZE)
    ok, ng = send_batch(records, base_url, args.dry_run)

    if not args.dry_run:
        logger.info("=" * 50)
        logger.info("완료 — 성공: %d건, 실패: %d건", ok, ng)
        if ng > 0:
            logger.warning(
                "실패 건수가 있습니다. 센서 ID가 setup_jeju_farm.py에 등록된 ID와 "
                "일치하는지 확인하세요."
            )
        else:
            logger.info("모든 데이터가 정상 투입되었습니다.")
            logger.info("대시보드: %s", base_url)


if __name__ == "__main__":
    main()
