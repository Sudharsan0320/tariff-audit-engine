"""Seeded misbills: does the audit flag a bill that is actually wrong?

Proves detection: seeded errors must produce the expected verdict and exact delta. A one-cent
difference on a direct line still matches; two cents is flagged (design doc B4).

Every value here is invented (synthetic utility, rates and bill). Each test builds its own temporary SQLite database with
src/create_db.py and its own mapping file, so no existing database is read or written.

Fixture: one schedule, one version from 2025-01-01, a $10.00 flat customer charge and a
$0.10000/kWh energy charge; one bill of 1,000 kWh. Correct bill: $10.00 + $100.00 = $110.00,
plus a zero line ($0.00) and a tax line ($1.00) that is out of scope.

Known limit: the audit first requires every mapped label to appear on some bill in the
mapping's date window. A direct line missing from every such bill is refused at that census,
not reported as MISSING.

Expected amounts and deltas are worked by hand below. delta = billed - expected.
"""

import json
import os
import sqlite3
import subprocess
import sys
from decimal import Decimal
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.audit_bills import run_audits  # noqa: E402

BASIC = "Customer Charge"
ENERGY = "Energy Charge"
ZERO = "Sample Zero Adjustment"
TAX = "Sample Tax"

RATE = Decimal("0.10000")
BASIC_EXPECTED = Decimal("10.00")
ENERGY_EXPECTED = Decimal("100.00")  # 1,000 kWh x 0.10000

BILL_ID = 1
SCHEDULE = "X1"
STATE = "ZZ"
UTILITY = "Example Test Utility"

MAPPING = {
    "mapping_version": "synthetic-1",
    # Wide on purpose: a bill moved to an uncovered date must stay inside the label census,
    # so that the refusal comes from tariff version resolution and not from the census.
    "pilot_bill_to": {"from": "2020-01-01", "through": "2030-12-31"},
    "tariff_identity": {"state": STATE, "utility": UTILITY},
    "eligibility": {"schedule_code": SCHEDULE, "status": "established", "reason": "Invented."},
    # The engine requires an alternative schedule; naming the same one keeps a single version.
    "alternative_schedule": {
        "schedule_code": SCHEDULE,
        "eligibility_status": "not_established",
        "eligibility_note": "Invented.",
    },
    "labels": {
        BASIC: {"disposition": "direct", "component_type": "basic_customer_charge",
                "evidence": "Invented."},
        ENERGY: {"disposition": "direct", "component_type": "distribution_energy",
                 "evidence": "Invented."},
        ZERO: {"disposition": "zero_expected", "evidence": "Invented."},
        TAX: {"disposition": "out_of_scope", "reason": "Tax.", "evidence": "Invented."},
    },
}


class Fixture:
    def __init__(self, conn, mapping_path):
        self.conn = conn
        self.mapping_path = mapping_path

    def change(self, sql, *params):
        cursor = self.conn.execute(sql, params)
        assert cursor.rowcount == 1, f"mutation touched {cursor.rowcount} rows: {sql}"
        self.conn.commit()

    def bill_line(self, label, amount):
        self.change("UPDATE bill_charges SET amount = ? WHERE bill_id = ? AND line_label = ?",
                    amount, BILL_ID, label)

    def audit(self):
        result = run_audits(self.conn, self.mapping_path, bill_ids=[BILL_ID])
        return result["reports"][0]

    def add_second_bill(self):
        """A second correct bill for April, carrying the same four lines."""
        self.conn.execute(
            "INSERT INTO bills(id, account_number, bill_from, bill_to, billing_days, schedule_code,"
            " total_consumption_kwh, total_billed, source_file)"
            " VALUES (2, 'TEST-1', '2025-04-01', '2025-04-30', 30, ?, 1000, 111.00, 'synthetic')",
            (SCHEDULE,),
        )
        self.conn.execute(
            "INSERT INTO bill_charges(bill_id, line_label, amount)"
            " SELECT 2, line_label, amount FROM bill_charges WHERE bill_id = ?",
            (BILL_ID,),
        )
        self.conn.execute(
            "INSERT INTO bill_determinants(bill_id, label, determinant_type, value)"
            " VALUES (2, 'Total kWh', 'total_consumption', 1000)"
        )
        self.conn.commit()

    def audit_counts(self):
        return tuple(
            self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in ("audit_runs", "audit_lines")
        )


