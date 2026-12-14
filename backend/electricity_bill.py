import io
import os
import re

import boto3
from PIL import Image
import pytesseract


FIELD_QUERIES = {
    "billing_period": (
        "billing_period",
        "What is the billing period?",
    ),
    "bill_date": (
        "bill_date",
        "What is the bill date?",
    ),
    "due_date": (
        "due_date",
        "What is the due date?",
    ),
    "total_amount_payable": (
        "total_amount_payable",
        "What is the total amount payable?",
    ),
    "units_consumed_kwh": (
        "units_consumed_kwh",
        "What is the total electricity units consumed in kWh?",
    ),
    "consumer_account_number": (
        "consumer_account_number",
        "What is the consumer or account number?",
    ),
    "meter_number": (
        "meter_number",
        "What is the meter number?",
    ),
}

FORM_FIELD_LABELS = {
    "billing_period": {
        "billingperiod",
        "billperiod",
        "billingcycle",
    },
    "bill_date": {
        "billdate",
        "dateofbill",
        "issuedate",
        "dateofissue",
    },
    "due_date": {
        "duedate",
        "paymentduedate",
    },
    "total_amount_payable": {
        "totalamountpayable",
        "amountpayable",
        "amountdue",
        "totaldue",
        "netpayable",
        "totalamount",
    },
    "units_consumed_kwh": {
        "totalunitsconsumed",
        "unitsconsumed",
        "energyconsumed",
        "kwhconsumed",
        "consumptionunits",
    },
    "consumer_account_number": {
        "consumernumber",
        "consumerno",
        "consumeraccountnumber",
        "accountnumber",
        "accountno",
    },
    "meter_number": {
        "meternumber",
        "meterno",
        "meterid",
    },
}

TESSERACT_FIELD_LABELS = {
    "billing_period": (
        r"billing\s+period|bill\s+period|billing\s+cycle|billing\s+month"
    ),
    "bill_date": (
        r"bill\s+date|date\s+of\s+bill|issue\s+date|date\s+of\s+issue"
    ),
    "due_date": r"due\s+date|payment\s+due\s+date",
    "total_amount_payable": (
        r"total\s+amount\s+payable|net\s+amount\s+payable|amount\s+payable|"
        r"total\s+bill\s+amount(?:\s+due)?|bill\s+amount\s+due|"
        r"total\s+amount|total\s+payable|bill\s+amount|amount\s+due|"
        r"total\s+due"
    ),
    "units_consumed_kwh": (
        r"units\s+consumed(?:\s*\(?\s*kwh\s*\)?)?|"
        r"energy\s+consumed(?:\s*\(?\s*kwh\s*\)?)?|"
        r"consumption\s+units|total\s+units(?:\s*\(?\s*kwh\s*\)?)?|"
        r"kwh\s+consumed"
    ),
    "consumer_account_number": (
        r"consumer\s*(?:[/|]\s*)?(?:account\s*)?(?:number|no\.?)|"
        r"account\s*(?:number|no\.?)|service\s*(?:number|no\.?)"
    ),
    "meter_number": r"meter\s*(?:number|no\.?|id)",
}

TESSERACT_NON_FIELD_LABELS = {
    "ignored": r"tariff\s+category",
}

TESSERACT_DATE = (
    r"\b\d{1,2}[-/\s]"
    r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|"
    r"Jun(?:e)?|Jul(?:y)?|Aug(?:ust)?|Sep(?:tember)?|Oct(?:ober)?|"
    r"Nov(?:ember)?|Dec(?:ember)?)"
    r"[-/\s]\d{4}\b"
)


class BillExtractionError(Exception):
    """Raised when Textract returns no useful electricity bill details."""


class BillOCRProcessingError(Exception):
    """Raised when the configured OCR engine cannot process a bill image."""


