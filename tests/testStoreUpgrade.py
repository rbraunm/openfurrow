# SPDX-License-Identifier: Apache-2.0
"""A store of an earlier version is brought to this one with nothing lost, and ends as a new store would be."""

import datetime
import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from sqlalchemy import inspect, text

from openfurrow.cli.main import main
from openfurrow.identity import Actor
from openfurrow.store.backup import backupsIn, restoreBackup
from openfurrow.store.database import StoreError, openEngine, storeVersion
from openfurrow.store.upgrade import oldestVersion, steps, upgradeStore, versionOf
from openfurrow.service import createApp
from openfurrow.workspace import Workspace

stores = Path(__file__).parent / "fixtures" / "stores"
# The hash a trial has does not depend on the version it is stored at.
hashesAt24 = {
  "PAGES-1": "b8a1fd24889279e097c737d274a74f8deea7e034082832f480ffbaad8f3f01d3",
  "yatesOats1935": "d34eff883d0bfc7ac3c9fe72c6805a0215866970be654c1a13d5746b0df6f65b",
}


indexesSince24 = ("auditEventByScope",)
addedSince24 = {
  "trial": ("year", "protocolCode", "protocolVersion", "plotsAcross", "walking", "recordMark", "responsibleID", "incompleteBlocks", "rowsInReplicate", "replicatedEntries", "assessmentKnowledge"), "plot": ("fieldRow", "fieldColumn", "incompleteBlock"),
  "checkPlot": ("fieldRow", "fieldColumn"), "soil": ("layers",), "application": ("actualDoses", "instrumentCode", "mix"), "rating": ("scoreMeanings", "termOntology", "termIdentifier", "termLabel", "termRelease"), "observation": ("notAvailable",), "auditEvent": ("address",), "site": ("country",), "assessment": ("calculation", "outOfNumber", "outOfAssessmentCode", "instrumentCode", "analysed"),
}


def structureOf(location):
  engine = openEngine(location)
  try:
    found = inspect(engine)
    return {
      table: {
        "columns": {column["name"]: (str(column["type"]).replace("DOUBLE", "FLOAT"), column["nullable"]) for column in found.get_columns(table)},
        "primaryKey": found.get_pk_constraint(table)["constrained_columns"],
        "foreignKeys": sorted((tuple(key["constrained_columns"]), key["referred_table"], tuple(key["referred_columns"]),
                               str(key["options"].get("ondelete"))) for key in found.get_foreign_keys(table)),
        "indexes": sorted((index["name"], tuple(index["column_names"]), bool(index["unique"])) for index in found.get_indexes(table)),
        "unique": sorted(tuple(constraint["column_names"]) for constraint in found.get_unique_constraints(table)),
      }
      for table in found.get_table_names() if table != "sqlite_sequence"
    }
  finally:
    engine.dispose()


@pytest.fixture
def version24(tmp_path):
  location = str(tmp_path / "old.db")
  with closing(sqlite3.connect(location)) as store:
    store.executescript((stores / "version24.sql").read_text(encoding="utf-8"))
  return location


def testEveryVersionFromTheOldestHasAStepToTheNext():
  assert sorted(steps) == list(range(oldestVersion, storeVersion))


def testAStoreOfVersion24KeepsItsRecordsAndEndsAsANewStoreIs(version24, tmp_path):
  with pytest.raises(StoreError, match=f"holds store version 24, and this build reads version {storeVersion}. Bring it up to date with: "
                                       "openfurrow upgrade <store>"):
    Workspace.open(version24)
  assert upgradeStore(version24) == (24, storeVersion)
  fresh = str(tmp_path / "new.db")
  Workspace.create(fresh).close()
  assert structureOf(version24) == structureOf(fresh)

  store = Workspace.open(version24, Actor.operator("test"))
  assert {code: store.contentHashFor(code) for code, _ in store.listTrials()} == hashesAt24
  held = {code: [(hold.reason, hold.heldByKind) for hold in store.holdsOn(code)] for code in hashesAt24}
  assert sorted(held.values()) == [[], [("Grant audit", "operator")]]
  closed = [store.closedOn(code) for code in hashesAt24]
  assert sorted(closed, key=str) == [datetime.date(2026, 11, 30), None]
  assert [account.userName for account in store.accounts()] == ["ana"]
  assert sum(len(store.deviations(code)) for code in hashesAt24) == 1
  assert store.keepAnalysis("yatesOats1935").contentHash == hashesAt24["yatesOats1935"]
  # A trial stored before the record's mark was kept has none, and its pages must still open.
  assert {store.recordMarkFor(code) for code in hashesAt24} == {""}
  store.close()
  client = createApp(version24).test_client()
  for code in hashesAt24:
    assert client.get(f"/trials/{code}/record/details").status_code == 200, code


