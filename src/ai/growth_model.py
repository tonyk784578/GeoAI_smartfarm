"""
SmartFarm GeoAI Platform — 작물 생장 지수 예측 모듈

RandomForest 회귀 모델로 현재 센서 환경을 기반으로
작물 생장 지수(growth_index, 0~100)와 환경 상태(Good/Normal/Stress)를 계산합니다.

학습 데이터가 없을 때는 농업 문헌 기반의 규칙 기반(heuristic) 방법으로 폴백합니다.
충분한 실제 데이터가 쌓이면 전문가 레이블로 재학습해 정확도를 높이세요.
"""

import logging
import os
import pickle
from pathlib import Path
from typing import Literal, Optional

import numpy as np
import pandas as pd
from sklearn.ensemble import RandomForestRegressor
from sklearn.preprocessing import StandardScaler

logger = logging.getLogger(__name__)

# 모델 저장 디렉터리
MODEL_DIR = Path(os.getenv("MODEL_DIR", "data/models"))
MODEL_DIR.mkdir(parents=True, exist_ok=True)

# 생장 지수 계산에 사용하는 센서 특징
FEATURE_COLUMNS = ["soil_moisture", "temperature", "humidity", "light"]

# 환경 상태 판별 임계값
STATUS_GOOD   = 70.0  # growth_index >= 70 → Good  (양호)
STATUS_NORMAL = 40.0  # 40 <= growth_index < 70 → Normal (보통)
                      # growth_index < 40 → Stress (스트레스)

# 환경 상태 타입 힌트
EnvironmentStatus = Literal["Good", "Normal", "Stress"]


def index_to_status(index: float) -> EnvironmentStatus:
    """생장 지수(0~100)를 환경 상태 문자열로 변환합니다."""
    if index >= STATUS_GOOD:
        return "Good"
    elif index >= STATUS_NORMAL:
        return "Normal"
    else:
        return "Stress"


# ─────────────────────────────────────────────────────────────────────────────
# 규칙 기반 생장 지수 (ML 모델 없을 때 폴백)
# ─────────────────────────────────────────────────────────────────────────────

def _rule_based_growth_index(row: pd.Series) -> float:
    """
    농업 문헌 기반의 규칙으로 생장 지수를 계산합니다.

    각 센서 채널별 최적 범위:
      - 토양 수분 (가중치 35%): 40~70% VWC 최적
      - 기온      (가중치 30%): 15~30°C 최적
      - 습도      (가중치 20%): 50~80% RH 최적
      - 광도      (가중치 15%): 50,000 lux에서 포화

    최적 범위를 벗어날수록 선형적으로 점수가 감소합니다.
    """
    score = 0.0
    weights = {
        "soil_moisture": 0.35,
        "temperature":   0.30,
        "humidity":      0.20,
        "light":         0.15,
    }

    # ── 토양 수분 점수 (0~100) ────────────────────────────────────────────────
    sm = row.get("soil_moisture")
    if pd.notna(sm):
        if 40 <= sm <= 70:
            sm_score = 100.0                              # 최적 구간
        elif sm < 40:
            sm_score = max(0.0, 100.0 - (40 - sm) * 3)  # 건조할수록 감소
        else:
            sm_score = max(0.0, 100.0 - (sm - 70) * 3)  # 과습일수록 감소
        score += weights["soil_moisture"] * sm_score

    # ── 기온 점수 (0~100) ─────────────────────────────────────────────────────
    temp = row.get("temperature")
    if pd.notna(temp):
        if 15 <= temp <= 30:
            t_score = 100.0
        elif temp < 15:
            t_score = max(0.0, 100.0 - (15 - temp) * 5)  # 저온일수록 감소
        else:
            t_score = max(0.0, 100.0 - (temp - 30) * 5)  # 고온일수록 감소
        score += weights["temperature"] * t_score

    # ── 습도 점수 (0~100) ─────────────────────────────────────────────────────
    hum = row.get("humidity")
    if pd.notna(hum):
        if 50 <= hum <= 80:
            h_score = 100.0
        elif hum < 50:
            h_score = max(0.0, 100.0 - (50 - hum) * 2)
        else:
            h_score = max(0.0, 100.0 - (hum - 80) * 2)
        score += weights["humidity"] * h_score

    # ── 광도 점수 (0~100): 50,000 lux에서 포화 ────────────────────────────────
    light = row.get("light")
    if pd.notna(light):
        l_score = min(100.0, (light / 50_000.0) * 100)
        score += weights["light"] * l_score

    return round(score, 2)


# ─────────────────────────────────────────────────────────────────────────────
# RandomForest 생장 지수 예측 모델
# ─────────────────────────────────────────────────────────────────────────────

