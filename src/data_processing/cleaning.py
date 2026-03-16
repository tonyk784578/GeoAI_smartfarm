"""
SmartFarm GeoAI Platform — 센서 데이터 정제(Cleaning) 파이프라인

원시 센서 데이터를 분석에 사용할 수 있도록 다음 단계로 정제합니다:
  1. 모든 센서 값이 NaN인 행 삭제
  2. 물리적으로 불가능한 범위 밖의 값을 허용 범위로 클리핑
  3. 짧은 결측 구간을 선형 보간으로 채움
  4. IQR 방식으로 통계적 이상치 행 플래그

[버그 수정 이력]
  - drop_all_null_rows: DataFrame에 없는 컬럼 접근 시 KeyError 방지
  - flag_iqr_outliers: 존재하는 컬럼만 순회하도록 수정
"""

import logging
from dataclasses import dataclass
from typing import Optional

import numpy as np
import pandas as pd

logger = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# 센서 채널별 물리적 허용 범위
# ─────────────────────────────────────────────────────────────────────────────
BOUNDS: dict[str, tuple[float, float]] = {
    "soil_moisture": (0.0, 100.0),    # 토양 수분 (% VWC)
    "temperature":   (-40.0, 80.0),   # 기온 (°C) — 센서 동작 범위
    "humidity":      (0.0, 100.0),    # 상대 습도 (% RH)
    "light":         (0.0, 150_000.0),# 광도 (lux, 직사 햇빛 ≈ 100,000 lux)
}

# 존재하는 컬럼만 처리하기 위해 key 목록을 리스트로 보관
ALL_SENSOR_COLUMNS = list(BOUNDS.keys())


def _available_columns(df: pd.DataFrame) -> list[str]:
    """
    DataFrame에 실제로 존재하는 센서 컬럼만 반환합니다.
    없는 컬럼에 접근하면 KeyError가 발생하므로 이를 방지합니다.
    """
    return [col for col in ALL_SENSOR_COLUMNS if col in df.columns]


# ─────────────────────────────────────────────────────────────────────────────
# 정제 결과 리포트 (dataclass)
# ─────────────────────────────────────────────────────────────────────────────

@dataclass
class CleaningReport:
    """데이터 정제 파이프라인 실행 결과 요약."""
    total_rows_in:       int  # 입력 행 수
    null_rows_dropped:   int  # 전체 NaN 행 삭제 수
    clipped_cells:       int  # 범위 클리핑된 셀 수
    outlier_rows_flagged: int  # 이상치로 플래그된 행 수
    total_rows_out:      int  # 출력 행 수


# ─────────────────────────────────────────────────────────────────────────────
# 단계 1: 모든 센서 값이 NaN인 행 삭제
# ─────────────────────────────────────────────────────────────────────────────

def drop_all_null_rows(df: pd.DataFrame) -> pd.DataFrame:
    """
    모든 센서 채널이 NaN인 행을 삭제합니다.
    하나라도 유효한 값이 있으면 보존합니다.

    [버그 수정] DataFrame에 없는 컬럼에 접근하면 KeyError가 발생합니다.
    존재하는 컬럼만 필터링하여 안전하게 처리합니다.
    """
    cols = _available_columns(df)
    if not cols:
        # 처리할 센서 컬럼이 없으면 원본 반환
        logger.warning("drop_all_null_rows: 센서 컬럼을 찾을 수 없습니다.")
        return df

    # 모든 센서 값이 결측인 행에 True 마스크 생성
    mask = df[cols].isnull().all(axis=1)
    dropped = int(mask.sum())
    if dropped:
        logger.info("전체 NaN 행 %d건 삭제.", dropped)
    return df[~mask].copy()


# ─────────────────────────────────────────────────────────────────────────────
# 단계 2: 물리적 범위 클리핑
# ─────────────────────────────────────────────────────────────────────────────

