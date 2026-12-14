import io
import math
import re
from collections import Counter
from datetime import datetime

import pandas as pd


class DatasetError(ValueError):
    """Raised when an uploaded dataset cannot be analyzed safely."""


def _read_frame(content, file_type):
    try:
        if file_type == "csv":
            with io.BytesIO(content) as stream:
                return pd.read_csv(stream)
        if file_type == "xlsx":
            if not content.startswith(b"PK"):
                raise DatasetError("The XLSX file is not a valid Excel workbook.")
            with io.BytesIO(content) as stream:
                return pd.read_excel(stream, engine="openpyxl")
    except DatasetError:
        raise
    except (UnicodeDecodeError, pd.errors.ParserError, ValueError, OSError) as error:
        raise DatasetError(
            "The file could not be read. Check that it is a valid CSV or XLSX file."
        ) from error
    except Exception as error:
        raise DatasetError(
            "The file could not be read. Check that it is a valid CSV or XLSX file."
        ) from error

    raise DatasetError("Only CSV and XLSX datasets are supported.")


def _parse_clock(value):
    if not value:
        return None

    value = str(value).strip()
    for pattern in ("%H:%M", "%I:%M %p", "%I %p"):
        try:
            return datetime.strptime(value, pattern).time()
        except ValueError:
            continue
    return None


def _parse_period(value):
    if not value:
        return None

    parts = re.split(r"\s*(?:-|–|to)\s*", str(value).strip(), maxsplit=1, flags=re.I)
    if len(parts) != 2:
        return None
    start = _parse_clock(parts[0])
    end = _parse_clock(parts[1])
    if start is None or end is None or start == end:
        return None
    return start, end


def _is_in_period(value, start, end):
    if start < end:
        return start <= value < end
    return value >= start or value < end


def read_interval_records(content, file_type):
    """Read and validate interval-energy records from CSV or XLSX bytes."""
    frame = _read_frame(content, file_type)
    if frame.empty:
        raise DatasetError("The dataset has no data rows.")

    normalized_columns = [str(column).strip().lower() for column in frame.columns]
    if len(normalized_columns) != len(set(normalized_columns)):
        raise DatasetError("The dataset contains duplicate column names.")
    frame.columns = normalized_columns

    required = {"timestamp", "consumption_kwh"}
    missing_columns = required - set(frame.columns)
    if missing_columns:
        missing = ", ".join(sorted(missing_columns))
        raise DatasetError(
            "The dataset must contain timestamp and consumption_kwh columns. "
            f"Missing: {missing}."
        )

    warnings = []
    records = frame[["timestamp", "consumption_kwh"]].copy()
    missing_rows = records.isna().any(axis=1)
    if missing_rows.any():
        warnings.append(
            f"{int(missing_rows.sum())} row(s) with missing timestamp or consumption "
            "were excluded; missing records were not counted as zero."
        )
        records = records.loc[~missing_rows].copy()

    if records.empty:
        raise DatasetError("No rows have both a timestamp and consumption_kwh value.")

    parsed_timestamps = []
    for index, value in records["timestamp"].items():
        try:
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                raise ValueError
            timestamp = pd.Timestamp(value)
            if pd.isna(timestamp):
                raise ValueError
            # Business hours are interpreted in the wall-clock time supplied by the file.
            if timestamp.tzinfo is not None:
                timestamp = timestamp.tz_localize(None)
            parsed_timestamps.append(timestamp)
        except (TypeError, ValueError, OverflowError) as error:
            raise DatasetError(
                f"Invalid timestamp in data row {index + 2}; use an ISO date/time "
                "such as 2025-01-15 09:00:00."
            ) from error
    records["timestamp"] = parsed_timestamps

    numeric = pd.to_numeric(records["consumption_kwh"], errors="coerce")
    invalid_numeric = numeric.isna()
    if invalid_numeric.any():
        row = int(records.index[invalid_numeric][0]) + 2
        raise DatasetError(
            f"Invalid consumption_kwh value in data row {row}; provide a numeric "
            "interval energy amount in kWh."
        )
    if (numeric < 0).any():
        row = int(records.index[numeric < 0][0]) + 2
        raise DatasetError(
            f"Negative consumption_kwh value in data row {row} is not allowed."
        )
    if not numeric.map(math.isfinite).all():
        raise DatasetError("consumption_kwh values must be finite numbers.")

    records["consumption_kwh"] = numeric.astype(float)
    records = records.sort_values("timestamp").reset_index(drop=True)
    if records["timestamp"].duplicated().any():
        raise DatasetError("The dataset contains duplicate timestamps.")

    return records, warnings