class CropGrowthModel:
    """
    RandomForest 회귀로 작물 생장 지수(0~100)를 예측하는 모델.

    학습 레이블이 없을 때는 _rule_based_growth_index()로
    합성 레이블(pseudo-label)을 생성하여 부트스트랩 학습합니다.
    실제 농업 전문가 레이블이 쌓이면 재학습하여 정확도를 높이세요.
    """

    def __init__(
        self,
        n_estimators: int = 200,   # 트리 개수 (많을수록 안정적)
        max_depth:    int = 10,    # 트리 최대 깊이 (과적합 방지)
        random_state: int = 42,    # 재현성 시드
    ):
        self.model = RandomForestRegressor(
            n_estimators = n_estimators,
            max_depth    = max_depth,
            random_state = random_state,
            n_jobs       = -1,     # 모든 CPU 코어 활용
        )
        self.scaler     = StandardScaler()
        self._is_fitted = False

    # ─────────────────────────────────────────────────────────────────────────
    # 합성 레이블 생성
    # ─────────────────────────────────────────────────────────────────────────

    @staticmethod
    def generate_synthetic_labels(df: pd.DataFrame) -> pd.Series:
        """
        규칙 기반 함수로 합성 학습 레이블을 생성합니다.
        실제 레이블 없이 모델을 부트스트랩할 때 사용합니다.
        """
        return df.apply(_rule_based_growth_index, axis=1)

    # ─────────────────────────────────────────────────────────────────────────
    # 학습
    # ─────────────────────────────────────────────────────────────────────────

    def fit(
        self,
        df: pd.DataFrame,
        labels: Optional[pd.Series] = None,
    ) -> "CropGrowthModel":
        """
        RandomForest를 학습합니다.

        Args:
            df:     센서 측정값 DataFrame (특징 행렬)
            labels: 생장 지수 레이블(0~100). None이면 합성 레이블 자동 생성
        """
        if labels is None:
            logger.info("레이블 없음 → 규칙 기반 합성 레이블 생성.")
            labels = self.generate_synthetic_labels(df)

        X = self._prepare_features(df, fit_scaler=True)
        self.model.fit(X, labels.values)
        self._is_fitted = True
        logger.info("CropGrowthModel 학습 완료 (샘플 수: %d).", len(X))
        return self

    # ─────────────────────────────────────────────────────────────────────────
    # 예측
    # ─────────────────────────────────────────────────────────────────────────

    def predict(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        생장 지수와 환경 상태를 예측합니다.

        학습된 모델이 없으면 규칙 기반 폴백을 사용합니다.

        Returns:
            'growth_index'와 'environment_status' 컬럼이 추가된 DataFrame
        """
        df = df.copy()

        if self._is_fitted:
            # ML 모델 예측 (0~100으로 클리핑)
            X       = self._prepare_features(df, fit_scaler=False)
            indices = np.clip(self.model.predict(X), 0, 100)
        else:
            # 규칙 기반 폴백
            logger.warning("모델 미학습 → 규칙 기반 생장 지수 사용.")
            indices = df.apply(_rule_based_growth_index, axis=1).values

        df["growth_index"]       = np.round(indices, 2)
        df["environment_status"] = df["growth_index"].apply(index_to_status)
        return df

    # ─────────────────────────────────────────────────────────────────────────
    # 모델 저장/불러오기
    # ─────────────────────────────────────────────────────────────────────────

    def save(self, name: str = "growth_model") -> Path:
        """모델과 스케일러를 pickle 파일로 저장합니다."""
        path = MODEL_DIR / f"{name}.pkl"
        with open(path, "wb") as f:
            pickle.dump({
                "model":  self.model,
                "scaler": self.scaler,
                "fitted": self._is_fitted,
            }, f)
        logger.info("생장 모델 저장: %s", path)
        return path

    @classmethod
    def load(cls, name: str = "growth_model") -> "CropGrowthModel":
        """저장된 파일에서 모델을 복원합니다."""
        path = MODEL_DIR / f"{name}.pkl"
        if not path.exists():
            raise FileNotFoundError(f"저장된 생장 모델 없음: {path}")
        with open(path, "rb") as f:
            data = pickle.load(f)
        instance            = cls()
        instance.model      = data["model"]
        instance.scaler     = data["scaler"]
        instance._is_fitted = data["fitted"]
        logger.info("생장 모델 로드: %s", path)
        return instance

    # ─────────────────────────────────────────────────────────────────────────
    # 내부 헬퍼: 특징 행렬 준비
    # ─────────────────────────────────────────────────────────────────────────

    def _prepare_features(self, df: pd.DataFrame, fit_scaler: bool) -> np.ndarray:
        """
        DataFrame에서 특징 행렬을 추출하고 표준화합니다.
        결측값은 중앙값으로 대체합니다.
        """
        available = [c for c in FEATURE_COLUMNS if c in df.columns]
        X = df[available].copy()
        for col in available:
            median = X[col].median()
            X[col] = X[col].fillna(median if not pd.isna(median) else 0.0)
        X_arr = X.values.astype(float)
        if fit_scaler:
            return self.scaler.fit_transform(X_arr)
        return self.scaler.transform(X_arr)


# ─────────────────────────────────────────────────────────────────────────────
# 편의 함수 — 단일 호출로 생장 지수 계산
# ─────────────────────────────────────────────────────────────────────────────

def calculate_growth_index(
    df: pd.DataFrame,
    model_name:       str  = "growth_model",
    train_if_missing: bool = True,
) -> pd.DataFrame:
    """
    저장된 ML 모델로 생장 지수를 계산합니다.
    모델이 없으면 현재 데이터로 학습하거나 규칙 기반 폴백을 사용합니다.

    Args:
        df:               센서 측정값 DataFrame
        model_name:       모델 파일 이름
        train_if_missing: True → 모델 없을 때 합성 레이블로 학습 후 저장

    Returns:
        'growth_index', 'environment_status' 컬럼이 추가된 DataFrame
    """
    # 1. 저장된 ML 모델 로드 시도
    try:
        model = CropGrowthModel.load(model_name)
    except FileNotFoundError:
        if train_if_missing:
            # 2. 모델 없고 train_if_missing=True → 합성 레이블로 학습 후 저장
            logger.info("저장된 모델 없음 → 합성 레이블로 새 모델 학습.")
            model = CropGrowthModel()
            model.fit(df)
            model.save(model_name)
        else:
            # 3. 모델 없고 train_if_missing=False → 규칙 기반 폴백 (저장 안 함)
            logger.info("저장된 모델 없음 → 규칙 기반 폴백 사용.")
            model = CropGrowthModel()

    # 4. 생장 지수 예측 및 반환
    return model.predict(df)
