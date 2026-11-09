"""Offline tests for the pullers' parsing logic, using small hand-made fixtures."""

from tieout.data.edgar import reduce_facts
from tieout.data.holdings import latest_13f, parse_info_table
from tieout.data.macro import parse_fred_csv


def fact(val, start, end, filed="2025-02-01", form="10-K"):
    p = {"val": val, "end": end, "filed": filed, "form": form, "fy": 2024, "fp": "FY", "accn": "0000-test"}
    if start:
        p["start"] = start
    return p


FACTS = {
    "cik": 1234,
    "entityName": "Example Corp",
    "facts": {
        "us-gaap": {
            "Revenues": {
                "units": {
                    "USD": [
                        fact(9e9, "2023-01-01", "2023-12-31", filed="2024-02-01"),
                        fact(10e9, "2024-01-01", "2024-12-31"),
                        fact(2.5e9, "2024-10-01", "2024-12-31", form="10-Q"),  # quarterly: ignored
                    ]
                }
            },
            "OperatingIncomeLoss": {"units": {"USD": [fact(1.5e9, "2024-01-01", "2024-12-31")]}},
            "PaymentsToAcquirePropertyPlantAndEquipment": {"units": {"USD": [fact(4e8, "2024-01-01", "2024-12-31")]}},
            "CashAndCashEquivalentsAtCarryingValue": {"units": {"USD": [fact(2e9, None, "2024-12-31")]}},
            "LongTermDebtNoncurrent": {"units": {"USD": [fact(5e9, None, "2024-12-31")]}},
            "LongTermDebtCurrent": {"units": {"USD": [fact(5e8, None, "2024-12-31")]}},
            "IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest": {
                "units": {"USD": [fact(1.4e9, "2024-01-01", "2024-12-31")]}
            },
            "IncomeTaxExpenseBenefit": {"units": {"USD": [fact(2.8e8, "2024-01-01", "2024-12-31")]}},
            "WeightedAverageNumberOfDilutedSharesOutstanding": {
                "units": {"shares": [fact(250e6, "2024-01-01", "2024-12-31")]}
            },
        }
    },
}


def test_reduce_facts_picks_latest_annual_values():
    rec = reduce_facts(FACTS, "EXM", "Industrials")
    assert rec["fiscal_year_end"] == "2024-12-31"
    assert rec["revenue"] == 10000.0
    assert rec["operating_income"] == 1500.0
    assert rec["debt"] == 5500.0 and rec["net_debt"] == 3500.0
    assert rec["tax_rate"] == 0.2
    assert rec["diluted_shares"] == 250.0
    assert "dna" in rec["missing"]


def test_parse_13f_info_table_with_namespace():
    xml = """<informationTable xmlns="http://www.sec.gov/edgar/document/thirteenf/informationtable">
      <infoTable><nameOfIssuer>EXAMPLE CORP</nameOfIssuer><titleOfClass>COM</titleOfClass>
      <cusip>123456789</cusip><value>1000000</value>
      <shrsOrPrnAmt><sshPrnamt>5000</sshPrnamt><sshPrnamtType>SH</sshPrnamtType></shrsOrPrnAmt></infoTable>
    </informationTable>"""
    rows = parse_info_table(xml)
    assert rows == [
        {
            "issuer": "EXAMPLE CORP",
            "class": "COM",
            "cusip": "123456789",
            "value_usd": "1000000",
            "shares": "5000",
            "put_call": "",
        }
    ]


def test_latest_13f_skips_other_forms():
    subs = {
        "filings": {
            "recent": {
                "form": ["SC 13D", "13F-HR"],
                "accessionNumber": ["a", "b"],
                "reportDate": ["2025-01-01", "2024-12-31"],
            }
        }
    }
    assert latest_13f(subs) == ("b", "2024-12-31")


def test_parse_fred_csv_drops_missing():
    text = "observation_date,DGS10\n2025-01-02,4.57\n2025-01-03,.\n2025-01-06,4.62\n"
    assert parse_fred_csv(text) == [("2025-01-02", 4.57), ("2025-01-06", 4.62)]
