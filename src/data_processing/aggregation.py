"""
SmartFarm GeoAI Platform — 시계열 집계(Aggregation) 파이프라인

정제된 센서 데이터를 세 가지 시간 해상도로 집계하여 DB에 저장합니다:
  - 1분 평균  (interval_minutes = 1)
  - 10분 평균 (interval_minutes = 10)
  - 1시간 평균 (interval_minutes = 60)

[버그 수정 이력]
  - _bucket_df: agg_cols가 비어있을 때 IndexError 방지 (guard 추가)
  - reading_count: 집계 컬럼 없을 때 0으로 안전 처리
"""

import logging
from typing import Literal, Optional

import pandas as pd
from sqlalchemy.orm import Session

from src.database.db_models import AggregatedData, get_session

logger = logging.getLogger(__name__)

# 지원하는 집계 간격 (키: 파라미터 이름, 값: 분 수)
INTERVALS: dict[str, int] = {
    "1min":  1,
    "10min": 10,
    "1hour": 60,
}

# 집계 대상 센서 컬럼 목록
SENSOR_COLUMNS = ["soil_moisture", "temperature", "humidity", "light", "growth_index"]


# ─────────────────────────────────────────────────────────────────────────────
# 내부 헬퍼: 시간 버킷으로 리샘플링
# ─────────────────────────────────────────────────────────────────────────────

def _bucket_df(df: pd.DataFrame, interval_minutes: int) -> pd.DataFrame:
    """
    DataFrame을 interval_minutes 단위 버킷으로 리샘플링하여
    각 버킷의 평균을 계산합니다.

    센서별(sensor_id)로 독립 리샘플링합니다.

    [버그 수정]
      - agg_cols가 비어있으면 빈 DataFrame 반환 (IndexError 방지)
      - reading_count 계산 시 사용할 컬럼이 없을 경우 0으로 안전 처리

    Args:
        df:               'timestamp' 컬럼과 센서 컬럼을 포함한 DataFrame
        interval_minutes: 집계 단위 (분)

    Returns:
        (sensor_id, bucket_start) 기준으로 집계된 DataFrame
    """
    df = df.copy()
    df["timestamp"] = pd.to_datetime(df["timestamp"])

    # DataFrame에 실제 존재하는 센서 컬럼만 집계 대상으로 선택
    agg_cols = [c for c in SENSOR_COLUMNS if c in df.columns]

    # ── [버그 수정] 집계할 컬럼이 없으면 빈 DataFrame 반환 ──────────────────
    if not agg_cols:
        logger.warning("_bucket_df: 집계할 센서 컬럼이 없습니다.")
        return pd.DataFrame()

    # pandas 2.x 권장 리샘플 규칙 문자열 (예: "10min", "60min")
    rule = f"{interval_minutes}min"

    df = df.set_index("timestamp")

    if "sensor_id" in df.columns:
        # 센서별로 독립 리샘플링
        buckets = []
        for sensor_id, group in df.groupby("sensor_id"):
            # 숫자 컬럼만 추출하여 리샘플
            numeric = group[[c for c in agg_cols if c in group.columns]]
            resampled = numeric.resample(rule).mean()
            resampled["sensor_id"] = sensor_id

            # 버킷별 원시 측정 횟수 계산
            if agg_cols:
                # 첫 번째 컬럼의 non-NaN 개수를 reading_count로 사용
                count_col = agg_cols[0]
                if count_col in group.columns:
                    resampled["reading_count"] = (
                        group[[count_col]].resample(rule).count().iloc[:, 0]
                    )
                else:
                    resampled["reading_count"] = 0
            else:
                resampled["reading_count"] = 0

            resampled.index.name = "bucket_start"
            buckets.append(resampled.reset_index())

        # 모든 센서 결과를 하나로 합침
        return pd.concat(buckets, ignore_index=True) if buckets else pd.DataFrame()
    else:
        # sensor_id 컬럼이 없는 경우 전체를 단일 그룹으로 집계
        resampled = df[agg_cols].resample(rule).mean()
        resampled.index.name = "bucket_start"
        return resampled.reset_index()


