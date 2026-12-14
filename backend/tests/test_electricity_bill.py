import io
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from PIL import Image

import electricity_bill
from electricity_bill import (
    BillExtractionError,
    BillOCRProcessingError,
    TesseractElectricityBillExtractor,
    TextractElectricityBillExtractor,
    create_bill_extractor,
)


class FakeTextractClient:
    def __init__(self, blocks):
        self.blocks = blocks
        self.calls = []

    def analyze_document(self, **kwargs):
        self.calls.append(kwargs)
        return {"Blocks": self.blocks}


class ElectricityBillExtractorTests(unittest.TestCase):
    @staticmethod
    def png_bytes():
        image_bytes = io.BytesIO()
        Image.new("RGB", (4, 4), color="white").save(image_bytes, format="PNG")
        return image_bytes.getvalue()

    def test_tesseract_extracts_fields_and_raw_text(self):
        raw_text = (
            "Consumer Account Number: 123456789\n"
            "Meter No: MTR-001\n"
            "Billing Period: 01-Jan-2025 to 31-Jan-2025\n"
            "Bill Date: 01-Feb-2025\n"
            "Due Date: 20-Feb-2025\n"
            "Units Consumed (kWh): 240\n"
            "Total Amount Payable: INR 1,250"
        )
        with patch(
            "electricity_bill.pytesseract.image_to_string",
            return_value=raw_text,
        ) as image_to_string:
            result = TesseractElectricityBillExtractor().extract(
                self.png_bytes()
            )

        self.assertEqual(result["raw_text"], raw_text)
        self.assertEqual(
            result["fields"],
            {
                "billing_period": "01-Jan-2025 to 31-Jan-2025",
                "bill_date": "01-Feb-2025",
                "due_date": "20-Feb-2025",
                "total_amount_payable": "INR 1,250",
                "units_consumed_kwh": "240",
                "consumer_account_number": "123456789",
                "meter_number": "MTR-001",
            },
        )
        self.assertTrue(hasattr(image_to_string.call_args.args[0], "size"))

    def test_tesseract_extracts_values_from_multiple_labels_on_same_lines(self):
        raw_text = (
            "Bill Date: 08-Nov-2026 Billing period: "
            "01-Oct-2026 to 31-Oct-2026 Units Consumed: 318 kWh\n"
            "Total payable: INR 2,746.00 Due Date: 25-Nov-2026 "
            "Consumer/Account Number: DEMO-9031-6624 "
            "Billing period: 01-Oct-2026 to 31-Oct-2026\n"
            "Meter Number: MTR-DEMO-552981 "
            "Tariff category: Small Commercial - LT"
        )
        with patch(
            "electricity_bill.pytesseract.image_to_string",
            return_value=raw_text,
        ):
            result = TesseractElectricityBillExtractor().extract(
                self.png_bytes()
            )

        self.assertEqual(
            result["fields"],
            {
                "billing_period": "01-Oct-2026 to 31-Oct-2026",
                "bill_date": "08-Nov-2026",
                "due_date": "25-Nov-2026",
                "total_amount_payable": "INR 2,746.00",
                "units_consumed_kwh": "318 kWh",
                "consumer_account_number": "DEMO-9031-6624",
                "meter_number": "MTR-DEMO-552981",
            },
        )

    def test_tesseract_extracts_explicit_consumption_after_meter_readings(self):
        raw_text = (
            "Previous reading: 12,450\n"
            "Current reading: 12,695\n"
            "Units consumed:\n"
            "245 kWh"
        )
        with patch(
            "electricity_bill.pytesseract.image_to_string",
            return_value=raw_text,
        ):
            result = TesseractElectricityBillExtractor().extract(
                self.png_bytes()
            )

        self.assertEqual(result["fields"]["units_consumed_kwh"], "245 kWh")

    def test_tesseract_does_not_infer_consumption_from_meter_readings(self):
        raw_text = (
            "Previous reading: 12,450\n"
            "Current reading: 12,695"
        )
        with patch(
            "electricity_bill.pytesseract.image_to_string",
            return_value=raw_text,
        ):
            result = TesseractElectricityBillExtractor().extract(
                self.png_bytes()
            )

        self.assertIsNone(result["fields"]["units_consumed_kwh"])

    def test_tesseract_recognizes_rupee_symbol_for_total_amount(self):
        with patch(
            "electricity_bill.pytesseract.image_to_string",
            return_value="Total payable: ₹ 1,099.50",
        ):
            result = TesseractElectricityBillExtractor().extract(
                self.png_bytes()
            )

        self.assertEqual(
            result["fields"]["total_amount_payable"],
            "₹ 1,099.50",
        )
        self.assertTrue(
            all(
                value is None
                for field_name, value in result["fields"].items()
                if field_name != "total_amount_payable"
            )
        )

    def test_tesseract_leaves_undetected_fields_null(self):
        with patch(
            "electricity_bill.pytesseract.image_to_string",
            return_value="Bill Date: 01-Feb-2025",
        ):
            result = TesseractElectricityBillExtractor().extract(
                self.png_bytes()
            )

        self.assertEqual(result["fields"]["bill_date"], "01-Feb-2025")
        self.assertTrue(
            all(
                value is None
                for name, value in result["fields"].items()
                if name != "bill_date"
            )
        )

    def test_tesseract_ocr_failure_is_reported(self):
        with patch(
            "electricity_bill.pytesseract.image_to_string",
            side_effect=OSError("Tesseract executable unavailable"),
        ):
            with self.assertRaises(BillOCRProcessingError):
                TesseractElectricityBillExtractor().extract(self.png_bytes())

    def test_tesseract_command_comes_from_environment(self):
        command = r"C:\Program Files\Tesseract-OCR\tesseract.exe"
        with patch.dict(os.environ, {"TESSERACT_CMD": command}):
            extractor = TesseractElectricityBillExtractor()

        self.assertEqual(extractor.tesseract_cmd, command)
        self.assertEqual(electricity_bill.pytesseract.pytesseract.tesseract_cmd, command)

    def test_backend_selection_defaults_to_tesseract_and_keeps_textract(self):
        with patch.dict(os.environ, {}, clear=True):
            with patch(
                "electricity_bill.TesseractElectricityBillExtractor"
            ) as tesseract:
                create_bill_extractor()
                tesseract.assert_called_once_with()

        with patch.dict(os.environ, {"BILL_OCR_BACKEND": "textract"}):
            with patch(
                "electricity_bill.TextractElectricityBillExtractor"
            ) as textract:
                create_bill_extractor(region_name="ap-south-1")
            textract.assert_called_once_with(region_name="ap-south-1")

    def test_backend_selection_rejects_unknown_engine(self):
        with self.assertRaisesRegex(ValueError, "BILL_OCR_BACKEND"):
            create_bill_extractor("unknown")

    def test_extracts_query_answer_and_raw_text(self):
        client = FakeTextractClient([
            {
                "BlockType": "QUERY",
                "Id": "query-date",
                "Query": {"Alias": "bill_date"},
                "Relationships": [{
                    "Type": "ANSWER",
                    "Ids": ["result-date"],
                }],
            },
            {
                "BlockType": "QUERY_RESULT",
                "Id": "result-date",
                "Text": "04/12/2025",
                "Confidence": 98.5,
            },
            {
                "BlockType": "LINE",
                "Text": "Electricity Bill 04/12/2025",
            },
        ])
        extractor = TextractElectricityBillExtractor(
            textract_client=client
        )

        result = extractor.extract(b"test image bytes")

        self.assertEqual(result["fields"]["bill_date"], "04/12/2025")
        self.assertIsNone(result["fields"]["due_date"])
        self.assertEqual(result["raw_text"], "Electricity Bill 04/12/2025")
        self.assertEqual(
            client.calls[0]["FeatureTypes"],
            ["FORMS", "QUERIES"],
        )
        self.assertEqual(
            client.calls[0]["Document"],
            {"Bytes": b"test image bytes"},
        )

    def test_uses_form_fields_when_query_does_not_return_an_answer(self):
        client = FakeTextractClient([
            {
                "BlockType": "KEY_VALUE_SET",
                "Id": "key-date",
                "EntityTypes": ["KEY"],
                "Relationships": [
                    {"Type": "CHILD", "Ids": ["word-date"]},
                    {"Type": "VALUE", "Ids": ["value-date"]},
                ],
            },
            {
                "BlockType": "WORD",
                "Id": "word-date",
                "Text": "Bill Date",
            },
            {
                "BlockType": "KEY_VALUE_SET",
                "Id": "value-date",
                "EntityTypes": ["VALUE"],
                "Relationships": [{
                    "Type": "CHILD",
                    "Ids": ["word-date-value"],
                }],
            },
            {
                "BlockType": "WORD",
                "Id": "word-date-value",
                "Text": "01-Jan-2025",
            },
        ])
        extractor = TextractElectricityBillExtractor(
            textract_client=client
        )

        result = extractor.extract(b"test image bytes")

        self.assertEqual(result["fields"]["bill_date"], "01-Jan-2025")

    def test_ignores_low_confidence_answers_and_reports_no_useful_data(self):
        client = FakeTextractClient([
            {
                "BlockType": "QUERY",
                "Id": "query-amount",
                "Query": {"Alias": "total_amount_payable"},
                "Relationships": [{
                    "Type": "ANSWER",
                    "Ids": ["result-amount"],
                }],
            },
            {
                "BlockType": "QUERY_RESULT",
                "Id": "result-amount",
                "Text": "INR 900",
                "Confidence": 25,
            },
            {
                "BlockType": "LINE",
                "Text": "Electricity supply invoice",
            },
        ])
        extractor = TextractElectricityBillExtractor(
            textract_client=client
        )

        with self.assertRaises(BillExtractionError):
            extractor.extract(b"test image bytes")


if __name__ == "__main__":
    unittest.main()
