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


def test_reduce_facts_fallbacks():
    """Derived operating income, split pre-tax income, shares in millions, debt from noncurrent only."""
    year = ("2024-01-01", "2024-12-31")
    facts = {
        "facts": {
            "us-gaap": {
                "Revenues": {"units": {"USD": [fact(10e9, *year)]}},
                "IncomeLossFromContinuingOperationsBeforeIncomeTaxesDomestic": {"units": {"USD": [fact(6e8, *year)]}},
                "IncomeLossFromContinuingOperationsBeforeIncomeTaxesForeign": {"units": {"USD": [fact(4e8, *year)]}},
                "InterestExpense": {"units": {"USD": [fact(2e8, *year)]}},
                "Depreciation": {"units": {"USD": [fact(3e8, *year)]}},
                "DepreciationDepletionAndAmortization": {"units": {"USD": [fact(5e8, *year)]}},
                "LongTermDebtCurrent": {"units": {"USD": [fact(9e8, None, "2024-12-31")]}},
                "WeightedAverageNumberOfDilutedSharesOutstanding": {"units": {"shares": [fact(716.4, *year)]}},
            }
        }
    }
    rec = reduce_facts(facts, "FBK", "Industrials")
    assert rec["pretax_income"] == 1000.0
    assert rec["operating_income"] == 1200.0  # pre-tax plus interest expense
    assert rec["dna"] == 500.0  # largest of the nested D&A tags
    assert rec["diluted_shares"] == 716.4 and rec["warnings"]
    assert "debt" in rec["missing"]  # never built from the current portion alone
    assert any(d.startswith("operating_income") for d in rec["derived"])


def test_shares_fall_back_to_basic():
    year = ("2024-01-01", "2024-12-31")
    facts = {
        "facts": {
            "us-gaap": {
                "Revenues": {"units": {"USD": [fact(10e9, *year)]}},
                "WeightedAverageNumberOfSharesOutstandingBasic": {"units": {"shares": [fact(4.305e9, *year)]}},
            }
        }
    }
    rec = reduce_facts(facts, "XOMX", "Energy")
    assert rec["diluted_shares"] == 4305.0
    assert any("WeightedAverageNumberOfSharesOutstandingBasic" in d for d in rec["derived"])
