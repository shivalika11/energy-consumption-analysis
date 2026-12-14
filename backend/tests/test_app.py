import io
import os
import sys
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("SECRET_KEY", "unit-test-secret-key")
os.environ.setdefault("AWS_EC2_METADATA_DISABLED", "true")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from botocore.exceptions import ClientError
import pandas as pd
from werkzeug.security import generate_password_hash

import app as app_module
from electricity_bill import (
    BillOCRProcessingError,
    TextractElectricityBillExtractor,
)
from notifications import EnergyNotificationService
from storage import (
    LocalAnalysisResultRepository,
    LocalBillExtractionRepository,
    LocalNotificationEventRepository,
    LocalUploadedFileStorage,
    S3UploadedFileStorage,
)


class FakeUsersTable:
    def __init__(self):
        self.items = {}

    def put_item(self, Item, ConditionExpression=None):
        email = Item["email"]
        if email in self.items:
            raise ClientError(
                {"Error": {"Code": "ConditionalCheckFailedException"}},
                "PutItem",
            )
        self.items[email] = dict(Item)

    def get_item(self, Key, ConsistentRead=False):
        item = self.items.get(Key["email"])
        return {"Item": dict(item)} if item else {}

    def update_item(
        self,
        Key,
        UpdateExpression,
        ExpressionAttributeValues,
        ConditionExpression=None,
    ):
        item = self.items.get(Key["email"])
        if item is None:
            raise ClientError(
                {"Error": {"Code": "ConditionalCheckFailedException"}},
                "UpdateItem",
            )
        item.update({
            "business_name": ExpressionAttributeValues[":bn"],
            "business_type": ExpressionAttributeValues[":bt"],
            "opening_time": ExpressionAttributeValues[":ot"],
            "closing_time": ExpressionAttributeValues[":ct"],
            "low_occupancy": ExpressionAttributeValues[":lo"],
            "equipment": ExpressionAttributeValues[":eq"],
        })


class RecordingUploadedFileStorage:
    def __init__(self, fail_on_save=False):
        self.saved = []
        self.deleted = []
        self.fail_on_save = fail_on_save

    def save(self, storage_key, content):
        if self.fail_on_save:
            raise RuntimeError("simulated storage failure")
        self.saved.append((storage_key, content))
        return storage_key

    def delete(self, storage_key):
        self.deleted.append(storage_key)


class FakeS3Client:
    def __init__(self):
        self.put_calls = []
        self.delete_calls = []

    def put_object(self, **kwargs):
        self.put_calls.append(kwargs)

    def delete_object(self, **kwargs):
        self.delete_calls.append(kwargs)


