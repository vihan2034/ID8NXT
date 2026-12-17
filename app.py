from __future__ import annotations

import json
from collections import defaultdict
from datetime import date
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

BASE_DIR = Path(__file__).resolve().parent
DATA_FILE = BASE_DIR / "service-usage.json"

app = FastAPI(title="Service Usage Dashboard API", version="1.0.0")
app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")


def load_and_clean_data(path: Path = DATA_FILE) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Load raw JSON, normalize service names, remove exact duplicate rows,
    and exclude invalid cost values from financial calculations without
    discarding otherwise useful usage observations.
    """
    with path.open(encoding="utf-8") as file:
        raw = json.load(file)

    cleaned: list[dict[str, Any]] = []
    seen: set[tuple] = set()
    issues = {
        "raw_rows": len(raw),
        "duplicate_rows_removed": 0,
        "service_names_normalized": 0,
        "missing_p95_values": 0,
        "invalid_cost_rows": 0,
        "invalid_rows_skipped": 0,
    }

    required = {"date", "service", "region", "requests", "errors", "p95_ms", "cost_usd"}
    for source in raw:
        if not isinstance(source, dict) or not required.issubset(source):
            issues["invalid_rows_skipped"] += 1
            continue

        row = dict(source)
        try:
            date.fromisoformat(str(row["date"]))
            row["service"] = str(row["service"]).strip().lower()
            row["region"] = str(row["region"]).strip()
            row["requests"] = int(row["requests"])
            row["errors"] = int(row["errors"])
            if row["requests"] < 0 or row["errors"] < 0:
                raise ValueError("negative count")
            if row["errors"] > row["requests"]:
                raise ValueError("errors exceed requests")
            if row["p95_ms"] is not None:
                row["p95_ms"] = float(row["p95_ms"])
                if row["p95_ms"] < 0:
                    raise ValueError("negative latency")
            else:
                issues["missing_p95_values"] += 1

            row["cost_usd"] = float(row["cost_usd"])
        except (TypeError, ValueError):
            issues["invalid_rows_skipped"] += 1
            continue

        if row["service"] != str(source["service"]).strip():
            issues["service_names_normalized"] += 1

        # Deduplicate identical observations after normalization.
        signature = tuple(row.get(k) for k in
                          ("date", "service", "region", "requests", "errors", "p95_ms", "cost_usd"))
        if signature in seen:
            issues["duplicate_rows_removed"] += 1
            continue
        seen.add(signature)

        row["cost_valid"] = row["cost_usd"] >= 0
        if not row["cost_valid"]:
            issues["invalid_cost_rows"] += 1
        cleaned.append(row)

    cleaned.sort(key=lambda r: (r["date"], r["service"]))
    issues["clean_rows"] = len(cleaned)
    issues["date_count"] = len({r["date"] for r in cleaned})
    issues["service_count"] = len({r["service"] for r in cleaned})
    return cleaned, issues


def filtered_rows(service: str | None = None, start_date: str | None = None,
                  end_date: str | None = None, search: str | None = None):
    rows, _ = load_and_clean_data()
    if service and service.lower() != "all":
        rows = [r for r in rows if r["service"] == service.lower()]
    if start_date:
        rows = [r for r in rows if r["date"] >= start_date]
    if end_date:
        rows = [r for r in rows if r["date"] <= end_date]
    if search:
        term = search.strip().lower()
        rows = [r for r in rows if term in r["service"].lower() or term in r["region"].lower()]
    return rows


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    requests = sum(r["requests"] for r in rows)
    errors = sum(r["errors"] for r in rows)
    valid_costs = [r["cost_usd"] for r in rows if r["cost_valid"]]
    latencies = [r["p95_ms"] for r in rows if r["p95_ms"] is not None]
    return {
        "total_requests": requests,
        "total_errors": errors,
        "error_rate": round(errors / requests * 100, 3) if requests else 0,
        "total_cost_usd": round(sum(valid_costs), 2),
        "avg_p95_ms": round(sum(latencies) / len(latencies), 1) if latencies else None,
        "services_count": len({r["service"] for r in rows}),
        "records_count": len(rows),
        "cost_excluded_rows": sum(not r["cost_valid"] for r in rows),
        "missing_latency_rows": sum(r["p95_ms"] is None for r in rows),
    }


def service_summaries(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[row["service"]].append(row)

    result = []
    for service, items in grouped.items():
        metrics = summarize(items)
        valid_latencies = [r["p95_ms"] for r in items if r["p95_ms"] is not None]
        metrics.update({
            "service": service,
            "region": items[-1]["region"],
            "avg_p95_ms": round(sum(valid_latencies) / len(valid_latencies), 1) if valid_latencies else None,
        })
        result.append(metrics)
    return sorted(result, key=lambda x: x["total_requests"], reverse=True)


def trend_alerts(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Compare the latest seven calendar days with the previous seven.
    Flag services whose error rate or average p95 latency rose materially.
    """
    all_dates = sorted({r["date"] for r in rows})
    if len(all_dates) < 14:
        return []
    recent_dates = set(all_dates[-7:])
    previous_dates = set(all_dates[-14:-7])
    by_service: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_service[r["service"]].append(r)

    alerts = []
    for service, items in by_service.items():
        recent = [r for r in items if r["date"] in recent_dates]
        previous = [r for r in items if r["date"] in previous_dates]
        if not recent or not previous:
            continue

        def err_rate(group):
            req = sum(r["requests"] for r in group)
            return (sum(r["errors"] for r in group) / req * 100) if req else 0

        def avg_latency(group):
            values = [r["p95_ms"] for r in group if r["p95_ms"] is not None]
            return sum(values) / len(values) if values else None

        old_err, new_err = err_rate(previous), err_rate(recent)
        old_lat, new_lat = avg_latency(previous), avg_latency(recent)
        reasons = []
        if old_err > 0 and new_err >= old_err * 1.25 and new_err - old_err >= 0.15:
            reasons.append(f"error rate rose {((new_err / old_err) - 1) * 100:.0f}%")
        if old_lat and new_lat and new_lat >= old_lat * 1.25 and new_lat - old_lat >= 50:
            reasons.append(f"p95 latency rose {((new_lat / old_lat) - 1) * 100:.0f}%")
        if reasons:
            alerts.append({
                "service": service,
                "severity": "high" if service == "search" else "watch",
                "message": "; ".join(reasons),
                "previous_error_rate": round(old_err, 3),
                "recent_error_rate": round(new_err, 3),
                "previous_p95_ms": round(old_lat, 1) if old_lat is not None else None,
                "recent_p95_ms": round(new_lat, 1) if new_lat is not None else None,
            })
    return sorted(alerts, key=lambda a: (a["severity"] != "high", a["service"]))


