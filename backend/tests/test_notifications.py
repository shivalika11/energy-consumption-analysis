import contextlib
import io
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from botocore.exceptions import ClientError

from notifications import EnergyNotificationService
from storage import LocalNotificationEventRepository


class FakeSNSClient:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    def publish(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error


class NotificationTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.database_path = Path(self.temp_dir.name) / "analyses.sqlite3"
        self.event_repository = LocalNotificationEventRepository(
            self.database_path
        )
        self.sns_client = FakeSNSClient()
        self.service = self.create_service()

    def tearDown(self):
        self.temp_dir.cleanup()

    def create_service(self, environment=None, sns_client=None):
        return EnergyNotificationService(
            self.event_repository,
            sns_client=sns_client or self.sns_client,
            environment=(
                {
                    "SNS_ENABLED": "true",
                    "SNS_TOPIC_ARN": (
                        "arn:aws:sns:ap-south-1:123456789012:"
                        "EnergyAnalytics-Alerts"
                    ),
                    "AWS_REGION": "ap-south-1",
                }
                if environment is None
                else environment
            ),
        )

    @staticmethod
    def analysis(analysis_id="analysis-1", after_hours=0, peak=2.5):
        return {
            "analysis_id": analysis_id,
            "analyzed_at": "2025-01-03T12:00:00+00:00",
            "metrics": {
                "total_consumption_kwh": 10,
                "record_count": 4,
                "peak_interval_consumption_kwh": peak,
                "business_periods": {
                    "after_hours_percent": after_hours,
                },
            },
        }

    @staticmethod
    def comparison(status="complete", percentage=6):
        return {
            "status": status,
            "bill_consumption_kwh": 100,
            "csv_consumption_kwh": 106,
            "difference_kwh": 6,
            "percentage_difference": percentage,
            "billing_period": {
                "start_date": "2025-01-01",
                "end_date": "2025-01-31",
            },
        }

    def test_sends_after_hours_alert_with_measured_metric_and_threshold(self):
        self.service.notify_analysis(self.analysis(after_hours=60))

        self.assertEqual(len(self.sns_client.calls), 1)
        notification = self.sns_client.calls[0]
        self.assertEqual(
            notification["Subject"],
            "EnergyAnalytics after-hours energy alert",
        )
        self.assertIn("EnergyAnalytics", notification["Message"])
        self.assertIn("60.0%", notification["Message"])
        self.assertIn("more than 50%", notification["Message"])
        self.assertIn("Analysis date: 2025-01-03", notification["Message"])
        self.assertIn("Recommended action:", notification["Message"])

    def test_sends_peak_consumption_alert(self):
        self.service.notify_analysis(self.analysis(peak=4))

        self.assertEqual(len(self.sns_client.calls), 1)
        message = self.sns_client.calls[0]["Message"]
        self.assertIn("Peak interval consumption was 4.000 kWh", message)
        self.assertIn("more than 1.5x", message)
        self.assertIn("Recommended action:", message)

    def test_sends_bill_variance_alert_for_complete_comparison(self):
        comparison = self.comparison(percentage=-6)
        comparison["csv_consumption_kwh"] = 94
        self.service.notify_bill_comparison(
            "bill-1",
            "analysis-1",
            comparison,
            "2025-01-03T12:00:00+00:00",
        )

        self.assertEqual(len(self.sns_client.calls), 1)
        message = self.sns_client.calls[0]["Message"]
        self.assertIn("Absolute difference: 6.000 kWh (6.00%)", message)
        self.assertIn("more than 5%", message)
        self.assertIn("2025-01-01 to 2025-01-31", message)
        self.assertIn("Analysis date: 2025-01-03", message)

    def test_does_not_send_when_thresholds_are_not_exceeded(self):
        self.service.notify_analysis(
            self.analysis(after_hours=50, peak=3.75)
        )
        self.service.notify_bill_comparison(
            "bill-1",
            "analysis-1",
            self.comparison(percentage=5),
            "2025-01-03",
        )

        self.assertEqual(self.sns_client.calls, [])

    def test_incomplete_bill_comparison_does_not_send_alert(self):
        self.service.notify_bill_comparison(
            "bill-1",
            "analysis-1",
            self.comparison(status="insufficient_data", percentage=40),
            "2025-01-03",
        )

        self.assertEqual(self.sns_client.calls, [])

    def test_bill_comparison_with_missing_consumption_does_not_send_alert(self):
        comparison = self.comparison(percentage=40)
        comparison["bill_consumption_kwh"] = None
        self.service.notify_bill_comparison(
            "bill-1",
            "analysis-1",
            comparison,
            "2025-01-03",
        )

        self.assertEqual(self.sns_client.calls, [])

    def test_repeated_analysis_alert_is_deduplicated(self):
        analysis = self.analysis(after_hours=60, peak=4)
        self.service.notify_analysis(analysis)
        self.service.notify_analysis(analysis)

        self.assertEqual(len(self.sns_client.calls), 2)
        connection = sqlite3.connect(self.database_path)
        try:
            statuses = connection.execute(
                "SELECT status FROM notification_events ORDER BY category"
            ).fetchall()
        finally:
            connection.close()
        self.assertEqual(statuses, [("sent",), ("sent",)])

    def test_repeated_bill_comparison_alert_is_deduplicated(self):
        comparison = self.comparison(percentage=-6)
        comparison["csv_consumption_kwh"] = 94
        for _ in range(2):
            self.service.notify_bill_comparison(
                "bill-1",
                "analysis-1",
                comparison,
                "2025-01-03",
            )

        self.assertEqual(len(self.sns_client.calls), 1)

    def test_notifications_are_disabled_by_default(self):
        service = self.create_service(
            environment={},
            sns_client=self.sns_client,
        )
        service.notify_analysis(self.analysis(after_hours=60, peak=4))

        self.assertFalse(service.enabled)
        self.assertEqual(self.sns_client.calls, [])

    def test_missing_topic_disables_sns_even_when_enabled(self):
        service = self.create_service(
            environment={"SNS_ENABLED": "true"},
            sns_client=self.sns_client,
        )
        service.notify_analysis(self.analysis(after_hours=60))

        self.assertFalse(service.enabled)
        self.assertEqual(self.sns_client.calls, [])

    def test_sns_failure_is_recorded_without_raising(self):
        client = FakeSNSClient(
            error=ClientError(
                {"Error": {"Code": "AccessDenied"}},
                "Publish",
            )
        )
        service = self.create_service(sns_client=client)

        service.notify_analysis(self.analysis(after_hours=60))

        self.assertEqual(len(client.calls), 1)
        connection = sqlite3.connect(self.database_path)
        try:
            statuses = connection.execute(
                "SELECT status FROM notification_events"
            ).fetchall()
        finally:
            connection.close()
        self.assertEqual(statuses, [("failed",)])


class SNSSetupTests(unittest.TestCase):
    def test_setup_creates_named_topic_and_subscribes_owner_email(self):
        from setup_sns import main

        sns_client = FakeSNSSetupClient()
        stdout = io.StringIO()
        with (
            patch.dict(
                os.environ,
                {
                    "SNS_OWNER_EMAIL": "owner@example.com",
                    "AWS_REGION": "ap-south-1",
                },
                clear=True,
            ),
            patch("setup_sns.load_dotenv"),
            patch("setup_sns.boto3.client", return_value=sns_client),
            contextlib.redirect_stdout(stdout),
        ):
            result = main()

        self.assertEqual(result, 0)
        self.assertEqual(
            sns_client.created_topics,
            [{"Name": "EnergyAnalytics-Alerts"}],
        )
        self.assertEqual(
            sns_client.subscriptions,
            [{
                "TopicArn": (
                    "arn:aws:sns:ap-south-1:123456789012:"
                    "EnergyAnalytics-Alerts"
                ),
                "Protocol": "email",
                "Endpoint": "owner@example.com",
            }],
        )
        self.assertIn("must confirm", stdout.getvalue())


class FakeSNSSetupClient:
    def __init__(self):
        self.created_topics = []
        self.subscriptions = []

    def create_topic(self, **kwargs):
        self.created_topics.append(kwargs)
        return {
            "TopicArn": (
                "arn:aws:sns:ap-south-1:123456789012:"
                "EnergyAnalytics-Alerts"
            )
        }

    def subscribe(self, **kwargs):
        self.subscriptions.append(kwargs)
        return {"SubscriptionArn": "pending confirmation"}


if __name__ == "__main__":
    unittest.main()
