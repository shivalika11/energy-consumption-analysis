import json
import os
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Protocol

import boto3


class UploadedFileStorage(Protocol):
    """Contract for storing original uploaded dataset bytes."""

    def save(self, storage_key: str, content: bytes) -> str:
        ...

    def read(self, storage_key: str) -> bytes:
        ...

    def delete(self, storage_key: str) -> None:
        ...


class AnalysisResultRepository(Protocol):
    """Contract for persisting and retrieving analysis results."""

    def save(self, result: dict[str, Any], storage_key: str) -> None:
        ...

    def list_for_user(
        self, user_id: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        ...

    def get_for_user(
        self, analysis_id: str, user_id: str
    ) -> dict[str, Any] | None:
        ...

    def get_upload_for_user(
        self, analysis_id: str, user_id: str
    ) -> dict[str, str] | None:
        ...


class LocalUploadedFileStorage:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def save(self, storage_key: str, content: bytes) -> str:
        path = self.directory / storage_key
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return storage_key

    def read(self, storage_key: str) -> bytes:
        return (self.directory / storage_key).read_bytes()

    def delete(self, storage_key: str) -> None:
        path = self.directory / storage_key
        if path.exists():
            path.unlink()


class S3UploadedFileStorage:
    def __init__(
        self,
        bucket_name: str | None = None,
        region_name: str | None = None,
        s3_client=None,
    ):
        self.bucket_name = bucket_name or os.getenv("S3_BUCKET_NAME")
        self.region_name = (
            region_name or os.getenv("AWS_REGION") or "ap-south-1"
        )
        if not self.bucket_name:
            raise ValueError("S3_BUCKET_NAME must be configured for S3 storage.")

        self.s3_client = s3_client or boto3.client(
            "s3", region_name=self.region_name
        )

    def save(self, storage_key: str, content: bytes) -> str:
        self.s3_client.put_object(
            Bucket=self.bucket_name,
            Key=storage_key,
            Body=content,
            ServerSideEncryption="AES256",
        )
        return storage_key

    def read(self, storage_key: str) -> bytes:
        response = self.s3_client.get_object(
            Bucket=self.bucket_name,
            Key=storage_key,
        )
        body = response["Body"]
        try:
            return body.read()
        finally:
            body.close()

    def delete(self, storage_key: str) -> None:
        self.s3_client.delete_object(
            Bucket=self.bucket_name,
            Key=storage_key,
        )


class LocalAnalysisResultRepository:
    def __init__(self, database_path):
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS analyses (
                    analysis_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    original_filename TEXT NOT NULL,
                    file_type TEXT NOT NULL,
                    uploaded_at TEXT NOT NULL,
                    analyzed_at TEXT NOT NULL,
                    metrics_json TEXT NOT NULL,
                    charts_json TEXT NOT NULL,
                    recommendations_json TEXT NOT NULL,
                    warnings_json TEXT NOT NULL,
                    storage_key TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS analyses_user_time "
                "ON analyses (user_id, analyzed_at DESC)"
            )

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _public_result(row):
        if row is None:
            return None
        return {
            "analysis_id": row["analysis_id"],
            "user_id": row["user_id"],
            "original_filename": row["original_filename"],
            "file_type": row["file_type"],
            "uploaded_at": row["uploaded_at"],
            "analyzed_at": row["analyzed_at"],
            "metrics": json.loads(row["metrics_json"]),
            "charts": json.loads(row["charts_json"]),
            "recommendations": json.loads(row["recommendations_json"]),
            "warnings": json.loads(row["warnings_json"]),
        }

    def save(self, result: dict[str, Any], storage_key: str) -> None:
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO analyses (
                    analysis_id, user_id, original_filename, file_type,
                    uploaded_at, analyzed_at, metrics_json, charts_json,
                    recommendations_json, warnings_json, storage_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    result["analysis_id"],
                    result["user_id"],
                    result["original_filename"],
                    result["file_type"],
                    result["uploaded_at"],
                    result["analyzed_at"],
                    json.dumps(result["metrics"]),
                    json.dumps(result["charts"]),
                    json.dumps(result["recommendations"]),
                    json.dumps(result["warnings"]),
                    storage_key,
                ),
            )

    def list_for_user(
        self, user_id: str, limit: int = 50
    ) -> list[dict[str, Any]]:
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT * FROM analyses
                WHERE user_id = ?
                ORDER BY analyzed_at DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
        return [self._public_result(row) for row in rows]

    def get_for_user(
        self, analysis_id: str, user_id: str
    ) -> dict[str, Any] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM analyses
                WHERE analysis_id = ? AND user_id = ?
                """,
                (analysis_id, user_id),
            ).fetchone()
        return self._public_result(row)

    def get_upload_for_user(
        self, analysis_id: str, user_id: str
    ) -> dict[str, str] | None:
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT file_type, storage_key FROM analyses
                WHERE analysis_id = ? AND user_id = ?
                """,
                (analysis_id, user_id),
            ).fetchone()
        if row is None:
            return None
        return {
            "file_type": row["file_type"],
            "storage_key": row["storage_key"],
        }