class TesseractElectricityBillExtractor:
    def __init__(self, tesseract_cmd=None):
        self.tesseract_cmd = tesseract_cmd or os.getenv(
            "TESSERACT_CMD",
            "tesseract",
        )
        pytesseract.pytesseract.tesseract_cmd = self.tesseract_cmd

    def extract(self, image_bytes):
        try:
            with Image.open(io.BytesIO(image_bytes)) as image:
                image.load()
                raw_text = pytesseract.image_to_string(image)
        except (
            OSError,
            pytesseract.TesseractNotFoundError,
            pytesseract.TesseractError,
        ) as error:
            raise BillOCRProcessingError(
                "Tesseract could not process the uploaded bill image."
            ) from error

        if not isinstance(raw_text, str):
            raise BillOCRProcessingError(
                "Tesseract returned an invalid OCR result."
            )

        fields = self._extract_fields(raw_text)
        return {
            "fields": fields,
            "raw_text": raw_text,
        }

    @staticmethod
    def _extract_fields(raw_text):
        labels = {
            **TESSERACT_FIELD_LABELS,
            **TESSERACT_NON_FIELD_LABELS,
        }
        alternatives = "|".join(
            f"(?P<{field_name}>{pattern})"
            for field_name, pattern in labels.items()
        )
        label_pattern = re.compile(
            rf"(?<![A-Za-z0-9])(?:{alternatives})"
            r"(?:\s*[:#=]\s*|\s+-\s*|\s+)",
            re.IGNORECASE,
        )
        matches = list(label_pattern.finditer(raw_text))
        fields = {field_name: None for field_name in TESSERACT_FIELD_LABELS}

        for index, match in enumerate(matches):
            field_name = match.lastgroup
            if field_name not in fields or fields[field_name] is not None:
                continue
            value_end = (
                matches[index + 1].start()
                if index + 1 < len(matches)
                else len(raw_text)
            )
            value = raw_text[match.end():value_end].strip(" \t\r\n:;|")
            fields[field_name] = TesseractElectricityBillExtractor._parse_value(
                field_name,
                value,
                match.group(0),
            )

        return fields

    @staticmethod
    def _parse_value(field_name, value, label):
        if field_name in ("bill_date", "due_date"):
            match = re.search(TESSERACT_DATE, value, re.IGNORECASE)
            return match.group(0) if match else None

        if field_name == "billing_period":
            match = re.search(
                rf"({TESSERACT_DATE})\s+to\s+({TESSERACT_DATE})",
                value,
                re.IGNORECASE,
            )
            return match.group(0) if match else None

        if field_name == "units_consumed_kwh":
            match = re.search(
                r"\b\d[\d,]*(?:\.\d+)?\s*kwh\b",
                value,
                re.IGNORECASE,
            )
            if match:
                return match.group(0).strip()
            if re.search(r"kwh", label, re.IGNORECASE):
                match = re.match(
                    r"\s*[:#=-]?\s*(\d[\d,]*(?:\.\d+)?)\b",
                    value,
                    re.IGNORECASE,
                )
                if match:
                    return match.group(1)
            return None

        if field_name == "total_amount_payable":
            match = re.search(
                r"(?:INR|₹)\s*\d[\d,]*(?:\.\d{1,2})?",
                value,
                re.IGNORECASE,
            )
            return match.group(0) if match else None

        if field_name in ("consumer_account_number", "meter_number"):
            match = re.search(r"\b[A-Za-z0-9][A-Za-z0-9/-]*", value)
            return match.group(0) if match else None

        return None


def create_bill_extractor(backend=None, region_name=None):
    selected_backend = (
        backend or os.getenv("BILL_OCR_BACKEND", "tesseract")
    ).strip().lower()
    if selected_backend == "tesseract":
        return TesseractElectricityBillExtractor()
    if selected_backend == "textract":
        return TextractElectricityBillExtractor(region_name=region_name)
    raise ValueError(
        "BILL_OCR_BACKEND must be set to 'tesseract' or 'textract'."
    )


