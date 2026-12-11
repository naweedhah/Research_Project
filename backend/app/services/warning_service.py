from datetime import datetime
from zoneinfo import ZoneInfo

import pandas as pd

from app.config import RESOURCE_FILE


SRI_LANKA_TZ = ZoneInfo("Asia/Colombo")
WARNING_LEVELS = {"HIGH", "CRITICAL"}
HORIZONS = [1, 3, 6]


def get_current_forecast_origin() -> str:
    """Return the current Sri Lanka calendar month as YYYY-MM-01."""
    now = datetime.now(SRI_LANKA_TZ)
    return f"{now.year:04d}-{now.month:02d}-01"


def _load_current_origin_rows():
    if not RESOURCE_FILE.exists():
        raise FileNotFoundError(
            f"Resource planning file not found: {RESOURCE_FILE}"
        )

    df = pd.read_csv(RESOURCE_FILE)

    required_columns = [
        "District",
        "Forecast_Origin_Date",
        "Forecast_Target_Date",
        "Horizon_Months",
        "RF_Predicted_Cases",
        "Priority_Level",
        "DMBI_Score",
        "Estimated_Triposha_Packets_Planning",
        "Uncertainty_Level",
        "Confidence_Label",
    ]

    missing_columns = [
        column
        for column in required_columns
        if column not in df.columns
    ]

    if missing_columns:
        raise ValueError(
            f"Missing required columns in resource_planning.csv: {missing_columns}"
        )

    df["Forecast_Origin_Date"] = pd.to_datetime(
        df["Forecast_Origin_Date"],
        errors="coerce",
    )
    df["Forecast_Target_Date"] = pd.to_datetime(
        df["Forecast_Target_Date"],
        errors="coerce",
    )
    df["Horizon_Months"] = pd.to_numeric(
        df["Horizon_Months"],
        errors="coerce",
    )

    current_origin = pd.Timestamp(get_current_forecast_origin())

    current = df[
        df["Forecast_Origin_Date"].eq(current_origin)
        & df["Horizon_Months"].isin(HORIZONS)
    ].copy()

    if current.empty:
        available = (
            df["Forecast_Origin_Date"]
            .dropna()
            .dt.strftime("%Y-%m-%d")
            .drop_duplicates()
            .sort_values()
            .tolist()
        )

        latest_available = available[-1] if available else "none"

        raise ValueError(
            "No precomputed resource-planning data is available for "
            f"the current forecast origin {current_origin.strftime('%Y-%m-%d')}. "
            f"Latest available origin: {latest_available}."
        )

    duplicate_mask = current.duplicated(
        subset=["District", "Horizon_Months"],
        keep=False,
    )
    if duplicate_mask.any():
        duplicates = current.loc[
            duplicate_mask,
            ["District", "Horizon_Months"],
        ].to_dict("records")
        raise ValueError(
            "Duplicate district/horizon rows found for the current forecast origin: "
            f"{duplicates[:10]}"
        )

    return current, current_origin.strftime("%Y-%m-%d")


def _safe_float(value):
    if pd.isna(value):
        return None
    return float(value)


def _safe_int(value):
    if pd.isna(value):
        return None
    return int(round(float(value)))


def _build_warning_bundle():
    current, forecast_origin = _load_current_origin_rows()

    warnings = []

    for district in sorted(current["District"].astype(str).unique()):
        district_rows = current[
            current["District"].astype(str) == district
        ].sort_values("Horizon_Months")

        horizons = {}
        triggered_horizons = []
        triggered_levels = []

        for _, row in district_rows.iterrows():
            horizon = int(row["Horizon_Months"])
            priority = str(row["Priority_Level"]).strip().upper()
            warning_triggered = priority in WARNING_LEVELS

            target_date = row["Forecast_Target_Date"]
            if pd.isna(target_date):
                raise ValueError(
                    f"Missing Forecast_Target_Date for {district}, H{horizon}."
                )

            target_month = target_date.strftime("%Y-%m")
            target_month_display = target_date.strftime("%B %Y")

            horizons[f"h{horizon}"] = {
                "horizon": horizon,
                "target_date": target_date.strftime("%Y-%m-%d"),
                "target_month": target_month,
                "target_month_display": target_month_display,
                "priority": priority,
                "warning_triggered": warning_triggered,
                "predicted_cases": _safe_float(row["RF_Predicted_Cases"]),
                "dmbi_score": _safe_float(row["DMBI_Score"]),
                "uncertainty_level": str(row["Uncertainty_Level"]),
                "confidence_label": str(row["Confidence_Label"]),
                "triposha_packets": _safe_int(
                    row["Estimated_Triposha_Packets_Planning"]
                ),
            }

            if warning_triggered:
                triggered_horizons.append(horizon)
                triggered_levels.append(priority)

        if not triggered_horizons:
            continue

        overall_severity = (
            "CRITICAL"
            if "CRITICAL" in triggered_levels
            else "HIGH"
        )

        nearest_warning_horizon = min(triggered_horizons)
        nearest = horizons[f"h{nearest_warning_horizon}"]

        if overall_severity == "CRITICAL":
            message = (
                f"Critical future malnutrition planning risk detected for {district}."
            )
            action = (
                "Immediate district-level planning attention is recommended."
            )
        else:
            message = (
                f"High future malnutrition planning risk detected for {district}."
            )
            action = (
                "Early planning attention and resource preparedness are recommended."
            )

        warnings.append(
            {
                "district": district,
                "forecast_origin": forecast_origin,
                "overall_severity": overall_severity,
                "warning_triggered": True,
                "nearest_warning_horizon": nearest_warning_horizon,
                "nearest_warning_month": nearest["target_month"],
                "nearest_warning_month_display": nearest[
                    "target_month_display"
                ],
                "triggered_horizons": sorted(triggered_horizons),
                "message": message,
                "action": action,
                "horizons": horizons,
            }
        )

    severity_rank = {"CRITICAL": 0, "HIGH": 1}
    warnings.sort(
        key=lambda item: (
            severity_rank[item["overall_severity"]],
            item["district"].lower(),
        )
    )

    critical_count = sum(
        1
        for item in warnings
        if item["overall_severity"] == "CRITICAL"
    )
    high_count = sum(
        1
        for item in warnings
        if item["overall_severity"] == "HIGH"
    )

    summary = {
        "forecast_origin": forecast_origin,
        "warning_count": len(warnings),
        "critical_count": critical_count,
        "high_count": high_count,
        "latest_warnings": [
            {
                "district": item["district"],
                "overall_severity": item["overall_severity"],
                "nearest_warning_horizon": item[
                    "nearest_warning_horizon"
                ],
                "nearest_warning_month_display": item[
                    "nearest_warning_month_display"
                ],
                "message": item["message"],
            }
            for item in warnings[:5]
        ],
    }

    return warnings, summary


def get_warning_summary():
    _, summary = _build_warning_bundle()
    return summary


def get_warnings(
    severity: str | None = None,
    district: str | None = None,
    horizon: int | None = None,
):
    warnings, _ = _build_warning_bundle()

    results = warnings

    if severity:
        severity_clean = severity.strip().upper()
        results = [
            item
            for item in results
            if item["overall_severity"] == severity_clean
        ]

    if district:
        district_clean = district.strip().lower()
        results = [
            item
            for item in results
            if item["district"].strip().lower() == district_clean
        ]

    if horizon:
        results = [
            item
            for item in results
            if horizon in item.get("triggered_horizons", [])
        ]

    return {
        "count": len(results),
        "warnings": results,
    }
