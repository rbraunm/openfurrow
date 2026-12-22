# SPDX-License-Identifier: Apache-2.0
"""Tests for the localization scaffolding."""

import csv
import json
import re
from datetime import date, datetime, time
from pathlib import Path

import pytest

from openfurrow.analysis import MeanComparison
from openfurrow import (
  Application,
  ProductKind,
  RateBasis,
  Setting,
  SoilMoisture,
  TargetKind,
  TreatmentRole,
  TrialPackage,
  Workspace,
  defaultConfig,
  schemaVersion,
)
from openfurrow.i18n import (
  Catalog,
  FormattingError,
  MessageError,
  MessageStatus,
  availableLocales,
  formatDate,
  formatInteger,
  formatMoment,
  formatNumber,
  formatTime,
  loadCatalog,
  placeholdersIn,
  sourceLocale,
  translatorFor,
)
from storeHelpers import standardStudy

_localeDirectory = Path("openfurrow/i18n/locales")

_packageDict = {
  "schemaVersion": schemaVersion,
  "trial": {"trialCode": "L10N-1", "title": "Localization trial", "crop": "Barley",
            "season": "2025", "site": "Field A", "objective": "Compare treatments"},
  "treatments": [{"treatmentCode": code, "name": code} for code in ["A", "B", "C", "D"]],
  "design": {"designType": "rcbd", "replications": 3, "randomizationMethod": "sha256FisherYates1", "randomizationSeed": 7},
  "ratings": [
    {"ratingCode": "YIELD", "name": "Yield", "dataType": "numeric", "unit": "kg/ha", "minValue": 0}
  ],
  "assessments": [
    {"assessmentCode": "YIELD", "ratingCode": "YIELD"}
  ],
}
_values = {
  ("A", 1): 106, ("A", 2): 99, ("A", 3): 95, ("B", 1): 103, ("B", 2): 100, ("B", 3): 94,
  ("C", 1): 86, ("C", 2): 79, ("C", 3): 75, ("D", 1): 83, ("D", 2): 80, ("D", 3): 74,
}


@pytest.fixture
def workspace(tmp_path, newStore):
  ws = Workspace.create(newStore("trials"))
  package = TrialPackage.model_validate(_packageDict)
  ws.addPackage(package, standardStudy(ws))
  layout = ws.layoutFor("L10N-1")
  csvPath = tmp_path / "obs.csv"
  with csvPath.open("w", newline="", encoding="utf-8") as handle:
    writer = csv.writer(handle)
    writer.writerow(["plotNumber", "assessmentCode", "value"])
    for plot in sorted(layout.plots, key=lambda plot: plot.plotNumber):
      writer.writerow([plot.plotNumber, "YIELD", _values[(plot.treatmentCode, plot.block)]])
  ws.importObservations("L10N-1", str(csvPath), defaultConfig().importProfile)
  return ws


def testContentHashIsIdenticalAcrossLocales(workspace, tmp_path):
  before = workspace.contentHashFor("L10N-1")
  workspace.buildReport("L10N-1", locale="en-US")
  workspace.buildReport("L10N-1", locale="en-GB")
  assert workspace.contentHashFor("L10N-1") == before


def testReportedInputHashIsIdenticalAcrossLocales(workspace):
  def hashLine(locale):
    report = workspace.buildReport("L10N-1", locale=locale)
    return next(line for line in report.splitlines() if "SHA-256" in line).split(": ")[-1]

  assert hashLine("en-US") == hashLine("en-GB") == workspace.contentHashFor("L10N-1")


def testExchangeStaysLocaleNeutral(workspace, tmp_path):
  workspace.buildReport("L10N-1", locale="en-GB")
  csvPath = tmp_path / "out.csv"
  workspace.exportObservationsCsv("L10N-1", str(csvPath))
  text = csvPath.read_text(encoding="utf-8")
  assert "106.0" in text
  assert ";" not in text

  jsonPath = tmp_path / "out.json"
  workspace.exportDocument("L10N-1", str(jsonPath))
  document = json.loads(jsonPath.read_text(encoding="utf-8"))
  exported = [observation["value"] for observation in document["observations"]]
  assert sorted(exported) == sorted(float(value) for value in _values.values())


