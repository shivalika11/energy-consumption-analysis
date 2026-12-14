import io
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from storage import S3UploadedFileStorage


class FakeS3Client:
    def __init__(self, fail_on_put=False):
        self.put_calls = []
        self.delete_calls = []
        self.fail_on_put = fail_on_put
        self.objects = {}

    def put_object(self, **kwargs):
        self.put_calls.append(kwargs)
        if self.fail_on_put:
            raise RuntimeError("simulated S3 upload failure")
        self.objects[kwargs["Key"]] = kwargs["Body"]

    def get_object(self, **kwargs):
        return {"Body": io.BytesIO(self.objects[kwargs["Key"]])}

    def delete_object(self, **kwargs):
        self.delete_calls.append(kwargs)


class S3UploadedFileStorageTests(unittest.TestCase):
    def test_save_uses_bucket_key_content_and_server_side_encryption(self):
        client = FakeS3Client()
        storage = S3UploadedFileStorage(
            bucket_name="private-test-bucket",
            region_name="ap-south-1",
            s3_client=client,
        )

        returned_key = storage.save(
            "users/user-id/analyses/analysis-id.csv",
            b"timestamp,consumption_kwh\n",
        )

        self.assertEqual(
            client.put_calls,
            [{
                "Bucket": "private-test-bucket",
                "Key": "users/user-id/analyses/analysis-id.csv",
                "Body": b"timestamp,consumption_kwh\n",
                "ServerSideEncryption": "AES256",
            }],
        )
        self.assertEqual(returned_key, client.put_calls[0]["Key"])

    def test_delete_removes_the_requested_object(self):
        client = FakeS3Client()
        storage = S3UploadedFileStorage(
            bucket_name="private-test-bucket",
            s3_client=client,
        )

        storage.delete("users/user-id/analyses/analysis-id.xlsx")

        self.assertEqual(
            client.delete_calls,
            [{
                "Bucket": "private-test-bucket",
                "Key": "users/user-id/analyses/analysis-id.xlsx",
            }],
        )

    def test_read_returns_object_content_from_s3(self):
        client = FakeS3Client()
        client.objects["users/user-id/analyses/analysis-id.csv"] = b"data"
        storage = S3UploadedFileStorage(
            bucket_name="private-test-bucket",
            s3_client=client,
        )

        content = storage.read("users/user-id/analyses/analysis-id.csv")

        self.assertEqual(content, b"data")

    def test_missing_bucket_configuration_is_reported(self):
        with patch.dict(os.environ, {}, clear=True):
            with self.assertRaisesRegex(ValueError, "S3_BUCKET_NAME"):
                S3UploadedFileStorage()

    def test_upload_failure_is_propagated(self):
        client = FakeS3Client(fail_on_put=True)
        storage = S3UploadedFileStorage(
            bucket_name="private-test-bucket",
            s3_client=client,
        )

        with self.assertRaisesRegex(RuntimeError, "simulated S3 upload failure"):
            storage.save("users/user-id/analyses/analysis-id.csv", b"data")
        self.assertEqual(len(client.put_calls), 1)


if __name__ == "__main__":
    unittest.main()
