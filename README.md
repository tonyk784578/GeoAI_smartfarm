# SmartFarm GeoAI Platform

A full-stack IoT platform for smart farm sensor management and AI-powered crop growth analytics.

## Features

- **IoT Data Ingestion** — REST API accepts sensor readings (soil moisture, temperature, humidity, light intensity)
- **PostGIS Database** — Spatial storage of farm boundaries and GPS-located sensors
- **Data Processing Pipeline** — Automated cleaning, outlier removal, and multi-resolution aggregation
- **AI Analytics** — Isolation Forest anomaly detection + RandomForest crop growth index
- **Map Dashboard** — Interactive Leaflet map with real-time sensor markers and colour-coded growth status
- **Chart Panel** — Plotly-powered time-series charts per sensor channel

---

## Project Structure

```
smartfarm-geoai/
├── data/                        # Model artefacts and local data files
├── src/
│   ├── ingestion/
│   │   └── sensor_api.py        # POST /sensor-data ingestion endpoint
│   ├── data_processing/
│   │   ├── cleaning.py          # Data cleaning & outlier flagging
│   │   └── aggregation.py       # 1-min / 10-min / 1-hour aggregation
│   ├── ai/
│   │   ├── anomaly_detection.py # Isolation Forest anomaly detector
│   │   └── growth_model.py      # RandomForest crop growth index
│   ├── database/
│   │   └── db_models.py         # SQLAlchemy + GeoAlchemy2 ORM models
│   ├── api/
│   │   └── main.py              # FastAPI application
│   ├── geo/
│   │   └── map_service.py       # GeoJSON builders & spatial queries
│   └── visualization/
│       └── charts.py            # Plotly chart spec builders
├── frontend/
│   ├── index.html               # Single-page dashboard
│   ├── map.js                   # Leaflet map & sensor markers
│   └── charts.js                # Plotly chart rendering & tab switching
├── scripts/
│   └── run_server.py            # Development server launcher with demo seed
├── requirements.txt
└── README.md
```

---

## Prerequisites

| Requirement | Version |
|---|---|
| Python | 3.11+ |
| PostgreSQL | 14+ with PostGIS 3.x extension |
| pip | latest |

### Install PostgreSQL + PostGIS

**Ubuntu / Debian**
```bash
sudo apt install postgresql postgresql-contrib postgis
```

**macOS (Homebrew)**
```bash
brew install postgresql postgis
```

**Windows**
Download the PostgreSQL installer from https://www.postgresql.org/download/windows/
and enable the PostGIS extension via Stack Builder.

---

## Quick Start

### 1. Clone and set up Python environment

```bash
git clone <repo-url>
cd smartfarm-geoai

python -m venv .venv
# Linux / macOS
source .venv/bin/activate
# Windows
.venv\Scripts\activate

pip install -r requirements.txt
```

### 2. Create the PostgreSQL database

```bash
psql -U postgres -c "CREATE DATABASE smartfarm;"
psql -U postgres -d smartfarm -c "CREATE EXTENSION postgis;"
```

### 3. Configure the database URL

Create a `.env` file in the project root (never commit this file):

```env
DATABASE_URL=postgresql://postgres:password@localhost:5432/smartfarm
MODEL_DIR=data/models
```

Or export the variable directly:

```bash
export DATABASE_URL="postgresql://postgres:password@localhost:5432/smartfarm"
```

### 4. Run the server

```bash
python scripts/run_server.py --reload
```

The launcher will:
- Create all database tables automatically
- Seed a demo farm and three sensors
- Start the FastAPI server

Open your browser:

| URL | Description |
|---|---|
| http://localhost:8000 | Map dashboard |
| http://localhost:8000/docs | Interactive API docs (Swagger UI) |
| http://localhost:8000/redoc | ReDoc API reference |

---

## API Endpoints

### Ingestion

| Method | Path | Description |
|---|---|---|
| `POST` | `/sensor-data` | Ingest a single sensor reading |
| `POST` | `/sensor-data/batch` | Ingest a batch of readings |

**Example request:**
```bash
curl -X POST http://localhost:8000/sensor-data \
  -H "Content-Type: application/json" \
  -d '{
    "sensor_id": "sensor_01",
    "timestamp": "2026-03-15T10:20:00",
    "soil_moisture": 45,
    "temperature": 23.5,
    "humidity": 60,
    "light": 350
  }'
```

### Query

| Method | Path | Description |
|---|---|---|
| `GET` | `/sensors` | List sensors with latest readings |
| `GET` | `/sensor-data` | Paginated raw time-series data |
| `GET` | `/growth-analysis` | AI growth index & anomaly summary |
| `GET` | `/charts/{sensor_id}` | Plotly chart specs |

### Geo

| Method | Path | Description |
|---|---|---|
| `GET` | `/geo/sensors` | GeoJSON FeatureCollection of sensors |
| `GET` | `/geo/farms` | GeoJSON FeatureCollection of farm boundaries |

---

## Sensor Data Schema

```json
{
  "sensor_id":    "sensor_01",
  "timestamp":    "2026-03-15T10:20:00",
  "soil_moisture": 45.0,
  "temperature":   23.5,
  "humidity":      60.0,
  "light":         350.0
}
```

**Validation rules:**
- `soil_moisture`: 0 – 100 %
- `temperature`: −50 – 100 °C
- `humidity`: 0 – 100 %
- `light`: 0 – 200 000 lux
- `timestamp`: must not be more than 24 hours in the future

---

## AI Analytics

### Anomaly Detection (Isolation Forest)
- Trained on historical sensor data per sensor device
- Returns `is_anomaly` flag and `anomaly_score` (lower = more anomalous)
- Model is saved to `data/models/anomaly_detector.pkl` and reused on subsequent calls

### Crop Growth Index (RandomForest)
- Outputs `growth_index` (0 – 100) and `environment_status`

| Status | Growth Index |
|---|---|
| Good | ≥ 70 |
| Normal | 40 – 69 |
| Stress | < 40 |

- Uses agronomic heuristic for bootstrapping; replace with labelled data for production accuracy

---

## Data Processing Pipeline

Run the pipeline programmatically:

```python
import pandas as pd
from src.data_processing.cleaning import clean
from src.data_processing.aggregation import run_pipeline

df = pd.read_csv("data/raw_readings.csv", parse_dates=["timestamp"])
cleaned_df, report = clean(df)
print(report)
counts = run_pipeline(cleaned_df)
print(counts)  # {'1min': 1440, '10min': 144, '1hour': 24}
```

---

## Dashboard Usage

1. Open http://localhost:8000 in your browser
2. Sensor markers are colour-coded by environment status:
   - **Green** — Good
   - **Yellow** — Normal
   - **Red** — Stress
3. Click any marker or sidebar card to open the detail panel
4. Switch between chart tabs: All Channels, Moisture, Temperature, Humidity, Light, Growth Index, Daily, Weekly

### Seeding test data from the browser console

```javascript
// Seed 60 minutes of synthetic data for sensor_01
await seedDemoData("sensor_01", 60);
```

---

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `DATABASE_URL` | `postgresql://postgres:password@localhost:5432/smartfarm` | PostgreSQL connection string |
| `MODEL_DIR` | `data/models` | Directory for saved ML model files |

---

## Development

```bash
# Run with hot-reload
python scripts/run_server.py --reload

# Skip demo seeding
python scripts/run_server.py --reload --no-seed

# Custom host/port
python scripts/run_server.py --host 127.0.0.1 --port 9000
```