def testCommaDecimalLocaleFormatsDisplayButNotCanonical(workspace, tmp_path):
  assert formatNumber(1.5, "fr", decimals=1) == "1,5"
  assert formatNumber(1.5, "en-US", decimals=1) == "1.5"
  before = workspace.contentHashFor("L10N-1")
  workspace.exportDocument("L10N-1", str(tmp_path / "doc.json"))
  assert workspace.contentHashFor("L10N-1") == before


def testNoLocaleEmitsADoubledComparisonOperator(workspace):
  for locale in availableLocales():
    report = workspace.buildReport("L10N-1", locale=locale)
    for malformed in ("= <", "= >", "=<", "=>"):
      assert malformed not in report, f"{locale} report emitted '{malformed}'"


def testBelowThresholdProbabilityUsesTheLocaleDecimalSeparator(workspace):
  assert "P < 0.0001" in workspace.buildReport("L10N-1", locale="en-US")
  for locale in ("es", "fr"):
    report = workspace.buildReport("L10N-1", locale=locale)
    assert "P < 0,0001" in report, f"{locale} did not localize the threshold decimal"
    assert "0.0001" not in report, f"{locale} left a dot-decimal threshold in place"


def testOrdinaryAndThresholdProbabilitiesShareOneDecimalPolicy(workspace):
  given = re.findall(r"\(P = 0\.(\d{4})\)", workspace.buildReport("L10N-1", locale="en-US"))
  assert given
  for locale, separator in (("en-US", "."), ("es", ","), ("fr", ",")):
    report = workspace.buildReport("L10N-1", locale=locale)
    assert all(f"P = 0{separator}{digits}" in report for digits in given)
    assert f"P < 0{separator}0001" in report


def testAnovaColumnCarriesNoRedundantEqualsSign(workspace):
  report = workspace.buildReport("L10N-1", locale="en-US")
  anovaRows = [
    line for line in report.splitlines()
    if line.startswith("| Treatment |") and len(line.strip("| ").split(" | ")) == 6
  ]
  assert len(anovaRows) == 1
  assert anovaRows[0].endswith("| < 0.0001 |")
  assert "= " not in anovaRows[0]


def testEveryLocaleCoversTheFullKeySet():
  sourceKeys = loadCatalog(sourceLocale).keys
  assert sourceKeys
  for locale in availableLocales():
    missing = sourceKeys - loadCatalog(locale).keys
    extra = loadCatalog(locale).keys - sourceKeys
    assert missing == set(), f"{locale} is missing {sorted(missing)}"
    assert extra == set(), f"{locale} defines unknown keys {sorted(extra)}"


def testEveryRecordedCategoryAndApplicationFactHasAName():
  named = {
    "report.treatments.role.": {role.value for role in TreatmentRole},
    "report.treatments.kind.": {kind.value for kind in ProductKind},
    "report.treatments.rate.": {basis.value for basis in RateBasis},
    "report.applications.soilMoisture.": {moisture.value for moisture in SoilMoisture},
    "report.applications.row.": set(Application.model_fields) - {"applicationCode", "actualDoses"},
    "report.targets.kind.": {kind.value for kind in TargetKind},
    "report.site.setting.": {setting.value for setting in Setting},
  }
  keys = loadCatalog(sourceLocale).keys
  for prefix, values in named.items():
    assert {key[len(prefix):] for key in keys if key.startswith(prefix)} == values, prefix


def testPlaceholdersMatchAcrossLocales():
  source = loadCatalog(sourceLocale)
  for locale in availableLocales():
    catalog = loadCatalog(locale)
    for key in source.keys:
      assert placeholdersIn(catalog.text(key)) == placeholdersIn(source.text(key)), (
        f"{locale}:{key} placeholders differ from {sourceLocale}"
      )


def testUnknownLocaleFailsLoud():
  with pytest.raises(MessageError):
    translatorFor("xx-XX")


def testMissingKeyFailsLoud():
  with pytest.raises(MessageError):
    translatorFor(sourceLocale).text("report.does.not.exist")


def testMissingPlaceholderFailsLoud():
  with pytest.raises(MessageError):
    translatorFor(sourceLocale).text("report.heading.trialReport")


def testUnusedPlaceholderFailsLoud():
  with pytest.raises(MessageError):
    translatorFor(sourceLocale).text("report.field.crop", title="unexpected")


def testUnknownFormattingLocaleFailsLoud():
  with pytest.raises(FormattingError):
    formatNumber(1.0, "xx-XX", decimals=2)


