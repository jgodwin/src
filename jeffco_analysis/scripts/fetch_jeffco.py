"""Download Jeffco (Jefferson County, CO R-1) personnel + finance data.

Source: Urban Institute Education Data API, which republishes
  - NCES Common Core of Data (CCD) district directory + staff (personnel)
  - US Census Bureau Annual Survey of School System Finances (F-33)

Jeffco LEAID = 0802340.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError

LEAID = "0802340"
BASE = "https://educationdata.urban.org/api/v1"
DIR_YEARS = range(1986, 2024)
FIN_YEARS = range(1991, 2023)
OUT = Path(__file__).resolve().parent.parent / "data"
OUT.mkdir(parents=True, exist_ok=True)


def fetch_json(url: str, retries: int = 4) -> dict | None:
    for attempt in range(retries):
        try:
            req = Request(url, headers={"User-Agent": "jeffco-analysis/1.0"})
            with urlopen(req, timeout=30) as r:
                return json.loads(r.read())
        except HTTPError as e:
            if e.code == 404:
                return None
            if attempt == retries - 1:
                print(f"  HTTP {e.code} {url}", file=sys.stderr)
                return None
            time.sleep(2 ** attempt)
        except URLError as e:
            if attempt == retries - 1:
                print(f"  {e} {url}", file=sys.stderr)
                return None
            time.sleep(2 ** attempt)
    return None


def fetch_year(endpoint: str, year: int) -> list[dict]:
    rows: list[dict] = []
    url = f"{BASE}/{endpoint}/{year}/?{urlencode({'leaid': LEAID})}"
    while url:
        data = fetch_json(url)
        if not data:
            break
        rows.extend(data.get("results", []))
        url = data.get("next")
    return rows


def main() -> int:
    print(f"Fetching directory rows {DIR_YEARS.start}..{DIR_YEARS.stop - 1}")
    directory: list[dict] = []
    for y in DIR_YEARS:
        rows = fetch_year("school-districts/ccd/directory", y)
        if rows:
            print(f"  {y}: {len(rows)} row(s)")
            directory.extend(rows)

    print(f"Fetching finance rows {FIN_YEARS.start}..{FIN_YEARS.stop - 1}")
    finance: list[dict] = []
    for y in FIN_YEARS:
        rows = fetch_year("school-districts/ccd/finance", y)
        if rows:
            print(f"  {y}: {len(rows)} row(s)")
            finance.extend(rows)

    (OUT / "directory.json").write_text(json.dumps(directory, indent=2))
    (OUT / "finance.json").write_text(json.dumps(finance, indent=2))
    print(f"Wrote {len(directory)} directory rows, {len(finance)} finance rows to {OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