def clip_to_bounds(df: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """
    각 센서 채널 값을 물리적 허용 범위 [lo, hi]로 클리핑합니다.
    범위를 벗어난 값은 경계값으로 대체됩니다.

    Returns:
        (정제된 DataFrame, 클리핑된 셀 수)
    """
    df = df.copy()
    clipped_count = 0

    for col, (lo, hi) in BOUNDS.items():
        if col not in df.columns:
            continue  # 존재하지 않는 컬럼은 건너뜀
        before = df[col].copy()
        df[col] = df[col].clip(lower=lo, upper=hi)
        # NaN 비교 오류를 피하기 위해 fillna 후 비교
        changed = ((df[col] != before) & before.notna()).sum()
        clipped_count += int(changed)

    if clipped_count:
        logger.info("범위 초과 값 %d셀 클리핑.", clipped_count)
    return df, clipped_count


# ─────────────────────────────────────────────────────────────────────────────
# 단계 3: 결측값 선형 보간
# ─────────────────────────────────────────────────────────────────────────────

def interpolate_missing(
    df: pd.DataFrame,
    method: str = "linear",
    limit: int = 3,
) -> pd.DataFrame:
    """
    짧은 결측 구간(연속 NaN ≤ `limit`개)을 선형 보간으로 채웁니다.
    limit을 초과하는 긴 결측 구간은 NaN으로 남겨 가짜 데이터 생성을 방지합니다.

    센서별로 독립 보간합니다 (sensor_id 그룹 기준).
    """
    df = df.copy()
    cols = _available_columns(df)
    if not cols:
        return df

    if "sensor_id" in df.columns:
        # 각 센서별로 시간 순서대로 정렬 후 보간
        df = df.sort_values(["sensor_id", "timestamp"])
        df[cols] = (
            df.groupby("sensor_id")[cols]
            .transform(lambda s: s.interpolate(method=method, limit=limit))
        )
    else:
        df[cols] = df[cols].interpolate(method=method, limit=limit)
    return df


# ─────────────────────────────────────────────────────────────────────────────
# 단계 4: IQR 방식 이상치 플래그
# ─────────────────────────────────────────────────────────────────────────────

def flag_iqr_outliers(
    df: pd.DataFrame,
    multiplier: float = 3.0,
    group_by: Optional[str] = "sensor_id",
) -> tuple[pd.DataFrame, int]:
    """
    IQR(사분위 범위) 방식으로 이상치를 플래그합니다.

    이상치 기준: [Q1 - k*IQR, Q3 + k*IQR] 범위를 벗어나는 값.
    multiplier=3.0은 매우 느슨한 기준으로, 극단적 이상치만 잡습니다.

    센서별로 그룹화하여 각 센서의 분포를 독립적으로 평가합니다.

    Returns:
        (is_outlier 컬럼이 추가된 DataFrame, 이상치 행 수)
    """
    df = df.copy()
    df["is_outlier"] = False

    cols = _available_columns(df)  # [버그 수정] 존재하는 컬럼만 처리

    def _flag_group(group: pd.DataFrame) -> pd.DataFrame:
        """그룹 내에서 IQR 이상치를 플래그합니다."""
        for col in cols:
            q1  = group[col].quantile(0.25)
            q3  = group[col].quantile(0.75)
            iqr = q3 - q1
            if iqr == 0:
                # 상수 시계열은 IQR=0이라 이상치 판별 불가, 건너뜀
                continue
            lo = q1 - multiplier * iqr
            hi = q3 + multiplier * iqr
            group["is_outlier"] |= (group[col] < lo) | (group[col] > hi)
        return group

    if group_by and group_by in df.columns:
        df = df.groupby(group_by, group_keys=False).apply(_flag_group)
    else:
        df = _flag_group(df)

    n_outliers = int(df["is_outlier"].sum())
    if n_outliers:
        logger.info("IQR 이상치 %d행 플래그.", n_outliers)
    return df, n_outliers


# ─────────────────────────────────────────────────────────────────────────────
# 통합 정제 함수
# ─────────────────────────────────────────────────────────────────────────────

def clean(
    df: pd.DataFrame,
    remove_outliers: bool = False,
    interpolate: bool = True,
) -> tuple[pd.DataFrame, CleaningReport]:
    """
    전체 데이터 정제 파이프라인을 실행합니다.

    실행 순서:
      1. 전체 NaN 행 삭제
      2. 물리적 범위 클리핑
      3. 결측값 선형 보간 (선택)
      4. IQR 이상치 플래그
      5. 이상치 삭제 (선택)

    Args:
        df:               원시 센서 DataFrame
        remove_outliers:  True이면 이상치 행을 삭제, False이면 플래그만 표시
        interpolate:      True이면 짧은 결측 구간 보간 수행

    Returns:
        (정제된 DataFrame, CleaningReport 요약)
    """
    total_in = len(df)

    # 1단계: 전체 NaN 행 삭제
    df = drop_all_null_rows(df)
    null_dropped = total_in - len(df)

    # 2단계: 물리적 범위 클리핑
    df, clipped = clip_to_bounds(df)

    # 3단계: 결측값 보간 (선택)
    if interpolate:
        df = interpolate_missing(df)

    # 4단계: IQR 이상치 플래그
    df, n_outliers = flag_iqr_outliers(df)

    # 5단계: 이상치 행 삭제 (선택)
    if remove_outliers:
        df = df[~df["is_outlier"]].copy()
        logger.info("이상치 %d행 삭제.", n_outliers)

    report = CleaningReport(
        total_rows_in       = total_in,
        null_rows_dropped   = null_dropped,
        clipped_cells       = clipped,
        outlier_rows_flagged = n_outliers,
        total_rows_out      = len(df),
    )
    return df, report