@pytest.fixture
def fixture(tmp_path):
    database = tmp_path / "synthetic.db"
    env = {k: v for k, v in os.environ.items() if k not in ("TARIFF_DB_URL", "TARIFF_DB_PATH")}
    env["TARIFF_DB_PATH"] = str(database)
    subprocess.run([sys.executable, str(ROOT / "src" / "create_db.py")],
                   cwd=tmp_path, env=env, check=True, capture_output=True)

    mapping_path = tmp_path / "mapping.json"
    mapping_path.write_text(json.dumps(MAPPING), encoding="utf-8")

    conn = sqlite3.connect(database)
    conn.execute(
        "INSERT INTO tariff_versions(id, state, utility, schedule_code, version, effective_from,"
        " effective_to, status, schedule_kind) VALUES (1, ?, ?, ?, 1, '2025-01-01', NULL,"
        " 'active', 'schedule')",
        (STATE, UTILITY, SCHEDULE),
    )
    conn.executemany(
        "INSERT INTO tariff_components(id, tariff_version_id, component_type, rate, unit,"
        " source_page, source_cell) VALUES (?, 1, ?, ?, ?, 1, ?)",
        [
            (1, "basic_customer_charge", 10.00, "usd_per_month", "invented row 1"),
            (2, "distribution_energy", 0.10000, "usd_per_kwh", "invented row 2"),
        ],
    )
    conn.execute("INSERT INTO accounts(account_number, customer_name) VALUES ('TEST-1', 'Test')")
    conn.execute(
        "INSERT INTO bills(id, account_number, bill_from, bill_to, billing_days, schedule_code,"
        " total_consumption_kwh, total_billed, source_file)"
        " VALUES (?, 'TEST-1', '2025-03-01', '2025-03-31', 30, ?, 1000, 111.00, 'synthetic')",
        (BILL_ID, SCHEDULE),
    )
    conn.executemany(
        "INSERT INTO bill_charges(bill_id, line_label, amount) VALUES (?, ?, ?)",
        [(BILL_ID, BASIC, 10.00), (BILL_ID, ENERGY, 100.00), (BILL_ID, ZERO, 0.00),
         (BILL_ID, TAX, 1.00)],
    )
    conn.execute(
        "INSERT INTO bill_determinants(bill_id, label, determinant_type, value)"
        " VALUES (?, 'Total kWh', 'total_consumption', 1000)",
        (BILL_ID,),
    )
    conn.commit()
    yield Fixture(conn, mapping_path)
    conn.close()


def line(report, label):
    matches = [item for item in report["lines"] if item["line_label"] == label]
    assert len(matches) == 1, f"{label}: {len(matches)} verdict rows"
    return matches[0]


def assert_line(report, label, verdict, expected, delta):
    item = line(report, label)
    assert item["verdict"] == verdict
    assert Decimal(item["expected_amount"]) == Decimal(expected)
    assert Decimal(item["delta"]) == Decimal(delta)


def assert_flags(report, *expected):
    actual = [(f["type"], f["line_label"], Decimal(f["impact"])) for f in report["flags"]]
    assert actual == [(kind, label, Decimal(impact)) for kind, label, impact in expected]


def assert_clean(report):
    assert len(report["lines"]) == 4
    assert_line(report, BASIC, "MATCH", BASIC_EXPECTED, "0.00")
    assert_line(report, ENERGY, "MATCH", ENERGY_EXPECTED, "0.00")
    assert_line(report, ZERO, "MATCH", "0.00", "0.00")
    tax = line(report, TAX)
    assert tax["verdict"] == "OUT-OF-SCOPE"
    assert tax["expected_amount"] is None and tax["delta"] is None
    assert report["like_for_like_totals"] == {
        "billed": "110.00", "expected": "110.00", "delta": "0.00"}
    assert_flags(report)


def test_00_control_correct_bill_first(fixture):
    assert_clean(fixture.audit())


def test_01_energy_one_dollar_high_is_over(fixture):
    fixture.bill_line(ENERGY, 101.00)
    report = fixture.audit()
    assert_line(report, ENERGY, "OVER", ENERGY_EXPECTED, "1.00")
    assert_flags(report, ("MISBILL-OVERCHARGE", ENERGY, "1.00"))


