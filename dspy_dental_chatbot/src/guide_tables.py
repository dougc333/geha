"""Rate-code and premium lookups from pages 10-11 of the 2026 GEHA dental benefits guide.

The tables are in rates_2026.json, which read_guide.py writes straight from the PDF.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

RATES = Path(__file__).with_name("rates_2026.json")


class GuideTables:
    def __init__(self, rates: Path = RATES):
        data = json.loads(Path(rates).read_text(encoding="utf-8"))
        self.rate_rows = data["zips"]
        self.premiums = {tuple(key.split("|")): f"${cents / 100:.2f}" for key, cents in data["premiums_in_cents"].items()}

    def rate_code(self, state: str, zip_code: str) -> str:
        state = state.strip().upper()
        if not re.fullmatch(r"[A-Z]{2}", state):
            raise ValueError("Enter a two-letter state or territory abbreviation.")
        if not re.fullmatch(r"\d{5}(?:-\d{4})?", zip_code.strip()):
            raise ValueError("Enter a five-digit ZIP code.")
        prefix = int(zip_code.strip()[:3])
        rows = [row for row in self.rate_rows if row["state"] == state]
        if not rows:
            raise ValueError("That state or territory is not in the 2026 rate-code table.")
        listed = [row for row in rows if any(low <= prefix <= high for low, high in row["prefixes"])]
        for row in listed or [row for row in rows if row["rest"]]:
            return str(row["code"])
        raise ValueError("That ZIP prefix is not listed for the selected state.")

    def premium(self, plan: str, status: str, enrollment: str, rate_code: str) -> str:
        key = (plan.title(), status.title(), enrollment, str(rate_code))
        try:
            return self.premiums[key]
        except KeyError as error:
            raise ValueError(f"No 2026 premium found for {key}.") from error

    @staticmethod
    def period(status: str) -> str:
        return "biweekly" if status.lower() == "employed" else "monthly"