def testSourceLocaleIsAuthoritative():
  assert translatorFor(sourceLocale).isAuthoritative is True


def testMachineDraftLocaleIsNotAuthoritative():
  catalog = Catalog("xx", {
    "a": ("Reviewed", MessageStatus.humanApproved),
    "b": ("Unreviewed", MessageStatus.machineDraft),
  })
  assert catalog.isAuthoritative is False
  assert catalog.statusSummary()[MessageStatus.machineDraft] == 1


_reviewedLocales = {"en-US", "en-GB"}
_draftLocales = {"es", "fr", "ar"}


def testReviewedLocalesAreAuthoritative():
  for locale in sorted(_reviewedLocales):
    assert loadCatalog(locale).isAuthoritative is True, f"{locale} carries unreviewed drafts"


def testDraftLocalesAreMarkedAsDrafts():
  for locale in sorted(_draftLocales):
    catalog = loadCatalog(locale)
    assert catalog.isAuthoritative is False, f"{locale} claims to be reviewed"
    summary = catalog.statusSummary()
    assert summary[MessageStatus.machineDraft] == len(catalog.keys), (
      f"{locale} has strings not marked machineDraft"
    )
  assert set(availableLocales()) == _reviewedLocales | _draftLocales


def testBritishLocaleUsesBritishSpelling(workspace):
  american = workspace.buildReport("L10N-1", locale="en-US")
  british = workspace.buildReport("L10N-1", locale="en-GB")
  assert "Randomization seed" in american
  assert "Randomisation seed" in british
  assert american != british


# What ICU 78.3 (CLDR 48, in Node 24's Intl) makes of the same values, but that Node writes a plain space before AM and PM.
@pytest.mark.parametrize("locale, negative, large, small, day, morning, evening, precise, moment", [
  ("en-US", "-1,234.50", "12,345", "1,234", "6/1/2025", "8:05\u202fAM", "8:30\u202fPM", "8:30:07\u202fPM", "6/1/2025, 8:30\u202fPM"),
  ("en-GB", "-1,234.50", "12,345", "1,234", "01/06/2025", "08:05", "20:30", "20:30:07", "01/06/2025, 20:30"),
  ("es", "-1234,50", "12.345", "1234", "1/6/2025", "8:05", "20:30", "20:30:07", "1/6/2025, 20:30"),
  ("fr", "-1\u202f234,50", "12\u202f345", "1\u202f234", "01/06/2025", "08:05", "20:30", "20:30:07", "01/06/2025 20:30"),
  ("ar", "\u200e-1,234.50", "12,345", "1,234", "1\u200f/6\u200f/2025", "8:05 \u0635", "8:30 \u0645", "8:30:07 \u0645", "1\u200f/6\u200f/2025\u060c 8:30 \u0645"),
])
def testNumbersAndMomentsAreWrittenAsUnicodesOwnLibraryWritesThem(locale, negative, large, small, day, morning, evening, precise, moment):
  assert (formatNumber(-1234.5, locale, 2, useGrouping=True), formatInteger(12345, locale, True), formatInteger(1234, locale, True)) == (negative, large, small)
  assert (formatDate(date(2025, 6, 1), locale), formatTime(time(8, 5), locale), formatTime(time(20, 30), locale), formatTime(time(20, 30, 7), locale)) == (day, morning, evening, precise)
  assert formatMoment(datetime(2025, 6, 1, 20, 30), locale) == moment


def testNoonAndMidnightAreTwelve():
  assert [formatTime(time(hour), "en-US") for hour in (0, 12, 13)] == ["12:00\u202fAM", "12:00\u202fPM", "1:00\u202fPM"]


def testEveryLocaleWithACatalogHasItsFormats():
  assert all(formatInteger(1, locale) == "1" for locale in availableLocales())


def testFrenchPunctuationIsSpacedAsFrenchHasIt():
  wrong = {}
  for key, message in json.loads((_localeDirectory / "fr.json").read_text(encoding="utf-8"))["messages"].items():
    if re.search(r"[^\u202f][;!?](?=[\s*)]|$)|[^\u00a0\s:]:(?=[\s*]|$)| :|«[^\u00a0]|[^\u00a0]»|[^\W\d_]'[^\W\d_]", message["text"]):
      wrong[key] = message["text"]
  assert wrong == {}


