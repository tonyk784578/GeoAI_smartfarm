# CLAUDE.md

이 파일은 Claude Code(claude.ai/code)가 이 저장소에서 작업할 때 참고하는 가이드입니다.

## 개발 서버 실행

**PowerShell** 에서 실행 (bash의 `VAR=value 명령어` 인라인 문법은 PowerShell에서 동작하지 않음):
```powershell
$env:PYTHONIOENCODING="utf-8"; $env:PYTHONUTF8="1"; python scripts/run_server.py --reload
```

인코딩 환경 변수는 Windows 한국어 로케일에서 발생하는 EUC-KR 디코딩 오류를 막기 위해 반드시 설정해야 합니다.

서버 옵션:

- `--reload` — 파일 변경 시 자동 재시작
- `--no-seed` — 시작 시 데모 데이터 삽입 건너뜀
- `--port PORT` — 포트 지정 (기본값: 6500)

대시보드: `http://localhost:6500` | API 문서: `http://localhost:6500/docs`

## 환경 설정

**`.env` 파일** (프로젝트 루트에 생성, 절대 커밋 금지):
```env
DATABASE_URL=postgresql://postgres:password@127.0.0.1:5432/smartfarm
MODEL_DIR=data/models
```

- `localhost` 대신 `127.0.0.1` 사용 — TCP 연결을 강제하여 Windows 소켓 오류 10022를 방지합니다.
- 비밀번호에 `@`가 포함된 경우 `%40`으로 URL 인코딩해야 합니다.

**데이터베이스 생성** (Windows에서 `psql`은 PATH에 없으므로 전체 경로 사용):
```powershell
& "C:/Program Files/PostgreSQL/18/bin/psql.exe" -U postgres -c "CREATE DATABASE smartfarm;"
& "C:/Program Files/PostgreSQL/18/bin/psql.exe" -U postgres -d smartfarm -c "CREATE EXTENSION postgis;"
```

**패키지 설치**: `pip install -r requirements.txt`

- `shapely>=2.0.6` 필수 — 구버전은 Python 3.14용 wheel이 없어 설치가 실패합니다.

## 프로젝트 구조

```
smartfarm-geoai/
├── .env                          # DB 연결 정보 (절대 커밋 금지)
├── .env.example                  # .env 작성 예시
├── requirements.txt
├── data/
│   ├── models/
│   │   ├── anomaly_detector.pkl  # IsolationForest 저장 모델
│   │   └── growth_model.pkl      # RandomForest 저장 모델
│   └── *.csv                     # 로컬 센서 데이터 파일
├── frontend/                     # FastAPI가 /static/ 으로 서빙
│   ├── index.html                # 단일 페이지 대시보드
│   ├── map.js                    # Leaflet 지도 & 센서 마커
│   └── charts.js                 # Plotly 차트 렌더링 & 탭 전환
├── scripts/
│   ├── run_server.py             # 개발 서버 실행 + 데모 데이터 시딩
│   ├── import_sensor_data.py     # CSV → DB 일괄 임포트
│   └── setup_jeju_farm.py        # 제주 농장 초기 설정 스크립트
└── src/
    ├── api/
    │   └── main.py               # FastAPI 앱 & 모든 GET 엔드포인트
    ├── ingestion/
    │   └── sensor_api.py         # POST /sensor-data, /sensor-data/batch
    ├── database/
    │   └── db_models.py          # SQLAlchemy ORM (Farm, Sensor, SensorData, AggregatedData)
    ├── ai/
    │   ├── anomaly_detection.py  # IsolationForest 이상치 탐지
    │   └── growth_model.py       # RandomForest 생장 지수 계산
    ├── geo/
    │   └── map_service.py        # GeoJSON 변환 (Leaflet용)
    ├── visualization/
    │   └── charts.py             # Plotly 차트 스펙 생성
    └── data_processing/
        ├── cleaning.py           # 이상값 제거 & 데이터 정제
        └── aggregation.py        # 1분/10분/1시간 집계
```

## 아키텍처

### 데이터 흐름

```
IoT 장치 → POST /sensor-data → sensor_api.py (유효성 검사) → sensor_data 테이블
                                                                       ↓
브라우저 → GET /growth-analysis → main.py → growth_model.py + anomaly_detection.py → 응답
브라우저 → GET /charts/{id}    → main.py → charts.py (Plotly 스펙) → Plotly.js 렌더링
브라우저 → GET /geo/sensors    → main.py → map_service.py (GeoJSON) → Leaflet.js 렌더링
```