class FakeTextractClient:
    def __init__(self, response=None, error=None):
        self.response = response or {"Blocks": []}
        self.error = error
        self.calls = []

    def analyze_document(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response


class FakeSNSNotificationClient:
    def __init__(self, error=None):
        self.error = error
        self.calls = []

    def publish(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error


def textract_response(answers=None, line_text="Bill details"):
    blocks = []
    for field_name, value in (answers or {}).items():
        query_id = f"query-{field_name}"
        result_id = f"result-{field_name}"
        blocks.extend([
            {
                "BlockType": "QUERY",
                "Id": query_id,
                "Query": {
                    "Alias": field_name,
                    "Text": f"What is the {field_name}?",
                },
                "Relationships": [{
                    "Type": "ANSWER",
                    "Ids": [result_id],
                }],
            },
            {
                "BlockType": "QUERY_RESULT",
                "Id": result_id,
                "Text": value,
                "Confidence": 99,
            },
        ])
    blocks.append({
        "BlockType": "LINE",
        "Text": line_text,
    })
    return {"Blocks": blocks}


class AppTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        app_module.app.config.update(TESTING=True, MAX_CONTENT_LENGTH=16 * 1024 * 1024)
        app_module.users_table = FakeUsersTable()
        app_module.uploaded_file_storage = LocalUploadedFileStorage(root / "uploads")
        app_module.analysis_result_repository = LocalAnalysisResultRepository(
            root / "analyses.sqlite3"
        )
        app_module.bill_extraction_repository = LocalBillExtractionRepository(
            root / "analyses.sqlite3"
        )
        self.s3_client = FakeS3Client()
        app_module.bill_file_storage = S3UploadedFileStorage(
            bucket_name="private-test-bucket",
            region_name="ap-south-1",
            s3_client=self.s3_client,
        )
        self.textract_client = FakeTextractClient(
            response=textract_response({
                "bill_date": "2025-01-05",
                "billing_period": "December 2024",
                "units_consumed_kwh": "240 kWh",
                "total_amount_payable": "INR 1,250",
                "due_date": "2025-01-20",
                "consumer_account_number": "123456789",
                "meter_number": "MTR-001",
            })
        )
        app_module.bill_extractor = TextractElectricityBillExtractor(
            textract_client=self.textract_client
        )
        self.client = app_module.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def authenticate(self, client, email="owner@example.com"):
        with client.session_transaction() as session:
            session["user_email"] = email

    def save_bill_comparison_inputs(
        self,
        email="owner@example.com",
        bill_fields=None,
        csv_content=(
            b"timestamp,consumption_kwh\n"
            b"2025-01-01 00:00:00,1\n"
            b"2025-01-02 00:00:00,2\n"
            b"2025-01-03 00:00:00,3\n"
        ),
    ):
        user_id = app_module._user_id_from_email(email)
        bill_id = str(uuid.uuid4())
        analysis_id = str(uuid.uuid4())
        bill_fields = bill_fields or {
            "billing_period": "01-Jan-2025 to 03-Jan-2025",
            "units_consumed_kwh": "6 kWh",
        }
        app_module.bill_extraction_repository.save(
            {
                "bill_id": bill_id,
                "user_id": user_id,
                "original_filename": "bill.png",
                "file_type": "png",
                "uploaded_at": "2025-01-04T00:00:00+00:00",
                "extracted_at": "2025-01-04T00:00:00+00:00",
                "fields": bill_fields,
                "raw_text": "",
            },
            f"users/{user_id}/bills/{bill_id}.png",
        )
        storage_key = f"users/{user_id}/analyses/{analysis_id}.csv"
        app_module.uploaded_file_storage.save(storage_key, csv_content)
        app_module.analysis_result_repository.save(
            {
                "analysis_id": analysis_id,
                "user_id": user_id,
                "original_filename": "consumption.csv",
                "file_type": "csv",
                "uploaded_at": "2025-01-04T00:00:00+00:00",
                "analyzed_at": "2025-01-04T00:00:00+00:00",
                "metrics": {},
                "charts": {},
                "recommendations": [],
                "warnings": [],
            },
            storage_key,
        )
        return bill_id, analysis_id

    def test_upload_requires_authenticated_session(self):
        response = self.client.post(
            "/api/analyses",
            data={"file": (io.BytesIO(b"timestamp,consumption_kwh\n"), "data.csv")},
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 401)

    def test_csv_analysis_is_saved_and_scoped_to_owner(self):
        self.authenticate(self.client)
        self.assertEqual(
            self.client.get("/api/analyses").get_json()["analyses"],
            [],
        )
        csv_data = (
            "timestamp,consumption_kwh\n"
            "2025-01-01 09:00:00,2\n"
            "2025-01-01 10:00:00,3\n"
        )
        response = self.client.post(
            "/api/analyses",
            data={
                "user_id": "forged-user-id",
                "file": (io.BytesIO(csv_data.encode()), "daily.csv"),
            },
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 201)
        analysis = response.get_json()["analysis"]
        self.assertNotEqual(analysis["user_id"], "forged-user-id")
        self.assertEqual(analysis["metrics"]["total_consumption_kwh"], 5)
        self.assertEqual(
            set(analysis),
            {
                "analysis_id", "user_id", "original_filename", "file_type",
                "uploaded_at", "analyzed_at", "metrics", "charts",
                "recommendations", "warnings",
            },
        )

        latest = self.client.get("/api/analyses/latest").get_json()["analysis"]
        self.assertEqual(latest["analysis_id"], analysis["analysis_id"])
        detail = self.client.get(
            f"/api/analyses/{analysis['analysis_id']}"
        )
        self.assertEqual(detail.status_code, 200)

        other_client = app_module.app.test_client()
        self.authenticate(other_client, "other@example.com")
        self.assertEqual(other_client.get(
            f"/api/analyses/{analysis['analysis_id']}"
        ).status_code, 404)
        self.assertEqual(
            other_client.get("/api/analyses").get_json()["analyses"],
            [],
        )

    def test_upload_uses_authenticated_user_specific_object_key(self):
        self.authenticate(self.client)
        storage = RecordingUploadedFileStorage()
        app_module.uploaded_file_storage = storage
        response = self.client.post(
            "/api/analyses",
            data={
                "file": (
                    io.BytesIO(
                        b"timestamp,consumption_kwh\n"
                        b"2025-01-01 09:00:00,2\n"
                    ),
                    "private-original-name.csv",
                )
            },
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 201)
        analysis = response.get_json()["analysis"]
        expected_key = (
            f"users/{analysis['user_id']}/analyses/"
            f"{analysis['analysis_id']}.csv"
        )
        self.assertEqual(storage.saved[0][0], expected_key)
        self.assertNotIn("owner@example.com", expected_key)
        self.assertNotIn("private-original-name", expected_key)

    def test_failed_file_upload_does_not_save_analysis_record(self):
        self.authenticate(self.client)
        storage = RecordingUploadedFileStorage(fail_on_save=True)
        app_module.uploaded_file_storage = storage
        response = self.client.post(
            "/api/analyses",
            data={
                "file": (
                    io.BytesIO(
                        b"timestamp,consumption_kwh\n"
                        b"2025-01-01 09:00:00,2\n"
                    ),
                    "data.csv",
                )
            },
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 500)
        self.assertNotIn("simulated storage failure", response.get_data(as_text=True))
        self.assertEqual(len(storage.deleted), 1)
        self.assertEqual(
            self.client.get("/api/analyses").get_json()["analyses"],
            [],
        )

    def test_persistence_failure_deletes_uploaded_file(self):
        self.authenticate(self.client)
        storage = RecordingUploadedFileStorage()
        app_module.uploaded_file_storage = storage
        with patch.object(
            app_module.analysis_result_repository,
            "save",
            side_effect=RuntimeError("simulated database failure"),
        ):
            response = self.client.post(
                "/api/analyses",
                data={
                    "file": (
                        io.BytesIO(
                            b"timestamp,consumption_kwh\n"
                            b"2025-01-01 09:00:00,2\n"
                        ),
                        "data.csv",
                    )
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 500)
        self.assertEqual(len(storage.saved), 1)
        self.assertEqual(storage.deleted, [storage.saved[0][0]])
        self.assertEqual(
            self.client.get("/api/analyses").get_json()["analyses"],
            [],
        )

    def test_sns_failure_does_not_break_csv_analysis(self):
        self.authenticate(self.client)
        sns_client = FakeSNSNotificationClient(
            error=ClientError(
                {"Error": {"Code": "AccessDenied"}},
                "Publish",
            )
        )
        notification_service = EnergyNotificationService(
            LocalNotificationEventRepository(
                Path(self.temp_dir.name) / "analyses.sqlite3"
            ),
            sns_client=sns_client,
            environment={
                "SNS_ENABLED": "true",
                "SNS_TOPIC_ARN": (
                    "arn:aws:sns:ap-south-1:123456789012:"
                    "EnergyAnalytics-Alerts"
                ),
            },
        )

        with patch.object(
            app_module,
            "notification_service",
            notification_service,
        ):
            response = self.client.post(
                "/api/analyses",
                data={
                    "file": (
                        io.BytesIO(
                            b"timestamp,consumption_kwh\n"
                            b"2025-01-01 09:00:00,1\n"
                            b"2025-01-01 10:00:00,4\n"
                        ),
                        "peaky.csv",
                    )
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(len(sns_client.calls), 1)
        analysis_id = response.get_json()["analysis"]["analysis_id"]
        self.assertIsNotNone(
            app_module.analysis_result_repository.get_for_user(
                analysis_id,
                app_module._user_id_from_email("owner@example.com"),
            )
        )

    def test_upload_rejects_unsupported_extensions_and_oversized_files(self):
        self.authenticate(self.client)
        unsupported = self.client.post(
            "/api/analyses",
            data={"file": (io.BytesIO(b"data"), "data.xls")},
            content_type="multipart/form-data",
        )
        self.assertEqual(unsupported.status_code, 400)
        self.assertIn("Only CSV and XLSX", unsupported.get_json()["message"])

        oversized = self.client.post(
            "/api/analyses",
            data={
                "file": (
                    io.BytesIO(b"x" * (16 * 1024 * 1024 + 1)),
                    "large.csv",
                )
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(oversized.status_code, 413)

    def test_xlsx_upload_and_invalid_dataset(self):
        self.authenticate(self.client)
        workbook = io.BytesIO()
        pd.DataFrame({
            "timestamp": ["2025-01-01 09:00:00"],
            "consumption_kwh": [1.5],
        }).to_excel(workbook, index=False)
        response = self.client.post(
            "/api/analyses",
            data={"file": (io.BytesIO(workbook.getvalue()), "data.xlsx")},
            content_type="multipart/form-data",
        )
        self.assertEqual(response.status_code, 201)
        self.assertEqual(response.get_json()["analysis"]["file_type"], "xlsx")

        invalid = self.client.post(
            "/api/analyses",
            data={
                "file": (
                    io.BytesIO(b"timestamp,kw\n2025-01-01 09:00:00,2\n"),
                    "invalid.csv",
                )
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(invalid.status_code, 400)
        self.assertIn("consumption_kwh", invalid.get_json()["message"])

    def test_bill_upload_requires_authenticated_session(self):
        response = self.client.post(
            "/api/electricity-bills",
            data={"file": (io.BytesIO(b"\xff\xd8\xffimage"), "bill.jpg")},
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 401)
        self.assertEqual(self.s3_client.put_calls, [])
        self.assertEqual(self.textract_client.calls, [])

    def test_bill_comparison_requires_authenticated_session(self):
        response = self.client.post(
            "/api/bill-comparisons",
            json={
                "bill_id": str(uuid.uuid4()),
                "analysis_id": str(uuid.uuid4()),
            },
        )

        self.assertEqual(response.status_code, 401)

    def test_sns_failure_does_not_break_bill_comparison(self):
        self.authenticate(self.client)
        bill_id, analysis_id = self.save_bill_comparison_inputs(
            bill_fields={
                "billing_period": "01-Jan-2025 to 03-Jan-2025",
                "units_consumed_kwh": "5 kWh",
            }
        )
        sns_client = FakeSNSNotificationClient(
            error=ClientError(
                {"Error": {"Code": "AccessDenied"}},
                "Publish",
            )
        )
        notification_service = EnergyNotificationService(
            LocalNotificationEventRepository(
                Path(self.temp_dir.name) / "analyses.sqlite3"
            ),
            sns_client=sns_client,
            environment={
                "SNS_ENABLED": "true",
                "SNS_TOPIC_ARN": (
                    "arn:aws:sns:ap-south-1:123456789012:"
                    "EnergyAnalytics-Alerts"
                ),
            },
        )

        with patch.object(
            app_module,
            "notification_service",
            notification_service,
        ):
            response = self.client.post(
                "/api/bill-comparisons",
                json={
                    "bill_id": bill_id,
                    "analysis_id": analysis_id,
                },
            )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.get_json()["comparison"]["status"],
            "complete",
        )
        self.assertEqual(len(sns_client.calls), 1)

    def test_bill_comparison_reports_exact_higher_and_lower_results(self):
        self.authenticate(self.client)
        for units, expected_direction, expected_difference in (
            ("6 kWh", "exact", 0),
            ("5 kWh", "higher", 1),
            ("7 kWh", "lower", -1),
        ):
            with self.subTest(units=units):
                bill_id, analysis_id = self.save_bill_comparison_inputs(
                    bill_fields={
                        "billing_period": "01-Jan-2025 to 03-Jan-2025",
                        "units_consumed_kwh": units,
                    }
                )
                response = self.client.post(
                    "/api/bill-comparisons",
                    json={
                        "bill_id": bill_id,
                        "analysis_id": analysis_id,
                        "user_id": "forged-user-id",
                    },
                )

                self.assertEqual(response.status_code, 200)
                comparison = response.get_json()["comparison"]
                self.assertEqual(comparison["status"], "complete")
                self.assertEqual(comparison["billing_period"], {
                    "start_date": "2025-01-01",
                    "end_date": "2025-01-03",
                })
                self.assertEqual(comparison["bill_consumption_kwh"], float(
                    units.split()[0]
                ))
                self.assertEqual(comparison["csv_consumption_kwh"], 6)
                self.assertEqual(
                    comparison["difference_kwh"],
                    expected_difference,
                )
                self.assertEqual(
                    comparison["direction"],
                    expected_direction,
                )
                self.assertTrue(comparison["coverage"]["complete"])

    def test_bill_comparison_marks_incomplete_coverage_without_extrapolating(self):
        self.authenticate(self.client)
        bill_id, analysis_id = self.save_bill_comparison_inputs(
            bill_fields={
                "billing_period": "01-Jan-2025 to 04-Jan-2025",
                "units_consumed_kwh": "8 kWh",
            }
        )

        response = self.client.post(
            "/api/bill-comparisons",
            json={"bill_id": bill_id, "analysis_id": analysis_id},
        )

        self.assertEqual(response.status_code, 200)
        comparison = response.get_json()["comparison"]
        self.assertEqual(comparison["status"], "insufficient_data")
        self.assertEqual(
            comparison["status_message"],
            "Insufficient data for a reliable billing-period comparison.",
        )
        self.assertEqual(comparison["csv_consumption_kwh"], 6)
        self.assertIsNone(comparison["difference_kwh"])
        self.assertEqual(comparison["coverage"]["missing_dates"], [
            "2025-01-04",
        ])

    def test_bill_comparison_rejects_significant_sampling_gaps(self):
        self.authenticate(self.client)
        rows = ["timestamp,consumption_kwh"]
        for day in range(1, 3):
            for hour in range(24):
                if day == 2 and hour == 1:
                    continue
                rows.append(
                    f"2025-01-{day:02d} {hour:02d}:00:00,1"
                )
        bill_id, analysis_id = self.save_bill_comparison_inputs(
            bill_fields={
                "billing_period": "01-Jan-2025 to 02-Jan-2025",
                "units_consumed_kwh": "47 kWh",
            },
            csv_content=("\n".join(rows) + "\n").encode(),
        )

        response = self.client.post(
            "/api/bill-comparisons",
            json={"bill_id": bill_id, "analysis_id": analysis_id},
        )

        self.assertEqual(response.status_code, 200)
        comparison = response.get_json()["comparison"]
        self.assertEqual(comparison["status"], "insufficient_data")
        self.assertEqual(comparison["csv_consumption_kwh"], 47)
        self.assertEqual(comparison["coverage"]["covered_dates"], 2)
        self.assertEqual(comparison["coverage"]["missing_dates"], [])
        self.assertEqual(comparison["coverage"]["missing_intervals"], 1)
        self.assertEqual(comparison["coverage"]["significant_gap_count"], 1)

    def test_bill_comparison_rejects_off_grid_interval_records(self):
        self.authenticate(self.client)
        rows = ["timestamp,consumption_kwh"]
        for hour in range(24):
            rows.append(f"2025-01-01 {hour:02d}:00:00,1")
        rows.append("2025-01-01 00:30:00,1")
        bill_id, analysis_id = self.save_bill_comparison_inputs(
            bill_fields={
                "billing_period": "01-Jan-2025 to 01-Jan-2025",
                "units_consumed_kwh": "25 kWh",
            },
            csv_content=("\n".join(rows) + "\n").encode(),
        )

        response = self.client.post(
            "/api/bill-comparisons",
            json={"bill_id": bill_id, "analysis_id": analysis_id},
        )

        self.assertEqual(response.status_code, 200)
        comparison = response.get_json()["comparison"]
        self.assertEqual(comparison["status"], "insufficient_data")
        self.assertEqual(comparison["coverage"]["missing_intervals"], 0)
        self.assertEqual(comparison["coverage"]["unmatched_records"], 1)
        self.assertIsNone(comparison["difference_kwh"])

    def test_bill_comparison_includes_billing_end_date_but_excludes_next_day(self):
        self.authenticate(self.client)
        csv_content = (
            b"timestamp,consumption_kwh\n"
            b"2025-01-01 00:00:00,1\n"
            b"2025-01-02 00:00:00,2\n"
            b"2025-01-03 00:00:00,3\n"
            b"2025-01-04 00:00:00,100\n"
        )
        bill_id, analysis_id = self.save_bill_comparison_inputs(
            bill_fields={
                "billing_period": "01-Jan-2025 to 03-Jan-2025",
                "units_consumed_kwh": "6 kWh",
            },
            csv_content=csv_content,
        )

        response = self.client.post(
            "/api/bill-comparisons",
            json={"bill_id": bill_id, "analysis_id": analysis_id},
        )

        self.assertEqual(response.status_code, 200)
        comparison = response.get_json()["comparison"]
        self.assertEqual(comparison["status"], "complete")
        self.assertEqual(comparison["csv_consumption_kwh"], 6)
        self.assertEqual(comparison["difference_kwh"], 0)

    def test_bill_comparison_handles_missing_bill_units_and_period(self):
        self.authenticate(self.client)
        cases = (
            (
                {"billing_period": "01-Jan-2025 to 03-Jan-2025"},
                "Bill-reported consumption is unavailable or could not be parsed.",
            ),
            (
                {"units_consumed_kwh": "6 kWh"},
                "The bill's billing period is unavailable or could not be parsed.",
            ),
        )
        for fields, expected_message in cases:
            with self.subTest(fields=fields):
                bill_id, analysis_id = self.save_bill_comparison_inputs(
                    bill_fields=fields
                )
                response = self.client.post(
                    "/api/bill-comparisons",
                    json={"bill_id": bill_id, "analysis_id": analysis_id},
                )

                self.assertEqual(response.status_code, 200)
                comparison = response.get_json()["comparison"]
                self.assertEqual(comparison["status"], "insufficient_data")
                self.assertEqual(
                    comparison["status_message"],
                    expected_message,
                )
                self.assertIsNone(comparison["difference_kwh"])

    def test_bill_comparison_handles_empty_dataset(self):
        self.authenticate(self.client)
        bill_id, analysis_id = self.save_bill_comparison_inputs(
            csv_content=b"timestamp,consumption_kwh\n"
        )

        response = self.client.post(
            "/api/bill-comparisons",
            json={"bill_id": bill_id, "analysis_id": analysis_id},
        )

        self.assertEqual(response.status_code, 200)
        comparison = response.get_json()["comparison"]
        self.assertEqual(comparison["status"], "insufficient_data")
        self.assertIsNone(comparison["csv_consumption_kwh"])
        self.assertEqual(comparison["coverage"]["observed_records"], 0)
        self.assertEqual(comparison["coverage"]["covered_dates"], 0)

    def test_bill_and_analysis_selectors_and_comparison_enforce_ownership(self):
        self.authenticate(self.client, "owner@example.com")
        owner_bill_id, owner_analysis_id = (
            self.save_bill_comparison_inputs("owner@example.com")
        )
        other_bill_id, other_analysis_id = (
            self.save_bill_comparison_inputs("other@example.com")
        )

        bills_response = self.client.get("/api/electricity-bills")
        analyses_response = self.client.get("/api/analyses")
        self.assertEqual(
            [bill["bill_id"] for bill in bills_response.get_json()["bills"]],
            [owner_bill_id],
        )
        self.assertNotIn(
            "raw_text",
            bills_response.get_json()["bills"][0],
        )
        self.assertEqual(
            [
                analysis["analysis_id"]
                for analysis in analyses_response.get_json()["analyses"]
            ],
            [owner_analysis_id],
        )

        other_client = app_module.app.test_client()
        self.authenticate(other_client, "other@example.com")
        foreign_bill = other_client.post(
            "/api/bill-comparisons",
            json={
                "bill_id": owner_bill_id,
                "analysis_id": other_analysis_id,
            },
        )
        foreign_analysis = other_client.post(
            "/api/bill-comparisons",
            json={
                "bill_id": other_bill_id,
                "analysis_id": owner_analysis_id,
            },
        )
        self.assertEqual(foreign_bill.status_code, 404)
        self.assertEqual(foreign_analysis.status_code, 404)

    def test_bill_upload_extracts_and_persists_user_scoped_results(self):
        self.authenticate(self.client)
        response = self.client.post(
            "/api/electricity-bills",
            data={
                "user_id": "forged-user-id",
                "file": (io.BytesIO(b"\xff\xd8\xffimage"), "power-bill.jpg"),
            },
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 201)
        bill = response.get_json()["bill"]
        user_id = app_module._user_id_from_email("owner@example.com")
        object_key = self.s3_client.put_calls[0]["Key"]
        self.assertRegex(
            object_key,
            rf"^users/{user_id}/bills/{bill['bill_id']}\.jpg$",
        )
        self.assertEqual(
            self.s3_client.put_calls[0]["ServerSideEncryption"],
            "AES256",
        )
        self.assertNotIn("ACL", self.s3_client.put_calls[0])
        self.assertEqual(
            self.textract_client.calls[0]["Document"],
            {"Bytes": b"\xff\xd8\xffimage"},
        )
        self.assertEqual(
            self.textract_client.calls[0]["FeatureTypes"],
            ["FORMS", "QUERIES"],
        )
        self.assertEqual(
            {query["Alias"] for query in self.textract_client.calls[0][
                "QueriesConfig"
            ]["Queries"]},
            {
                "billing_period",
                "bill_date",
                "due_date",
                "total_amount_payable",
                "units_consumed_kwh",
                "consumer_account_number",
                "meter_number",
            },
        )
        saved_bill = app_module.bill_extraction_repository.get_for_user(
            bill["bill_id"],
            user_id,
        )
        self.assertEqual(saved_bill["fields"]["bill_date"], "2025-01-05")
        self.assertEqual(saved_bill["raw_text"], "Bill details")
        self.assertEqual(saved_bill["storage_key"], object_key)
        self.assertIsNone(
            app_module.bill_extraction_repository.get_for_user(
                bill["bill_id"],
                "different-user",
            )
        )
        self.assertNotIn("raw_text", bill)

    def test_bill_upload_keeps_missing_fields_unavailable(self):
        self.authenticate(self.client)
        app_module.bill_extractor = TextractElectricityBillExtractor(
            textract_client=FakeTextractClient(
                response=textract_response({"bill_date": "2025-03-01"})
            )
        )

        response = self.client.post(
            "/api/electricity-bills",
            data={"file": (io.BytesIO(b"\x89PNG\r\n\x1a\nimage"), "bill.png")},
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 201)
        fields = response.get_json()["bill"]["fields"]
        self.assertEqual(fields["bill_date"], "2025-03-01")
        self.assertIsNone(fields["due_date"])
        self.assertIsNone(fields["units_consumed_kwh"])
        self.assertEqual(
            self.s3_client.put_calls[0]["Key"].split(".")[-1],
            "png",
        )

    def test_bill_upload_rejects_invalid_file_type_and_size(self):
        self.authenticate(self.client)
        invalid_extension = self.client.post(
            "/api/electricity-bills",
            data={"file": (io.BytesIO(b"image"), "bill.gif")},
            content_type="multipart/form-data",
        )
        invalid_signature = self.client.post(
            "/api/electricity-bills",
            data={"file": (io.BytesIO(b"not a jpeg"), "bill.jpg")},
            content_type="multipart/form-data",
        )
        oversized = self.client.post(
            "/api/electricity-bills",
            data={
                "file": (
                    io.BytesIO(b"\xff\xd8\xff" + b"x" * (10 * 1024 * 1024)),
                    "large.jpg",
                )
            },
            content_type="multipart/form-data",
        )

        self.assertEqual(invalid_extension.status_code, 400)
        self.assertEqual(invalid_signature.status_code, 400)
        self.assertEqual(oversized.status_code, 413)
        self.assertEqual(self.s3_client.put_calls, [])

    def test_bill_textract_failure_is_safe_and_cleans_up_s3_object(self):
        self.authenticate(self.client)
        failure = ClientError(
            {
                "Error": {
                    "Code": "AccessDeniedException",
                    "Message": "private AWS failure details",
                }
            },
            "AnalyzeDocument",
        )
        self.textract_client.error = failure

        response = self.client.post(
            "/api/electricity-bills",
            data={"file": (io.BytesIO(b"\xff\xd8\xffimage"), "bill.jpg")},
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 502)
        self.assertNotIn("AccessDeniedException", response.get_data(as_text=True))
        self.assertNotIn("private AWS failure details", response.get_data(as_text=True))
        self.assertEqual(
            self.s3_client.delete_calls[0]["Key"],
            self.s3_client.put_calls[0]["Key"],
        )
        self.assertEqual(
            app_module.bill_extraction_repository.get_for_user(
                self.s3_client.put_calls[0]["Key"].split("/")[-1].split(".")[0],
                app_module._user_id_from_email("owner@example.com"),
            ),
            None,
        )

    def test_bill_with_no_useful_details_returns_clear_error(self):
        self.authenticate(self.client)
        app_module.bill_extractor = TextractElectricityBillExtractor(
            textract_client=FakeTextractClient(response={"Blocks": []})
        )

        response = self.client.post(
            "/api/electricity-bills",
            data={"file": (io.BytesIO(b"\xff\xd8\xffimage"), "bill.jpg")},
            content_type="multipart/form-data",
        )

        self.assertEqual(response.status_code, 422)
        self.assertIn("Could not detect useful bill details", response.get_json()["message"])
        self.assertEqual(len(self.s3_client.delete_calls), 1)

    def test_bill_ocr_failure_returns_safe_error_and_cleans_up_s3_object(self):
        self.authenticate(self.client)
        with patch.object(
            app_module.bill_extractor,
            "extract",
            side_effect=BillOCRProcessingError("private OCR failure details"),
        ):
            response = self.client.post(
                "/api/electricity-bills",
                data={
                    "file": (
                        io.BytesIO(b"\xff\xd8\xffimage"),
                        "bill.jpg",
                    )
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 502)
        self.assertNotIn(
            "private OCR failure details",
            response.get_data(as_text=True),
        )
        self.assertEqual(
            self.s3_client.delete_calls[0]["Key"],
            self.s3_client.put_calls[0]["Key"],
        )

    def test_registration_login_logout_and_business_profile(self):
        registration = self.client.post(
            "/api/register",
            json={
                "full_name": "Test Owner",
                "email": "owner@example.com",
                "password": "secure-test-password",
            },
        )
        self.assertEqual(registration.status_code, 201)

        login = self.client.post(
            "/api/login",
            json={
                "email": "owner@example.com",
                "password": "secure-test-password",
            },
        )
        self.assertEqual(login.status_code, 200)
        self.assertEqual(
            login.get_json()["redirect_url"],
            "/pages/profile.html",
        )
        self.assertTrue(self.client.get("/api/me").get_json()["authenticated"])

        profile = self.client.post(
            "/api/profile",
            json={
                "businessName": "Test Shop",
                "businessType": "retail",
                "openingTime": "09:00",
                "closingTime": "17:00",
                "lowOccupancy": "12:00 - 13:00",
                "equipment": "Lighting",
            },
        )
        self.assertEqual(profile.status_code, 200)
        self.assertEqual(
            self.client.get("/api/profile").get_json()["profile"]["businessName"],
            "Test Shop",
        )

        self.assertEqual(self.client.post("/logout").status_code, 302)
        self.assertEqual(self.client.get("/api/me").status_code, 401)


if __name__ == "__main__":
    unittest.main()