def testReportContainsNoUntranslatedSourceLeak(workspace):
  british = workspace.buildReport("L10N-1", locale="en-GB")
  assert "Randomization" not in british


def testDiagnosticsCarryKeysNotSentences(workspace):
  assumptions = workspace.assessAssumptions("L10N-1", "YIELD")
  for outcome in (assumptions.equalVariance, assumptions.nonAdditivity, assumptions.normality):
    assert outcome.nameKey.startswith("diagnostic.")
    key = outcome.readingKey if outcome.computed else outcome.notComputedKey
    assert key is not None and key.startswith("diagnostic.")
    assert " " not in outcome.nameKey and " " not in key


def testMeanSeparationCarriesAKeyNotAMethodName(workspace):
  for meanComparison, expected in ((MeanComparison.protectedLSD, "report.method.fisherProtectedLSD"),
                                   (MeanComparison.lsd, "report.method.fisherLSD"),
                                   (MeanComparison.tukeyHSD, "report.method.tukeyHSD")):
    workspace.setSetting("trial:L10N-1", "analysis.meanComparison", meanComparison.value)
    separation = workspace.separateMeans("L10N-1", "YIELD")
    assert separation.methodKey == expected
    assert " " not in separation.methodKey


def testMethodNameIsLocalizedInEveryLocale(workspace):
  for locale in availableLocales():
    report = workspace.buildReport("L10N-1", locale=locale)
    rendered = loadCatalog(locale).text("report.method.fisherProtectedLSD")
    assert rendered in report, f"{locale} did not render its own method name"
  english = loadCatalog("en-US").text("report.method.fisherProtectedLSD")
  for locale in ("es", "fr", "ar"):
    assert english not in workspace.buildReport("L10N-1", locale=locale), (
      f"{locale} report carried the English method name")


def testEveryDiagnosticKeyResolvesInEveryLocale(workspace):
  assumptions = workspace.assessAssumptions("L10N-1", "YIELD")
  keys = []
  for outcome in (assumptions.equalVariance, assumptions.nonAdditivity, assumptions.normality):
    keys.append(outcome.nameKey)
    keys.append(outcome.readingKey if outcome.computed else outcome.notComputedKey)
  for locale in availableLocales():
    catalog = loadCatalog(locale)
    for key in keys:
      assert key in catalog.keys, f"{locale} is missing {key}"


def testDiagnosticTextFollowsTheLocale(workspace, tmp_path, monkeypatch):
  import json
  import shutil

  from openfurrow.i18n import catalog

  catalogCopy = tmp_path / "locales"
  shutil.copytree(catalog._localeDirectory, catalogCopy)
  source = json.loads((catalogCopy / f"{sourceLocale}.json").read_text(encoding="utf-8"))
  source["locale"] = "fr"
  for entry in source["messages"].values():
    entry["status"] = "humanApproved"
  source["messages"]["diagnostic.notComputed.equalResiduals"]["text"] = "VERDICT-IN-LOCALE"
  (catalogCopy / "fr.json").write_text(json.dumps(source, indent=2, ensure_ascii=False), encoding="utf-8")
  monkeypatch.setattr(catalog, "_localeDirectory", catalogCopy)

  before = workspace.contentHashFor("L10N-1")
  localized = workspace.buildReport("L10N-1", locale="fr")
  assert "VERDICT-IN-LOCALE" in localized
  assert "do not differ in size" in workspace.buildReport("L10N-1", locale="en-US")
  assert workspace.contentHashFor("L10N-1") == before


def testReportCarriesDraftNoticeInDraftLocale(workspace):
  before = workspace.contentHashFor("L10N-1")
  spanish = workspace.buildReport("L10N-1", locale="es")
  english = workspace.buildReport("L10N-1", locale="en-US")
  assert "Traducción preliminar" in spanish
  assert "Draft translation" not in english
  assert workspace.contentHashFor("L10N-1") == before


def testDraftReportIsFullyLocalized(workspace):
  spanish = workspace.buildReport("L10N-1", locale="es")
  for english in ("Randomization seed", "Analysis of variance", "Grand mean",
                  "No evidence", "Coefficient of variation"):
    assert english not in spanish, f"English '{english}' leaked into the es report"
  assert "Análisis de varianza" in spanish
  assert "Semilla de aleatorización" in spanish
