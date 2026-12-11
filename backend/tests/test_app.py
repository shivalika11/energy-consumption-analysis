import io
import os
import sys
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("SECRET_KEY", "unit-test-secret-key")
os.environ.setdefault("AWS_EC2_METADATA_DISABLED", "true")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from botocore.exceptions import ClientError
import pandas as pd
from werkzeug.security import generate_password_hash

import app as app_module
from storage import LocalAnalysisResultRepository, LocalUploadedFileStorage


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
        self.client = app_module.app.test_client()

    def tearDown(self):
        self.temp_dir.cleanup()

    def authenticate(self, client, email="owner@example.com"):
        with client.session_transaction() as session:
            session["user_email"] = email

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