# ─────────────────────────────────────────────────────────────────────────────
# 공개 집계 함수
# ─────────────────────────────────────────────────────────────────────────────

def aggregate(
    df: pd.DataFrame,
    interval: Literal["1min", "10min", "1hour"] = "10min",
) -> pd.DataFrame:
    """
    정제된 센서 데이터를 지정된 시간 간격으로 집계합니다.

    Args:
        df:       정제된 센서 DataFrame
        interval: 집계 간격 ('1min' | '10min' | '1hour')

    Returns:
        집계된 DataFrame (버킷 평균값 + interval_minutes 컬럼 포함)
    """
    minutes = INTERVALS[interval]
    result  = _bucket_df(df, minutes)

    if result.empty:
        return result

    result["interval_minutes"] = minutes
    logger.info(
        "집계 완료: 원시 %d행 → %d버킷 (%d분 간격).",
        len(df), len(result), minutes,
    )
    return result


def aggregate_all_intervals(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    """
    지원하는 모든 집계 간격(1분/10분/1시간)의 결과를 딕셔너리로 반환합니다.

    Returns:
        {'1min': DataFrame, '10min': DataFrame, '1hour': DataFrame}
    """
    return {interval: aggregate(df, interval) for interval in INTERVALS}  # type: ignore[arg-type]


# ─────────────────────────────────────────────────────────────────────────────
# DB 저장 함수
# ─────────────────────────────────────────────────────────────────────────────

def save_aggregations(df: pd.DataFrame, db: Optional[Session] = None) -> int:
    """
    집계된 DataFrame을 aggregated_data 테이블에 저장합니다.

    Args:
        df: aggregate() 반환값 (sensor_id, bucket_start, interval_minutes 필수)
        db: 기존 세션 (None이면 새 세션 생성)

    Returns:
        저장된 레코드 수
    """
    close_after = db is None
    if db is None:
        db = get_session()

    # 필수 컬럼 확인
    required = {"sensor_id", "bucket_start", "interval_minutes"}
    if not required.issubset(df.columns):
        raise ValueError(f"DataFrame에 필수 컬럼이 없습니다: {required}")

    records = []
    for _, row in df.iterrows():
        # pandas Series.get()은 없는 키에 기본값 반환
        record = AggregatedData(
            sensor_id        = row["sensor_id"],
            bucket_start     = row["bucket_start"],
            interval_minutes = int(row["interval_minutes"]),
            avg_soil_moisture = row.get("soil_moisture"),
            avg_temperature  = row.get("temperature"),
            avg_humidity     = row.get("humidity"),
            avg_light        = row.get("light"),
            avg_growth_index = row.get("growth_index"),
            reading_count    = int(row.get("reading_count", 0)),
        )
        records.append(record)

    # 일괄 저장 (개별 INSERT보다 빠름)
    db.bulk_save_objects(records)
    db.commit()

    if close_after:
        db.close()

    logger.info("집계 데이터 %d건 DB 저장 완료.", len(records))
    return len(records)


# ─────────────────────────────────────────────────────────────────────────────
# 전체 파이프라인 실행 함수
# ─────────────────────────────────────────────────────────────────────────────

def run_pipeline(df: pd.DataFrame) -> dict[str, int]:
    """
    모든 집계 간격을 계산하고 DB에 저장하는 통합 파이프라인.

    Returns:
        {'1min': 저장수, '10min': 저장수, '1hour': 저장수}
    """
    counts: dict[str, int] = {}
    db = get_session()
    try:
        for interval, agg_df in aggregate_all_intervals(df).items():
            if agg_df.empty:
                counts[interval] = 0
                continue
            counts[interval] = save_aggregations(agg_df, db=db)
    finally:
        db.close()
    return counts