def analyze_bytes(content, file_type, business_profile=None):
    """Analyze interval-energy records in CSV or XLSX bytes."""
    records, warnings = read_interval_records(content, file_type)

    if len(records) > 1:
        deltas = records["timestamp"].diff().dropna().dt.total_seconds()
        expected_seconds = Counter(deltas.astype(int)).most_common(1)[0][0]
        if expected_seconds <= 0:
            raise DatasetError("Timestamps must be in strictly increasing order.")
        gaps = deltas > expected_seconds * 1.5
        if gaps.any():
            warnings.append(
                f"{int(gaps.sum())} sampling gap(s) were detected. Missing intervals "
                "were not imputed or counted as zero, so period comparisons may "
                "be affected."
            )
        irregular = [
            delta
            for delta in deltas
            if abs(delta - round(delta / expected_seconds) * expected_seconds) > 60
        ]
        if irregular:
            warnings.append(
                "Sampling intervals are irregular. Comparisons between business "
                "periods may be affected because records cover different durations."
            )
        if len(deltas) == 1:
            warnings.append(
                "Only one interval between records is available, so sampling "
                "regularity cannot be assessed."
            )
    else:
        expected_seconds = None
        gaps = pd.Series(dtype=bool)
        warnings.append(
            "Only one valid record is available, so sampling regularity cannot be assessed."
        )
        irregular = []

    daily = records.assign(
        date=records["timestamp"].dt.date
    ).groupby("date", sort=True)["consumption_kwh"].sum()
    active_days = int(daily.size)
    total_kwh = float(records["consumption_kwh"].sum())

    metrics = {
        "total_consumption_kwh": round(total_kwh, 3),
        "average_daily_consumption_kwh": round(float(daily.mean()), 3),
        "peak_interval_consumption_kwh": round(
            float(records["consumption_kwh"].max()), 3
        ),
        "record_count": int(len(records)),
        "days_with_valid_records": active_days,
        "expected_interval_minutes": (
            round(expected_seconds / 60, 3) if expected_seconds else None
        ),
        "irregular_sampling": bool(irregular),
        "sampling_gap_count": int(gaps.sum()) if len(gaps) else 0,
    }

    profile = business_profile or {}
    opening = _parse_clock(profile.get("opening_time"))
    closing = _parse_clock(profile.get("closing_time"))
    low_period = _parse_period(profile.get("low_occupancy"))
    business_hours_configured = (
        opening is not None and closing is not None and opening != closing
    )
    category_totals = Counter()
    weekday_totals = Counter()
    weekday_days = Counter()
    weekend_totals = Counter()
    weekend_days = Counter()

    if not business_hours_configured:
        warnings.append(
            "Business-period consumption was not classified because valid opening "
            "and closing times are not available in the business profile."
        )
    else:
        for timestamp, amount in zip(
            records["timestamp"], records["consumption_kwh"]
        ):
            start_time = timestamp.time()
            if _is_in_period(start_time, opening, closing):
                if low_period and _is_in_period(start_time, *low_period):
                    category_totals["low_occupancy"] += amount
                else:
                    category_totals["business_hours"] += amount
            else:
                category_totals["after_hours"] += amount

    for date, amount in daily.items():
        if date.weekday() >= 5:
            weekend_totals["consumption"] += amount
            weekend_days["days"] += 1
        else:
            weekday_totals["consumption"] += amount
            weekday_days["days"] += 1

    business_periods = {
        "business_hours_kwh": round(category_totals["business_hours"], 3),
        "low_occupancy_kwh": round(category_totals["low_occupancy"], 3),
        "after_hours_kwh": round(category_totals["after_hours"], 3),
        "business_hours_percent": None,
        "low_occupancy_percent": None,
        "after_hours_percent": None,
    }
    if business_hours_configured and total_kwh > 0:
        for category in ("business_hours", "low_occupancy", "after_hours"):
            business_periods[f"{category}_percent"] = round(
                category_totals[category] / total_kwh * 100, 1
            )

    weekday_average = (
        weekday_totals["consumption"] / weekday_days["days"]
        if weekday_days["days"]
        else None
    )
    weekend_average = (
        weekend_totals["consumption"] / weekend_days["days"]
        if weekend_days["days"]
        else None
    )
    business_periods.update({
        "weekday_average_kwh_per_recorded_day": (
            round(weekday_average, 3) if weekday_average is not None else None
        ),
        "weekend_average_kwh_per_recorded_day": (
            round(weekend_average, 3) if weekend_average is not None else None
        ),
        "weekday_days_with_records": int(weekday_days["days"]),
        "weekend_days_with_records": int(weekend_days["days"]),
    })
    metrics["business_periods"] = business_periods

    charts = {
        "daily_consumption": {
            "labels": [date.isoformat() for date in daily.index],
            "values": [round(float(value), 3) for value in daily.values],
        },
        "business_periods": {
            "labels": ["Business hours", "Low occupancy", "After hours"],
            "values": [
                business_periods["business_hours_kwh"],
                business_periods["low_occupancy_kwh"],
                business_periods["after_hours_kwh"],
            ],
        },
    }

    recommendations = []
    if business_periods["after_hours_percent"] is not None:
        after_hours_percent = business_periods["after_hours_percent"]
        if after_hours_percent >= 15:
            recommendations.append(
                f"Review equipment schedules: {after_hours_percent}% of recorded "
                "interval energy was assigned to after-hours periods."
            )
    if low_period and business_periods["low_occupancy_percent"] is not None:
        low_percent = business_periods["low_occupancy_percent"]
        if low_percent >= 15:
            recommendations.append(
                f"Review low-occupancy operations: {low_percent}% of recorded "
                "interval energy fell in the configured low-occupancy period."
            )
    if weekday_average is not None and weekend_average is not None:
        if weekend_average >= weekday_average * 0.8:
            recommendations.append(
                f"Review weekend schedules: recorded weekend days averaged "
                f"{weekend_average:.2f} kWh/day versus {weekday_average:.2f} "
                "kWh/day on recorded weekdays."
            )
    mean_interval = float(records["consumption_kwh"].mean())
    peak_interval = metrics["peak_interval_consumption_kwh"]
    if mean_interval > 0 and peak_interval >= mean_interval * 1.5:
        recommendations.append(
            f"Investigate the peak interval of {peak_interval:.2f} kWh; it was at "
            "least 50% above the mean recorded interval consumption."
        )
    if not recommendations:
        recommendations.append(
            "No configured comparison crossed the review thresholds. Continue "
            "monitoring the recorded consumption trend."
        )

    return {
        "metrics": metrics,
        "charts": charts,
        "recommendations": recommendations,
        "warnings": warnings,
    }