def test_02_energy_one_dollar_low_is_under(fixture):
    fixture.bill_line(ENERGY, 99.00)
    report = fixture.audit()
    assert_line(report, ENERGY, "UNDER", ENERGY_EXPECTED, "-1.00")
    assert_flags(report, ("MISBILL-UNDERCHARGE", ENERGY, "-1.00"))


def test_03_removed_energy_line_is_missing(fixture):
    fixture.add_second_bill()
    fixture.change("DELETE FROM bill_charges WHERE bill_id = ? AND line_label = ?", BILL_ID, ENERGY)
    result = run_audits(fixture.conn, fixture.mapping_path, bill_ids=[BILL_ID, 2])
    mutated, untouched = result["reports"]
    assert (mutated["bill_id"], untouched["bill_id"]) == (BILL_ID, 2)
    assert_line(mutated, ENERGY, "MISSING", ENERGY_EXPECTED, "-100.00")
    assert_flags(mutated, ("MISSING", ENERGY, "-100.00"))
    assert_clean(untouched)


def test_missing_line_on_every_pilot_bill_refuses_at_census(fixture):
    """Known limit: with no bill left carrying the label, there is a refusal, not MISSING."""
    fixture.change("DELETE FROM bill_charges WHERE bill_id = ? AND line_label = ?", BILL_ID, ENERGY)
    before = fixture.audit_counts()
    with pytest.raises(ValueError, match=r"label census .* not_in_census=\['Energy Charge'\]"):
        fixture.audit()
    assert before == (0, 0)
    assert fixture.audit_counts() == before


def test_04_raised_kwh_with_old_amount_is_under(fixture):
    fixture.change("UPDATE bill_determinants SET value = 1100 WHERE bill_id = ?"
                   " AND determinant_type = 'total_consumption'", BILL_ID)
    report = fixture.audit()
    # 1,100 kWh x 0.10000 = 110.00; billed stays 100.00
    assert_line(report, ENERGY, "UNDER", RATE * 1100, "-10.00")
    # The only other direct line is flat and does not use the determinant.
    assert_line(report, BASIC, "MATCH", BASIC_EXPECTED, "0.00")
    assert_flags(report, ("MISBILL-UNDERCHARGE", ENERGY, "-10.00"))


def test_05_uncovered_period_is_refused_and_writes_nothing(fixture):
    assert_clean(fixture.audit())
    before = fixture.audit_counts()
    assert before == (1, 4)
    fixture.change("UPDATE bills SET bill_from = '2024-11-01', bill_to = '2024-11-30' WHERE id = ?",
                   BILL_ID)
    with pytest.raises(ValueError, match=r"Expected exactly one active version .* found 0"):
        fixture.audit()
    assert fixture.audit_counts() == before


def test_06_non_zero_amount_on_zero_line_is_violation(fixture):
    fixture.bill_line(ZERO, 5.00)
    report = fixture.audit()
    assert_line(report, ZERO, "ZERO-VIOLATION", "0.00", "5.00")
    assert_flags(report, ("ZERO-VIOLATION", ZERO, "5.00"))


def test_07a_one_cent_high_still_matches(fixture):
    fixture.bill_line(ENERGY, 100.01)
    report = fixture.audit()
    assert_line(report, ENERGY, "MATCH", ENERGY_EXPECTED, "0.01")
    assert_flags(report)


def test_07b_two_cents_high_is_over(fixture):
    fixture.bill_line(ENERGY, 100.02)
    report = fixture.audit()
    assert_line(report, ENERGY, "OVER", ENERGY_EXPECTED, "0.02")
    assert_flags(report, ("MISBILL-OVERCHARGE", ENERGY, "0.02"))


def test_07c_one_cent_low_still_matches(fixture):
    fixture.bill_line(ENERGY, 99.99)
    report = fixture.audit()
    assert_line(report, ENERGY, "MATCH", ENERGY_EXPECTED, "-0.01")
    assert_flags(report)


def test_07d_two_cents_low_is_under(fixture):
    fixture.bill_line(ENERGY, 99.98)
    report = fixture.audit()
    assert_line(report, ENERGY, "UNDER", ENERGY_EXPECTED, "-0.02")
    assert_flags(report, ("MISBILL-UNDERCHARGE", ENERGY, "-0.02"))


def test_99_control_correct_bill_last(fixture):
    assert_clean(fixture.audit())