class LocalBillExtractionRepository:
    def __init__(self, database_path):
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS electricity_bills (
                    bill_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    original_filename TEXT NOT NULL,
                    file_type TEXT NOT NULL,
                    uploaded_at TEXT NOT NULL,
                    extracted_at TEXT NOT NULL,
                    fields_json TEXT NOT NULL,
                    raw_text TEXT NOT NULL,
                    storage_key TEXT NOT NULL
                )
                """
            )
            connection.execute(
                "CREATE INDEX IF NOT EXISTS bills_user_time "
                "ON electricity_bills (user_id, extracted_at DESC)"
            )

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.database_path, timeout=10)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    @staticmethod
    def _public_result(row):
        if row is None:
            return None
        return {
            "bill_id": row["bill_id"],
            "user_id": row["user_id"],
            "original_filename": row["original_filename"],
            "file_type": row["file_type"],
            "uploaded_at": row["uploaded_at"],
            "extracted_at": row["extracted_at"],
            "fields": json.loads(row["fields_json"]),
            "raw_text": row["raw_text"],
            "storage_key": row["storage_key"],
        }

    def save(self, bill, storage_key):
        with self._connect() as connection:
            connection.execute(
                """
                INSERT INTO electricity_bills (
                    bill_id, user_id, original_filename, file_type,
                    uploaded_at, extracted_at, fields_json, raw_text,
                    storage_key
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    bill["bill_id"],
                    bill["user_id"],
                    bill["original_filename"],
                    bill["file_type"],
                    bill["uploaded_at"],
                    bill["extracted_at"],
                    json.dumps(bill["fields"]),
                    bill["raw_text"],
                    storage_key,
                ),
            )

    def get_for_user(self, bill_id, user_id):
        with self._connect() as connection:
            row = connection.execute(
                """
                SELECT * FROM electricity_bills
                WHERE bill_id = ? AND user_id = ?
                """,
                (bill_id, user_id),
            ).fetchone()
        return self._public_result(row)

    def list_for_user(self, user_id, limit=50):
        with self._connect() as connection:
            rows = connection.execute(
                """
                SELECT bill_id, original_filename, file_type, extracted_at,
                    fields_json
                FROM electricity_bills
                WHERE user_id = ?
                ORDER BY extracted_at DESC
                LIMIT ?
                """,
                (user_id, limit),
            ).fetchall()
        return [
            {
                "bill_id": row["bill_id"],
                "original_filename": row["original_filename"],
                "file_type": row["file_type"],
                "extracted_at": row["extracted_at"],
                "fields": json.loads(row["fields_json"]),
            }
            for row in rows
        ]


class LocalNotificationEventRepository:
    def __init__(self, database_path):
        self.database_path = Path(database_path)
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        with self._connect() as connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS notification_events (
                    event_key TEXT PRIMARY KEY,
                    category TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    completed_at TEXT
                )
                """
            )

    @contextmanager
    def _connect(self):
        connection = sqlite3.connect(self.database_path, timeout=10)
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def claim(self, event_key, category, created_at):
        with self._connect() as connection:
            cursor = connection.execute(
                """
                INSERT OR IGNORE INTO notification_events (
                    event_key, category, status, created_at
                ) VALUES (?, ?, 'pending', ?)
                """,
                (event_key, category, created_at),
            )
        return cursor.rowcount == 1

    def mark_sent(self, event_key, completed_at):
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE notification_events
                SET status = 'sent', completed_at = ?
                WHERE event_key = ? AND status = 'pending'
                """,
                (completed_at, event_key),
            )

    def mark_failed(self, event_key, completed_at):
        with self._connect() as connection:
            connection.execute(
                """
                UPDATE notification_events
                SET status = 'failed', completed_at = ?
                WHERE event_key = ? AND status = 'pending'
                """,
                (completed_at, event_key),
            )
