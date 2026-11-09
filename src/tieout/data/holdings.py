"""Pull the latest 13F-HR holdings of the reference fund from SEC EDGAR.

Writes data/raw/13f/<cik>_<accession>.csv and latest.csv with columns:
issuer, class, cusip, value_usd, shares, put_call
"""

from __future__ import annotations

import csv
import xml.etree.ElementTree as ET
from pathlib import Path

from tieout.config import load_universe, raw_dir
from tieout.data.http import SecClient

SUBMISSIONS_URL = "https://data.sec.gov/submissions/CIK{cik:010d}.json"
INDEX_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/index.json"
FILE_URL = "https://www.sec.gov/Archives/edgar/data/{cik}/{acc}/{name}"


def latest_13f(submissions: dict) -> tuple[str, str] | None:
    """Return (accession number, report date) of the most recent 13F-HR."""
    recent = submissions.get("filings", {}).get("recent", {})
    for form, acc, period in zip(
        recent.get("form", []), recent.get("accessionNumber", []), recent.get("reportDate", []), strict=False
    ):
        if form == "13F-HR":
            return acc, period
    return None


def parse_info_table(xml_text: str) -> list[dict]:
    """Parse a 13F information table. Namespaces vary, so match on local tag names."""
    root = ET.fromstring(xml_text)

    def local(tag: str) -> str:
        return tag.rsplit("}", 1)[-1]

    rows = []
    for node in root.iter():
        if local(node.tag) != "infoTable":
            continue
        fields: dict[str, str] = {}
        for child in node.iter():
            fields.setdefault(local(child.tag), (child.text or "").strip())
        rows.append(
            {
                "issuer": fields.get("nameOfIssuer", ""),
                "class": fields.get("titleOfClass", ""),
                "cusip": fields.get("cusip", ""),
                # Since 2023 filers report value in whole dollars (previously thousands).
                "value_usd": fields.get("value", ""),
                "shares": fields.get("sshPrnamt", ""),
                "put_call": fields.get("putCall", ""),
            }
        )
    return rows


def pull(root: Path | None = None) -> Path:
    cfg = load_universe(root)
    fund = cfg["reference_fund"]
    cik = int(fund["cik"])
    client = SecClient(cfg["sec"]["user_agent"], cfg["sec"].get("min_seconds_between_requests", 0.2))

    found = latest_13f(client.get_json(SUBMISSIONS_URL.format(cik=cik)))
    if not found:
        raise SystemExit(f"No 13F-HR found for CIK {cik}. Check reference_fund.cik in configs/universe.yaml")
    acc, period = found
    acc_path = acc.replace("-", "")
    index = client.get_json(INDEX_URL.format(cik=cik, acc=acc_path))
    names = [item["name"] for item in index.get("directory", {}).get("item", [])]
    xml_names = [n for n in names if n.lower().endswith(".xml") and "primary_doc" not in n.lower()]
    if not xml_names:
        raise SystemExit(f"No information table XML in filing {acc}; files: {names}")

    rows: list[dict] = []
    for name in xml_names:
        rows = parse_info_table(client.get(FILE_URL.format(cik=cik, acc=acc_path, name=name)).text)
        if rows:
            break

    out_dir = raw_dir(root) / "13f"
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{cik}_{acc_path}.csv"
    for target in (path, out_dir / "latest.csv"):
        with open(target, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=["issuer", "class", "cusip", "value_usd", "shares", "put_call"])
            writer.writeheader()
            writer.writerows(rows)
    print(f"13f: {fund['name']} period {period}, {len(rows)} holdings -> {path}")
    return path
