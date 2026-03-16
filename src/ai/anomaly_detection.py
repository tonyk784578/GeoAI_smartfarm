"""
SmartFarm GeoAI Platform — 센서 이상치 탐지 모듈

Isolation Forest 알고리즘을 사용하여 센서 측정값의 이상치를 탐지합니다.

Isolation Forest 동작 원리:
  - 데이터 포인트를 무작위로 분리(isolate)하는 트리를 반복 생성합니다.
  - 이상치는 정상값보다 더 빠르게(짧은 경로로) 분리됩니다.
  - 따라서 분리에 필요한 분기 수가 적은 포인트일수록 이상치 가능성이 높습니다.
"""

import logging
import os
import pickle
from pathlib import Path
from typing import Optional

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import StandardScaler

logger = logging.getLogger(__name__)

# 모델 파일 저장 디렉터리 (환경변수로 변경 가능)
MODEL_DIR = Path(os.getenv("MODEL_DIR", "data/models"))
MODEL_DIR.mkdir(parents=True, exist_ok=True)

# 이상치 탐지에 사용할 센서 특징(feature) 컬럼
FEATURE_COLUMNS = ["soil_moisture", "temperature", "humidity", "light"]


# ─────────────────────────────────────────────────────────────────────────────
# 이상치 탐지기 클래스
# ─────────────────────────────────────────────────────────────────────────────

