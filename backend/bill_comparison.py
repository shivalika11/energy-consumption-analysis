import re
from collections import Counter
from datetime import datetime, timedelta

import pandas as pd

from analysis import DatasetError, read_interval_records


INSUFFICIENT_COVERAGE_MESSAGE = (
    "Insufficient data for a reliable billing-period comparison."
)
DATE_TOKEN = (
    r"(?:\d{4}-\d{1,2}-\d{1,2}|"
    r"\d{1,2}[-/](?:[A-Za-z]{3,9}|\d{1,2})[-/]\d{4})"
)
BILLING_PERIOD_PATTERN = re.compile(
    rf"(?P<start>{DATE_TOKEN})\s+(?:to|[-–—])\s+"
    rf"(?P<end>{DATE_TOKEN})",
    re.IGNORECASE,
)
UNIT_VALUE_PATTERN = re.compile(
    r"\s*([\d,]+(?:\.\d+)?)\s*(?:kwh)?\s*",
    re.IGNORECASE,
)


def _parse_date(value):
    formats = (
        "%d-%b-%Y",
        "%d-%B-%Y",
        "%d/%m/%Y",
        "%d-%m-%Y",
        "%Y-%m-%d",
    )
    for date_format in formats:
        try:
            return datetime.strptime(value, date_format).date()
        except ValueError:
            continue
    return None


def _parse_billing_period(value):
    if not isinstance(value, str):
        return None
    match = BILLING_PERIOD_PATTERN.search(value.strip())
    if not match:
        return None
    start = _parse_date(match.group("start"))
    end = _parse_date(match.group("end"))
    if start is None or end is None or end < start:
        return None
    return start, end


def _parse_bill_consumption(value):
    if not isinstance(value, str):
        return None
    match = UNIT_VALUE_PATTERN.fullmatch(value)
    if not match:
        return None
    try:
        return float(match.group(1).replace(",", ""))
    except ValueError:
        return None


def _coverage_for_period(records, start_date, end_date):
    start = pd.Timestamp(start_date)
    end_exclusive = pd.Timestamp(end_date + timedelta(days=1))
    period_seconds = int((end_exclusive - start).total_seconds())
    period_days = (end_date - start_date).days + 1
    timestamps = records["timestamp"]
    in_period = records.loc[
        (timestamps >= start) & (timestamps < end_exclusive)
    ]
    covered_dates = {
        timestamp.date() for timestamp in in_period["timestamp"]
    }
    missing_dates = [
        (start_date + timedelta(days=offset)).isoformat()
        for offset in range(period_days)
        if start_date + timedelta(days=offset) not in covered_dates
    ]

    interval_seconds = None
    if len(records) >= 3:
        deltas = (
            records["timestamp"]
            .diff()
            .dropna()
            .dt.total_seconds()
            .round()
            .astype(int)
        )
        positive_deltas = [delta for delta in deltas if delta > 0]
        if positive_deltas:
            interval_seconds = Counter(positive_deltas).most_common(1)[0][0]

    expected_records = None
    missing_intervals = None
    significant_gap_count = 0
    unmatched_records = None
    if (
        interval_seconds
        and interval_seconds <= 86400
        and period_seconds % interval_seconds == 0
    ):
        expected_records = period_seconds // interval_seconds
        matched_slots = set()
        period_timestamps = in_period["timestamp"].tolist()
        for timestamp in period_timestamps:
            offset_seconds = (timestamp - start).total_seconds()
            slot = round(offset_seconds / interval_seconds)
            if (
                0 <= slot < expected_records
                and abs(offset_seconds - slot * interval_seconds) <= 60
            ):
                matched_slots.add(slot)
        missing_intervals = expected_records - len(matched_slots)
        unmatched_records = len(period_timestamps) - len(matched_slots)
        if len(period_timestamps) > 1:
            period_deltas = (
                in_period["timestamp"]
                .diff()
                .dropna()
                .dt.total_seconds()
            )
            significant_gap_count = int(
                (period_deltas > interval_seconds * 1.5).sum()
            )

    complete = (
        expected_records is not None
        and missing_intervals == 0
        and unmatched_records == 0
        and not missing_dates
    )
    coverage = {
        "period_days": period_days,
        "covered_dates": len(covered_dates),
        "missing_dates": missing_dates,
        "coverage_start": (
            in_period["timestamp"].min().date().isoformat()
            if not in_period.empty
            else None
        ),
        "coverage_end": (
            in_period["timestamp"].max().date().isoformat()
            if not in_period.empty
            else None
        ),
        "expected_interval_minutes": (
            interval_seconds / 60 if interval_seconds else None
        ),
        "expected_records": expected_records,
        "observed_records": int(len(in_period)),
        "missing_intervals": missing_intervals,
        "significant_gap_count": significant_gap_count,
        "unmatched_records": unmatched_records,
        "complete": complete,
    }
    return coverage, complete, in_period


def compare_bill_and_dataset(bill, file_type, content):
    fields = bill.get("fields") or {}
    period = _parse_billing_period(fields.get("billing_period"))
    bill_consumption = _parse_bill_consumption(
        fields.get("units_consumed_kwh")
    )
    billing_period = None
    csv_consumption = None
    coverage = None
    complete = False

    if period is not None:
        start_date, end_date = period
        billing_period = {
            "start_date": start_date.isoformat(),
            "end_date": end_date.isoformat(),
        }
        try:
            records, _warnings = read_interval_records(content, file_type)
        except DatasetError:
            records = None

        if records is not None:
            coverage, complete, in_period = _coverage_for_period(
                records,
                start_date,
                end_date,
            )
            if not in_period.empty:
                csv_consumption = round(
                    float(in_period["consumption_kwh"].sum()),
                    3,
                )
        else:
            period_days = (end_date - start_date).days + 1
            coverage = {
                "period_days": period_days,
                "covered_dates": 0,
                "missing_dates": [
                    (start_date + timedelta(days=offset)).isoformat()
                    for offset in range(period_days)
                ],
                "coverage_start": None,
                "coverage_end": None,
                "expected_interval_minutes": None,
                "expected_records": None,
                "observed_records": 0,
                "missing_intervals": None,
                "significant_gap_count": 0,
                "unmatched_records": None,
                "complete": False,
            }

    result = {
        "status": "insufficient_data",
        "status_message": INSUFFICIENT_COVERAGE_MESSAGE,
        "billing_period": billing_period,
        "bill_consumption_kwh": bill_consumption,
        "csv_consumption_kwh": csv_consumption,
        "difference_kwh": None,
        "percentage_difference": None,
        "direction": None,
        "coverage": coverage,
    }
    if period is None:
        result["status_message"] = (
            "The bill's billing period is unavailable or could not be parsed."
        )
        return result
    if bill_consumption is None:
        result["status_message"] = (
            "Bill-reported consumption is unavailable or could not be parsed."
        )
        return result
    if not complete:
        return result

    difference = round(csv_consumption - bill_consumption, 3)
    result.update({
        "status": "complete",
        "status_message": "The dataset covers the complete billing period.",
        "difference_kwh": difference,
        "percentage_difference": (
            round(difference / bill_consumption * 100, 2)
            if bill_consumption != 0
            else None
        ),
        "direction": (
            "higher" if difference > 0
            else "lower" if difference < 0
            else "exact"
        ),
    })
    return result