class TextractElectricityBillExtractor:
    def __init__(self, textract_client=None, region_name=None):
        self.textract_client = textract_client or boto3.client(
            "textract",
            region_name=region_name,
        )

    def extract(self, image_bytes):
        response = self.textract_client.analyze_document(
            Document={"Bytes": image_bytes},
            FeatureTypes=["FORMS", "QUERIES"],
            QueriesConfig={
                "Queries": [
                    {"Alias": alias, "Text": text}
                    for alias, text in FIELD_QUERIES.values()
                ]
            },
        )
        blocks = response.get("Blocks", [])
        blocks_by_id = {
            block["Id"]: block
            for block in blocks
            if block.get("Id")
        }
        fields = {name: None for name in FIELD_QUERIES}

        for block in blocks:
            if block.get("BlockType") != "QUERY":
                continue
            query = block.get("Query", {})
            field_name = str(query.get("Alias", "")).lower()
            if field_name not in fields or fields[field_name] is not None:
                continue
            for relationship in block.get("Relationships", []):
                if relationship.get("Type") != "ANSWER":
                    continue
                answers = [
                    blocks_by_id.get(answer_id)
                    for answer_id in relationship.get("Ids", [])
                ]
                answers = [
                    answer for answer in answers
                    if answer and self._is_confident(answer)
                ]
                if answers:
                    answer = max(
                        answers,
                        key=lambda item: item.get("Confidence", 0) or 0,
                    )
                    fields[field_name] = self._clean_text(answer.get("Text"))
                    break

        self._fill_from_forms(blocks, blocks_by_id, fields)
        raw_text = "\n".join(
            text
            for text in (
                self._clean_text(block.get("Text"))
                for block in blocks
                if block.get("BlockType") == "LINE"
            )
            if text
        )

        if not any(fields.values()):
            raise BillExtractionError(
                "Textract did not detect useful electricity bill details."
            )

        return {
            "fields": fields,
            "raw_text": raw_text,
        }

    @staticmethod
    def _clean_text(value):
        if not isinstance(value, str):
            return None
        value = value.strip()
        return value or None

    @staticmethod
    def _is_confident(block):
        confidence = block.get("Confidence")
        if confidence is None:
            return True
        try:
            return float(confidence) >= 50
        except (TypeError, ValueError):
            return False

    @classmethod
    def _block_text(cls, block, blocks_by_id):
        text = cls._clean_text(block.get("Text"))
        if text:
            return text
        words = []
        for relationship in block.get("Relationships", []):
            if relationship.get("Type") != "CHILD":
                continue
            for child_id in relationship.get("Ids", []):
                child = blocks_by_id.get(child_id)
                if child:
                    child_text = cls._clean_text(child.get("Text"))
                    if child_text:
                        words.append(child_text)
        return " ".join(words) or None

    @classmethod
    def _fill_from_forms(cls, blocks, blocks_by_id, fields):
        labels_to_fields = {
            label: field_name
            for field_name, labels in FORM_FIELD_LABELS.items()
            for label in labels
        }
        for block in blocks:
            if (
                block.get("BlockType") != "KEY_VALUE_SET"
                or "KEY" not in block.get("EntityTypes", [])
            ):
                continue
            key = cls._block_text(block, blocks_by_id)
            normalized_key = re.sub(r"[^a-z0-9]", "", (key or "").lower())
            field_name = labels_to_fields.get(normalized_key)
            if field_name is None or fields[field_name] is not None:
                continue
            for relationship in block.get("Relationships", []):
                if relationship.get("Type") != "VALUE":
                    continue
                for value_id in relationship.get("Ids", []):
                    value_block = blocks_by_id.get(value_id)
                    if value_block and cls._is_confident(value_block):
                        value = cls._block_text(value_block, blocks_by_id)
                        if value:
                            fields[field_name] = value
                            break
                if fields[field_name] is not None:
                    break