class SensorAnomalyDetector:
    """
    scikit-learn IsolationForest를 래핑한 센서 이상치 탐지기.

    사용법:
        detector = SensorAnomalyDetector()
        detector.fit(train_df)          # 학습
        result_df = detector.predict(new_df)  # 예측

        detector.save()                 # 모델 저장
        detector = SensorAnomalyDetector.load()  # 모델 불러오기
    """

    def __init__(
        self,
        contamination: float = 0.05,   # 학습 데이터 내 이상치 비율 (예상값)
        n_estimators:  int   = 100,    # 트리 개수 (많을수록 정확하지만 느림)
        random_state:  int   = 42,     # 재현성을 위한 랜덤 시드
    ):
        self.contamination = contamination
        # Isolation Forest 모델 초기화
        self.model = IsolationForest(
            n_estimators  = n_estimators,
            contamination = contamination,
            random_state  = random_state,
            n_jobs        = -1,   # 모든 CPU 코어 사용
        )
        # 특징 표준화를 위한 스케일러 (평균=0, 표준편차=1)
        self.scaler    = StandardScaler()
        self._is_fitted = False  # 학습 완료 여부

    # ─────────────────────────────────────────────────────────────────────────
    # 학습
    # ─────────────────────────────────────────────────────────────────────────

    def fit(self, df: pd.DataFrame) -> "SensorAnomalyDetector":
        """
        Isolation Forest를 학습합니다.

        Args:
            df: 센서 측정값 DataFrame (결측값은 중앙값으로 대체하여 학습)
        """
        X = self._prepare_features(df, fit_scaler=True)
        self.model.fit(X)
        self._is_fitted = True
        logger.info("AnomalyDetector 학습 완료 (샘플 수: %d).", len(X))
        return self

    # ─────────────────────────────────────────────────────────────────────────
    # 예측 (이상치 탐지)
    # ─────────────────────────────────────────────────────────────────────────

    def predict(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        새 센서 데이터에 대해 이상치 여부를 예측합니다.

        Returns:
            입력 DataFrame에 두 컬럼이 추가된 결과:
              - anomaly_score : 이상치 점수 (낮을수록 이상치 가능성 높음)
              - is_anomaly    : 이상치 여부 (True/False)
        """
        if not self._is_fitted:
            raise RuntimeError("모델이 학습되지 않았습니다. fit()을 먼저 호출하세요.")

        df = df.copy()
        X  = self._prepare_features(df, fit_scaler=False)

        # IsolationForest 예측: -1=이상치, 1=정상
        raw_predictions = self.model.predict(X)
        # 결정 함수 점수: 높을수록 정상 (음수=이상치 구간)
        scores = self.model.decision_function(X)

        df["anomaly_score"] = scores
        df["is_anomaly"]    = raw_predictions == -1  # -1이면 이상치

        n_anomalies = int(df["is_anomaly"].sum())
        logger.info(
            "이상치 탐지: %d/%d 건 플래그 (%.1f%%).",
            n_anomalies, len(df), 100 * n_anomalies / max(len(df), 1),
        )
        return df

    # ─────────────────────────────────────────────────────────────────────────
    # 모델 저장/불러오기
    # ─────────────────────────────────────────────────────────────────────────

    def save(self, name: str = "anomaly_detector") -> Path:
        """모델과 스케일러를 pickle 파일로 저장합니다."""
        path = MODEL_DIR / f"{name}.pkl"
        with open(path, "wb") as f:
            pickle.dump({
                "model":  self.model,
                "scaler": self.scaler,
                "fitted": self._is_fitted,
            }, f)
        logger.info("이상치 탐지 모델 저장: %s", path)
        return path

    @classmethod
    def load(cls, name: str = "anomaly_detector") -> "SensorAnomalyDetector":
        """저장된 모델 파일에서 탐지기를 복원합니다."""
        path = MODEL_DIR / f"{name}.pkl"
        if not path.exists():
            raise FileNotFoundError(f"저장된 모델 없음: {path}")
        with open(path, "rb") as f:
            data = pickle.load(f)
        instance = cls()
        instance.model      = data["model"]
        instance.scaler     = data["scaler"]
        instance._is_fitted = data["fitted"]
        logger.info("이상치 탐지 모델 로드: %s", path)
        return instance

    # ─────────────────────────────────────────────────────────────────────────
    # 내부 헬퍼: 특징 행렬 준비
    # ─────────────────────────────────────────────────────────────────────────

    def _prepare_features(self, df: pd.DataFrame, fit_scaler: bool) -> np.ndarray:
        """
        DataFrame에서 특징 행렬(X)을 추출하고 표준화합니다.

        결측값은 해당 컬럼의 중앙값으로 채웁니다.
        fit_scaler=True이면 스케일러를 학습 데이터로 적합(fit)합니다.
        """
        # DataFrame에 존재하는 특징 컬럼만 선택
        available = [c for c in FEATURE_COLUMNS if c in df.columns]
        if not available:
            raise ValueError(f"특징 컬럼이 없습니다. 필요: {FEATURE_COLUMNS}")

        X = df[available].copy()

        # 결측값 → 중앙값으로 대체
        for col in available:
            median = X[col].median()
            X[col] = X[col].fillna(median if not pd.isna(median) else 0.0)

        X_arr = X.values.astype(float)

        # 표준화: 학습 시에는 fit_transform, 예측 시에는 transform만
        if fit_scaler:
            return self.scaler.fit_transform(X_arr)
        else:
            return self.scaler.transform(X_arr)


# ─────────────────────────────────────────────────────────────────────────────
# 편의 함수 — 단일 호출로 이상치 탐지 수행
# ─────────────────────────────────────────────────────────────────────────────

def detect_anomalies(
    df: pd.DataFrame,
    model_name:       str  = "anomaly_detector",
    train_if_missing: bool = True,
) -> pd.DataFrame:
    """
    저장된 모델로 이상치를 탐지합니다.
    저장된 모델이 없으면 현재 데이터로 학습 후 저장합니다.

    Args:
        df:               정제된 센서 DataFrame
        model_name:       모델 파일 이름 (확장자 제외)
        train_if_missing: True이면 모델이 없을 때 현재 데이터로 학습

    Returns:
        'is_anomaly', 'anomaly_score' 컬럼이 추가된 DataFrame
    """
    # 1. 저장된 모델 로드 시도
    try:
        detector = SensorAnomalyDetector.load(model_name)
    except FileNotFoundError:
        # 2. 모델 없으면 현재 데이터로 학습 후 저장
        if not train_if_missing:
            raise
        logger.warning("저장된 모델 없음 → 현재 데이터로 새 모델 학습.")
        detector = SensorAnomalyDetector()
        detector.fit(df)
        detector.save(model_name)

    # 3. 이상치 예측 및 결과 반환
    return detector.predict(df)
