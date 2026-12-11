import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Protocol


class UploadedFileStorage(Protocol):
    """Contract for storing original uploaded dataset bytes."""

    def save(self, storage_key: str, content: bytes) -> str:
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


class LocalUploadedFileStorage:
    def __init__(self, directory):
        self.directory = Path(directory)
        self.directory.mkdir(parents=True, exist_ok=True)

    def save(self, storage_key: str, content: bytes) -> str:
        path = self.directory / storage_key
        path.write_bytes(content)
        return storage_key

    def delete(self, storage_key: str) -> None:
        path = self.directory / storage_key
        if path.exists():
            path.unlink()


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
