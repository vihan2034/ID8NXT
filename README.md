# Service Usage Dashboard

A small full-stack operations dashboard built for the ID8NXT take-home assessment.

## Stack
- Python + FastAPI for the REST API
- HTML, CSS and vanilla JavaScript for the UI
- Chart.js for interactive charts
- Pytest for data-cleaning tests

## Run locally

Python 3.10+ is recommended.

```bash
python -m venv .venv
```

Activate the environment:

**Windows PowerShell**
```powershell
.venv\Scripts\Activate.ps1
```

**macOS / Linux**
```bash
source .venv/bin/activate
```

Install and run:

```bash
pip install -r requirements.txt
python -m uvicorn app:app --reload
```

Open http://127.0.0.1:8000

## API endpoints
- `GET /api/health` — health check
- `GET /api/metadata` — date range, service list and data-quality summary
- `GET /api/summary` — KPI totals
- `GET /api/services` — service-level breakdown
- `GET /api/daily` — daily chart data
- `GET /api/trends` — deterioration signals
- `GET /api/records` — cleaned rows

All data endpoints accept optional `service`, `start_date`, `end_date`, and (where applicable) `search` query parameters.

## Data handling decisions
1. Service names are trimmed and normalized to lowercase, so `Payments-API` and `payments-api` represent one service.
2. Exact duplicate observations are removed after normalization.
3. Missing p95 latency is retained as missing and excluded from latency averages; it is never converted to zero.
4. Negative cost is treated as invalid. The usage observation remains available, but its cost is excluded from cost totals and the excluded-row count is surfaced.
5. Invalid dates, negative request/error counts, and errors greater than requests are skipped.
6. Missing service/date observations are not fabricated.

## Trend signal
The alert compares the latest seven available dates with the preceding seven available dates. A service is flagged when its error rate rises by at least 25% and 0.15 percentage points, or average p95 latency rises by at least 25% and 50 ms. This is a heuristic to focus an operator's attention, not an automated incident diagnosis.

## Tests

```bash
pytest -q
```

## One thing I would improve with more time
I would add configurable service-level objectives (SLOs) and compare each service against its own latency and error budget, rather than relying only on relative week-over-week deterioration thresholds.
