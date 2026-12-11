import io
import sys
import unittest
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from analysis import DatasetError, analyze_bytes


class AnalysisTests(unittest.TestCase):
    def test_daily_average_uses_only_dates_with_valid_records(self):
        content = (
            "timestamp,consumption_kwh\n"
            "2025-01-01 09:00:00,2\n"
            "2025-01-01 10:00:00,4\n"
            "2025-01-02 09:00:00,\n"
            "2025-01-03 09:00:00,3\n"
        ).encode()

        result = analyze_bytes(
            content,
            "csv",
            {"opening_time": "09:00", "closing_time": "17:00"},
        )

        self.assertEqual(result["metrics"]["total_consumption_kwh"], 9)
        self.assertEqual(result["metrics"]["days_with_valid_records"], 2)
        self.assertEqual(result["metrics"]["average_daily_consumption_kwh"], 4.5)
        self.assertTrue(any("were excluded" in warning for warning in result["warnings"]))
        self.assertTrue(any("not counted as zero" in warning for warning in result["warnings"]))

    def test_sampling_gaps_are_reported_without_imputation(self):
        content = (
            "timestamp,consumption_kwh\n"
            "2025-01-01 09:00:00,1\n"
            "2025-01-01 10:00:00,2\n"
            "2025-01-01 12:00:00,3\n"
        ).encode()

        result = analyze_bytes(content, "csv")

        self.assertEqual(result["metrics"]["sampling_gap_count"], 1)
        self.assertTrue(any("sampling gap" in warning for warning in result["warnings"]))
        self.assertEqual(result["metrics"]["total_consumption_kwh"], 6)

    def test_irregular_sampling_warns_about_period_comparisons(self):
        content = (
            "timestamp,consumption_kwh\n"
            "2025-01-01 09:00:00,1\n"
            "2025-01-01 09:30:00,2\n"
            "2025-01-01 10:15:00,3\n"
        ).encode()

        result = analyze_bytes(content, "csv")

        self.assertTrue(result["metrics"]["irregular_sampling"])
        self.assertTrue(any("irregular" in warning for warning in result["warnings"]))

    def test_xlsx_is_analyzed_with_interval_energy_units(self):
        workbook = io.BytesIO()
        pd.DataFrame({
            "timestamp": ["2025-01-01 09:00:00", "2025-01-01 10:00:00"],
            "consumption_kwh": [1.25, 2.75],
        }).to_excel(workbook, index=False)

        result = analyze_bytes(workbook.getvalue(), "xlsx")

        self.assertEqual(result["metrics"]["total_consumption_kwh"], 4)
        self.assertEqual(result["metrics"]["peak_interval_consumption_kwh"], 2.75)

    def test_bundled_sample_is_valid_but_not_loaded_implicitly(self):
        sample_path = (
            Path(__file__).resolve().parents[1]
            / "sample_data"
            / "sample_consumption.csv"
        )

        result = analyze_bytes(sample_path.read_bytes(), "csv")

        self.assertEqual(result["metrics"]["record_count"], 48)
        self.assertEqual(result["metrics"]["expected_interval_minutes"], 30)

    def test_rejects_instantaneous_kw_column(self):
        content = b"timestamp,kw\n2025-01-01 09:00:00,2\n"

        with self.assertRaisesRegex(DatasetError, "consumption_kwh"):
            analyze_bytes(content, "csv")

    def test_business_period_uses_interval_start(self):
        content = (
            "timestamp,consumption_kwh\n"
            "2025-01-01 08:30:00,1\n"
            "2025-01-01 09:00:00,2\n"
            "2025-01-01 12:00:00,3\n"
            "2025-01-01 17:00:00,4\n"
        ).encode()

        result = analyze_bytes(
            content,
            "csv",
            {
                "opening_time": "09:00",
                "closing_time": "17:00",
                "low_occupancy": "12:00 - 13:00",
            },
        )

        periods = result["metrics"]["business_periods"]
        self.assertEqual(periods["after_hours_kwh"], 5)
        self.assertEqual(periods["business_hours_kwh"], 2)
        self.assertEqual(periods["low_occupancy_kwh"], 3)

    def test_recommendations_reference_measured_period_share(self):
        content = (
            "timestamp,consumption_kwh\n"
            "2025-01-01 08:00:00,10\n"
            "2025-01-01 09:00:00,1\n"
            "2025-01-01 18:00:00,4\n"
        ).encode()

        result = analyze_bytes(
            content,
            "csv",
            {"opening_time": "09:00", "closing_time": "17:00"},
        )

        self.assertIn("93.3%", result["recommendations"][0])

    def test_incomplete_business_profile_does_not_break_analysis(self):
        content = (
            "timestamp,consumption_kwh\n"
            "2025-01-01 09:00:00,1\n"
            "2025-01-01 10:00:00,2\n"
        ).encode()

        result = analyze_bytes(
            content,
            "csv",
            {"low_occupancy": "12:00 - 13:00"},
        )

        self.assertIsNone(
            result["metrics"]["business_periods"]["low_occupancy_percent"]
        )


if __name__ == "__main__":
    unittest.main()
