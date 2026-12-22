# SPDX-License-Identifier: Apache-2.0
"""cldrFormats.py <version>: write openfurrow/i18n/cldr.json, how each locale writes numbers and moments, from a release of Unicode's cldr-json."""

from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

folder = Path(__file__).parent.parent / "openfurrow" / "i18n"
source = "https://raw.githubusercontent.com/unicode-org/cldr-json/{version}/{path}"


def fetched(version: str, path: str) -> str:
  with urllib.request.urlopen(source.format(version=version, path=path), timeout=60) as answer:
    return answer.read().decode("utf-8")


def formatOf(version: str, locale: str) -> dict:
  name = "en" if locale == "en-US" else locale
  numbers = json.loads(fetched(version, f"cldr-json/cldr-numbers-full/main/{name}/numbers.json"))["main"][name]["numbers"]
  calendar = json.loads(fetched(version, f"cldr-json/cldr-dates-full/main/{name}/ca-gregorian.json"))["main"][name]["dates"]["calendars"]["gregorian"]
  if numbers["defaultNumberingSystem"] != "latn" or numbers["decimalFormats-numberSystem-latn"]["standard"] != "#,##0.###":
    raise ValueError(f"{locale} writes its numbers in a way formatting.py does not know")
  symbols = numbers["symbols-numberSystem-latn"]
  short, periods = calendar["timeFormats"]["short"], calendar["dayPeriods"]["format"]["abbreviated"]
  return {
    "decimalSeparator": symbols["decimal"], "groupSeparator": symbols["group"], "minusSign": symbols["minusSign"], "leastGrouped": int(numbers["minimumGroupingDigits"]),
    "date": calendar["dateTimeFormats"]["availableFormats"]["yMd"], "time": short, "timeWithSeconds": calendar["timeFormats"]["medium"],
    "moment": calendar["dateTimeFormats"]["short"], "beforeNoon": periods["am"], "afterNoon": periods["pm"]}


def main() -> None:
  version = sys.argv[1]
  locales = sorted(path.stem for path in (folder / "locales").glob("*.json"))
  table = {"version": version, "locales": {locale: formatOf(version, locale) for locale in locales}}
  (folder / "cldr.json").write_text(json.dumps(table, indent=2) + "\n", encoding="utf-8", newline="\n")
  (folder / "cldrLicence.txt").write_text(fetched(version, "LICENSE"), encoding="utf-8", newline="\n")


if __name__ == "__main__":
  main()