### 모듈별 역할

| 모듈 | 역할 |
|---|---|
| `src/api/main.py` | FastAPI 앱 본체; 모든 GET 엔드포인트; `/static` → `frontend/` 마운트; lifespan에서 `init_db()` 호출 |
| `src/ingestion/sensor_api.py` | POST `/sensor-data`, `/sensor-data/batch`; Pydantic v2 유효성 검사; N+1 없는 배치 삽입 |
| `src/database/db_models.py` | ORM 모델 (`Farm`, `Sensor`, `SensorData`, `AggregatedData`); 싱글톤 엔진; `init_db()` / `get_session()` |
| `src/ai/anomaly_detection.py` | 센서별 IsolationForest; 모델은 `data/models/anomaly_detector.pkl`에 저장 |
| `src/ai/growth_model.py` | RandomForest 생장 지수(0~100); 기준: Good ≥70, Normal 40~69, Stress <40 |
| `src/geo/map_service.py` | ORM 행을 Leaflet용 GeoJSON FeatureCollection으로 변환 |
| `src/visualization/charts.py` | Plotly JSON 스펙 생성 (trend, multi, growth, daily, weekly); `charts.js`에서 소비 |
| `src/data_processing/cleaning.py` | 이상값 제거 & 정제; API에 연결되지 않고 직접 호출 방식 |
| `src/data_processing/aggregation.py` | `aggregated_data` 테이블에 1분/10분/1시간 집계; 직접 호출 방식 |
| `frontend/map.js` | Leaflet 지도; `/geo/sensors`, `/geo/farms` 호출; 브라우저 콘솔에서 `seedDemoData(sensorId, minutes)` 사용 가능 |
| `frontend/charts.js` | `/charts/{sensor_id}?chart_type=...` 호출 후 Plotly로 렌더링 |
| `scripts/run_server.py` | 개발 서버 실행기; DB가 비어 있으면 데모 농장 + 센서 3개 시딩 |

### 주요 설계 결정

- **AI 파생 필드는 읽기 시점에 계산** — `sensor_data`의 `growth_index`, `environment_status`, `is_anomaly`는 수신(POST) 시가 아니라 `/growth-analysis` 엔드포인트 호출 시 채워집니다.
- **정적 파일 서빙** — 프론트엔드는 FastAPI가 `/static/`으로 직접 서빙(`frontend/` 디렉터리). 루트 `/`는 `frontend/index.html`을 반환합니다.
- **수신 유효성 검사** — `POST /sensor-data`는 미등록 센서와 현재 시각보다 24시간 이상 미래인 타임스탬프를 거부합니다. 배치 엔드포인트는 최대 500건으로 제한합니다.
- **차트 보안** — `chart_type`, `channel` 쿼리 파라미터는 `main.py`에서 화이트리스트로 검증한 후 차트 빌더에 전달됩니다.
- **DB 엔진은 싱글톤** — `get_engine()`은 하나의 커넥션 풀을 모든 요청이 공유합니다.

## 코드 컨벤션

**한국어 주석, 영어 터미널 출력** — 모든 `.py` 파일의 docstring과 인라인 주석은 한국어로 작성합니다. `logger.info()`, `print()` 등 터미널에 출력되는 문자열은 Windows 한국어 로케일의 UTF-8 디코딩 오류를 방지하기 위해 반드시 영어로 작성합니다.

**사용하지 않는 변수와 함수는 작성하지 않습니다** — 실제로 호출되거나 참조되는 코드만 작성합니다.

**복잡한 로직에는 넘버링 주석을 작성합니다** — 여러 단계로 이루어진 처리 흐름은 번호를 붙여 순서를 명확히 합니다.

예시:
```python
# 센서 데이터 유효성 검사  ← 한국어 주석 OK
logger.info("Sensor data validated successfully.")  # 영어 필수

# 복잡한 로직 넘버링 주석 예시
# 1. 시간 범위 계산
# 2. DB에서 원시 데이터 조회
# 3. AI 파이프라인 실행 (생장 지수 → 이상치 탐지)
# 4. 센서별 결과 집계 후 반환
```