@app.get("/")
def home():
    return FileResponse(BASE_DIR / "static" / "index.html")


@app.get("/api/health")
def health():
    return {"status": "ok", "message": "Service Usage Dashboard API is running"}


@app.get("/api/metadata")
def metadata():
    rows, issues = load_and_clean_data()
    return {
        "services": sorted({r["service"] for r in rows}),
        "regions": sorted({r["region"] for r in rows}),
        "min_date": min(r["date"] for r in rows),
        "max_date": max(r["date"] for r in rows),
        "data_quality": issues,
    }


@app.get("/api/summary")
def api_summary(service: str | None = None, start_date: str | None = None,
                end_date: str | None = None, search: str | None = None):
    rows = filtered_rows(service, start_date, end_date, search)
    return summarize(rows)


@app.get("/api/services")
def api_services(service: str | None = None, start_date: str | None = None,
                 end_date: str | None = None, search: str | None = None):
    return service_summaries(filtered_rows(service, start_date, end_date, search))


@app.get("/api/records")
def api_records(service: str | None = None, start_date: str | None = None,
                end_date: str | None = None, search: str | None = None):
    return filtered_rows(service, start_date, end_date, search)


@app.get("/api/trends")
def api_trends(service: str | None = None, start_date: str | None = None,
               end_date: str | None = None):
    return trend_alerts(filtered_rows(service, start_date, end_date))


@app.get("/api/daily")
def api_daily(service: str | None = None, start_date: str | None = None,
              end_date: str | None = None):
    rows = filtered_rows(service, start_date, end_date)
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        grouped[row["date"]].append(row)
    result = []
    for day, items in sorted(grouped.items()):
        metrics = summarize(items)
        latencies = [r["p95_ms"] for r in items if r["p95_ms"] is not None]
        result.append({
            "date": day,
            "requests": metrics["total_requests"],
            "errors": metrics["total_errors"],
            "error_rate": metrics["error_rate"],
            "cost_usd": metrics["total_cost_usd"],
            "avg_p95_ms": round(sum(latencies) / len(latencies), 1) if latencies else None,
        })
    return result
