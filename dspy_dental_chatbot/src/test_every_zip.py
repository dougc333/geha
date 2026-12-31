"""Every US ZIP code gets the rate code printed in the 2026 GEHA dental benefits guide.

GUIDE is typed from the picture of PDF page 10, not copied from rates_2026.json, so a misread row fails here.
data/us_zip_codes.txt lists the real ZIPs, one line per state and first three digits: "TX 752 01 02 ..." is 75201, 75202, ...
"""

import unittest
from pathlib import Path

from guide_tables import GuideTables

ZIPS = Path(__file__).resolve().parents[1] / "data" / "us_zip_codes.txt"

# state: [(first three digits, rate code), ...]; "rest" is "Rest of state", "Entire state" or "Entire area".
GUIDE = {
    "AK": [("rest", 5)], "AL": [("rest", 1)], "AR": [("rest", 1)],
    "AZ": [("850-853, 864", 3), ("rest", 2)],
    "CA": [("900-908, 910-928, 930-931, 933-935, 939-952, 954, 956-959", 5), ("rest", 4)],
    "CO": [("rest", 4)], "CT": [("060-063", 4), ("064-069", 5)], "DC": [("rest", 4)], "DE": [("rest", 3)],
    "FL": [("329-334, 349", 3), ("rest", 2)],
    "GA": [("300-303, 305-306, 311, 399", 3), ("rest", 2)],
    "GU": [("rest", 1)], "HI": [("rest", 3)], "IA": [("rest", 1)], "ID": [("rest", 2)],
    "IL": [("600-609, 613", 3), ("620, 622", 2), ("rest", 1)],
    "IN": [("460-462, 470, 472-473", 2), ("463, 464", 3), ("rest", 1)],
    "KS": [("660-662, 666", 2), ("rest", 1)], "KY": [("410", 2), ("rest", 1)], "LA": [("rest", 2)],
    "MA": [("012", 2), ("010-011, 013-027, 055", 4)],
    "MD": [("205-212, 214, 216-217", 4), ("219", 3), ("rest", 2)],
    "ME": [("039-042", 4), ("rest", 3)], "MI": [("480-485", 3), ("rest", 2)],
    "MN": [("550-551, 553-555, 563", 3), ("rest", 2)], "MO": [("rest", 2), ("726", 1)],
    "MS": [("rest", 1)], "MT": [("rest", 2)], "NC": [("rest", 2)], "ND": [("rest", 1)], "NE": [("rest", 1)], "NH": [("rest", 4)],
    "NJ": [("080-084", 3), ("070-079, 085-089", 5)], "NM": [("rest", 3)], "NV": [("897", 5), ("rest", 3)],
    "NY": [("005, 100-119, 124-126", 5), ("063", 4), ("120-123, 128, 140-143", 2), ("rest", 1)],
    "OH": [("430-433, 437, 440-443, 446-447, 450-455, 459", 2), ("rest", 1)],
    "OK": [("rest", 2)], "OR": [("rest", 3)],
    "PA": [("172-174", 4), ("180-181, 183", 5), ("189-196", 3), ("rest", 1)],
    "PR": [("rest", 1)], "RI": [("rest", 4)], "SC": [("rest", 2)], "SD": [("rest", 2)], "TN": [("rest", 2)],
    "TX": [("739, 750-754, 760-762, 770, 772-775, 780-782", 2), ("733, 786-787", 3), ("rest", 1)],
    "UT": [("rest", 2)], "VA": [("201, 205, 220-227", 4), ("rest", 2)], "VI": [("rest", 1)], "VT": [("rest", 2)],
    "WA": [("980-985", 5), ("986", 3), ("rest", 4)], "WI": [("540", 3), ("rest", 2)],
    "WV": [("254", 4), ("rest", 1)], "WY": [("834", 2), ("rest", 1)],
}


def printed_code(state: str, prefix: str) -> str | None:
    """The guide's rate code, or None when the guide does not list the place (military mail, American Samoa, ...)."""
    rows = GUIDE.get(state, [])
    for spec, code in rows:
        if spec != "rest" and any(part[:3] <= prefix <= part[-3:] for part in spec.split(", ")):
            return str(code)
    return next((str(code) for spec, code in rows if spec == "rest"), None)


class EveryZipCode(unittest.TestCase):
    def test_every_zip_code(self):
        tables = GuideTables()
        for line in ZIPS.read_text().splitlines():
            state, prefix, *endings = line.split()
            expected = printed_code(state, prefix)
            for ending in endings:
                with self.subTest(state=state, zip=prefix + ending):
                    if expected:
                        self.assertEqual(tables.rate_code(state, prefix + ending), expected)
                    else:
                        with self.assertRaises(ValueError):
                            tables.rate_code(state, prefix + ending)


if __name__ == "__main__":
    unittest.main()
