import logging
import math
import os
import sqlite3
from datetime import datetime, timezone

import boto3


DEFAULT_AFTER_HOURS_ALERT_THRESHOLD_PERCENT = 50.0
DEFAULT_PEAK_ALERT_MULTIPLIER = 1.5
DEFAULT_BILL_VARIANCE_ALERT_PERCENT = 5.0


def _configured_float(environment, name, default):
    value = environment.get(name)
    if value is None:
        return default
    try:
        parsed = float(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{name} must be a finite, non-negative number.") from error
    if not math.isfinite(parsed) or parsed < 0:
        raise ValueError(f"{name} must be a finite, non-negative number.")
    return parsed


def _number(value):
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    return parsed if math.isfinite(parsed) else None


class EnergyNotificationService:
    def __init__(
        self,
        event_repository,
        sns_client=None,
        environment=None,
        region_name=None,
        logger=None,
    ):
        self.event_repository = event_repository
        self.logger = logger or logging.getLogger(__name__)
        environment = os.environ if environment is None else environment
        requested = str(environment.get("SNS_ENABLED", "")).strip().lower()
        self.topic_arn = environment.get("SNS_TOPIC_ARN", "").strip()
        self.enabled = requested in {"1", "true", "yes", "on"}
        self.enabled = self.enabled and bool(self.topic_arn)

        if requested in {"1", "true", "yes", "on"} and not self.topic_arn:
            self.logger.warning(
                "SNS notifications are disabled because SNS_TOPIC_ARN is missing."
            )

        self.after_hours_threshold = _configured_float(
            environment,
            "AFTER_HOURS_ALERT_THRESHOLD_PERCENT",
            DEFAULT_AFTER_HOURS_ALERT_THRESHOLD_PERCENT,
        )
        self.peak_multiplier = _configured_float(
            environment,
            "PEAK_ALERT_MULTIPLIER",
            DEFAULT_PEAK_ALERT_MULTIPLIER,
        )
        self.bill_variance_threshold = _configured_float(
            environment,
            "BILL_VARIANCE_ALERT_PERCENT",
            DEFAULT_BILL_VARIANCE_ALERT_PERCENT,
        )
        self.sns_client = None
        if self.enabled:
            self.sns_client = sns_client or boto3.client(
                "sns",
                region_name=region_name or environment.get(
                    "AWS_REGION",
                    "ap-south-1",
                ),
            )

    def notify_analysis(self, analysis):
        if not self.enabled:
            return

        metrics = analysis.get("metrics") or {}
        analyzed_at = analysis.get("analyzed_at", "Unavailable")
        analysis_id = analysis.get("analysis_id")
        if not analysis_id:
            return

        business_periods = metrics.get("business_periods") or {}
        after_hours_percent = _number(
            business_periods.get("after_hours_percent")
        )
        if (
            after_hours_percent is not None
            and after_hours_percent > self.after_hours_threshold
        ):
            self._publish_once(
                f"analysis:{analysis_id}:after_hours",
                "After-hours consumption",
                "EnergyAnalytics after-hours energy alert",
                (
                    "After-hours consumption was "
                    f"{after_hours_percent:.1f}% of recorded energy.\n"
                    f"Alert threshold: more than "
                    f"{self.after_hours_threshold:g}%.\n"
                    "Recommended action: Review operating hours and equipment "
                    "schedules for avoidable after-hours usage.\n"
                    f"Analysis date: {analyzed_at}"
                ),
            )

        peak = _number(metrics.get("peak_interval_consumption_kwh"))
        total = _number(metrics.get("total_consumption_kwh"))
        record_count = _number(metrics.get("record_count"))
        if (
            peak is None
            or total is None
            or record_count is None
            or record_count <= 0
        ):
            return
        mean = total / record_count
        if mean <= 0 or peak <= mean * self.peak_multiplier:
            return

        threshold_kwh = mean * self.peak_multiplier
        self._publish_once(
            f"analysis:{analysis_id}:peak_consumption",
            "Peak interval consumption",
            "EnergyAnalytics peak consumption alert",
            (
                f"Peak interval consumption was {peak:.3f} kWh; "
                f"mean interval consumption was {mean:.3f} kWh.\n"
                f"Alert threshold: more than {self.peak_multiplier:g}x the "
                f"mean ({threshold_kwh:.3f} kWh).\n"
                "Recommended action: Review the peak interval and check for "
                "unusual operating loads.\n"
                f"Analysis date: {analyzed_at}"
            ),
        )

    def notify_bill_comparison(
        self,
        bill_id,
        analysis_id,
        comparison,
        analysis_date,
    ):
        if not self.enabled or comparison.get("status") != "complete":
            return

        bill_consumption = _number(comparison.get("bill_consumption_kwh"))
        csv_consumption = _number(comparison.get("csv_consumption_kwh"))
        percentage_difference = _number(
            comparison.get("percentage_difference")
        )
        if (
            bill_consumption is None
            or csv_consumption is None
            or bill_consumption == 0
            or percentage_difference is None
            or abs(percentage_difference) <= self.bill_variance_threshold
        ):
            return

        difference = abs(csv_consumption - bill_consumption)
        period = comparison.get("billing_period") or {}
        start_date = period.get("start_date", "Unavailable")
        end_date = period.get("end_date", "Unavailable")
        self._publish_once(
            f"comparison:{bill_id}:{analysis_id}:bill_variance",
            "Bill variance",
            "EnergyAnalytics billing-period variance alert",
            (
                f"Billing period: {start_date} to {end_date}.\n"
                f"Bill-reported consumption: {bill_consumption:.3f} kWh.\n"
                f"Dataset consumption: {csv_consumption:.3f} kWh.\n"
                f"Absolute difference: {difference:.3f} kWh "
                f"({abs(percentage_difference):.2f}%).\n"
                f"Alert threshold: more than "
                f"{self.bill_variance_threshold:g}%.\n"
                "Recommended action: Review the billing-period dates, "
                "recorded meter readings, and dataset coverage. A difference "
                "alone does not establish its cause.\n"
                f"Analysis date: {analysis_date or 'Unavailable'}"
            ),
        )

    def _publish_once(self, event_key, category, subject, message):
        created_at = datetime.now(timezone.utc).isoformat()
        try:
            claimed = self.event_repository.claim(
                event_key,
                category,
                created_at,
            )
        except Exception as error:
            self.logger.error(
                "Could not reserve %s notification (%s).",
                category,
                error.__class__.__name__,
            )
            return False
        if not claimed:
            return False

        try:
            self.sns_client.publish(
                TopicArn=self.topic_arn,
                Subject=subject,
                Message=f"EnergyAnalytics\n\n{message}",
            )
        except Exception as error:
            self.logger.error(
                "SNS publish failed for %s notification (%s).",
                category,
                error.__class__.__name__,
            )
            self._mark_failed(event_key)
            return False

        try:
            self.event_repository.mark_sent(
                event_key,
                datetime.now(timezone.utc).isoformat(),
            )
        except Exception as error:
            self.logger.error(
                "SNS notification sent but its event status could not be "
                "updated (%s).",
                error.__class__.__name__,
            )
        return True

    def _mark_failed(self, event_key):
        try:
            self.event_repository.mark_failed(
                event_key,
                datetime.now(timezone.utc).isoformat(),
            )
        except Exception as error:
            self.logger.error(
                "Could not update failed SNS event status (%s).",
                error.__class__.__name__,
            )