def testTheCommandBacksTheStoreUpFirstAndSaysWhenThereIsNothingToDo(version24, tmp_path, capsys):
  assert main(["upgrade", version24]) == 0
  said = capsys.readouterr().out
  assert f"from store version 24 to {storeVersion}" in said
  [backup] = backupsIn(tmp_path / "backups")
  assert backup.path in said
  again = str(tmp_path / "again.db")
  assert restoreBackup(Path(backup.path), again) == 24 and versionOf(again) == 24
  assert main(["upgrade", version24]) == 0
  assert f"is of store version {storeVersion} already" in capsys.readouterr().out
  assert len(backupsIn(tmp_path / "backups")) == 1


@pytest.mark.parametrize("version, refusal", [
  (oldestVersion - 1, "from before the first store that can be upgraded"), (storeVersion + 1, "written by a later OpenFurrow"),
])
def testAStoreOutsideTheRangeIsLeftAsItIs(version24, version, refusal):
  with closing(sqlite3.connect(version24)) as store:
    store.execute("UPDATE storeVersion SET version = ?", (version,))
    store.commit()
  before = structureOf(version24)
  with pytest.raises(StoreError, match=refusal):
    upgradeStore(version24)
  assert versionOf(version24) == version and structureOf(version24) == before


def testAStepThatFailsLeavesTheStoreAsItWas(version24, monkeypatch):
  def fails(connection):
    steps24(connection)
    raise RuntimeError("the disk went away")

  steps24 = steps[24]
  monkeypatch.setitem(steps, 24, fails)
  before = structureOf(version24)
  with pytest.raises(RuntimeError, match="the disk went away"):
    upgradeStore(version24)
  assert versionOf(version24) == 24 and structureOf(version24) == before


def testTheStepsMakeTheSameTablesOnTheEngineTheStoreIsOn(newStore):
  location = newStore("upgraded")
  Workspace.create(location).close()
  wanted = structureOf(location)
  engine = openEngine(location)
  with engine.begin() as connection:
    # In this order: a table goes before the one it points at, which PostgreSQL insists on.
    for table in ("runFile", "auditForward", "contrast", "signOff", "invitationUse", "invitation", "trialHold", "analysisRun", "brapiImage", "attachment", "serviceRecord", "instrument",
                  "archiveRemoval", "archivedTrial", "inspection", "mixAnalysis", "batchMovement", "batch", "protocol", "product", "plotNote", "approval", "deposit", "traitVariable", "submission", "sample", "wordListEntry"):
      connection.execute(text(f'DROP TABLE "{table}"'))
    connection.execute(text(
      'CREATE TABLE "retentionHold" ("trialCode" VARCHAR PRIMARY KEY REFERENCES trial ("trialCode"), "reason" TEXT NOT NULL, '
      '"heldByKind" VARCHAR NOT NULL, "heldByName" VARCHAR, "heldAt" TIMESTAMP NOT NULL)'))
    for index in indexesSince24:
      connection.execute(text(f'DROP INDEX "{index}"'))
    for table, columns in addedSince24.items():
      for column in columns:
        connection.execute(text(f'ALTER TABLE "{table}" DROP COLUMN "{column}"'))
    connection.execute(text('UPDATE "storeVersion" SET version = 24'))
  engine.dispose()
  assert upgradeStore(location) == (24, storeVersion)
  assert structureOf(location) == wanted
