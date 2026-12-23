# SPDX-License-Identifier: Apache-2.0
"""What the phone page is given and what becomes of what it sends; the labels and their codes."""

import hashlib
import html
import io
import json
import re

import pytest

from analysisDocuments import codes, documentOf
from openfurrow.design.walking import walkingOrder
from openfurrow.identity import Actor, RoleAssignment
from openfurrow.reports.qrCode import qrMatrix, qrSVG
from openfurrow.schema import Observation, TrialLayout
from openfurrow.service import createApp
from openfurrow.service.collectPages import dueNow
from openfurrow.workspace import StoreError, Workspace
from storeHelpers import standardStudy

ratings = [{"ratingCode": "SEV", "name": "Severity", "partRated": "flag leaf", "method": "By eye", "dataType": "numeric", "unit": "%", "minValue": 0, "maxValue": 100},
           {"ratingCode": "VIG", "name": "Vigour", "dataType": "ordinal", "allowedValues": ["poor", "good"]}]
assessments = [{"assessmentCode": "SEV", "ratingCode": "SEV"}, {"assessmentCode": "VIG", "ratingCode": "VIG"},
               {"assessmentCode": "SEV3", "ratingCode": "SEV", "subsamples": {"count": 3, "rule": "mean"}}]


@pytest.fixture
def location(newStore):
  path = newStore("field")
  workspace = Workspace.create(path, Actor.operator("test"))
  document = documentOf({"designType": "rcbd", "replications": 2, "fieldMap": {"plotsAcross": 4}}, treatments=codes, without=range(99), ratings=ratings,
                        assessments=assessments)
  workspace.addDocument(document, standardStudy(workspace))
  workspace.close()
  return path


@pytest.fixture
def client(location):
  return createApp(location).test_client()


def send(client, *values, assessment="SEV", status=200):
  answer = client.post("/trials/KIT-1/collect/values", data=json.dumps({"values": [{"opened": None, "assessment": assessment} | value for value in values]}))
  assert answer.status_code == status, answer.get_data(as_text=True)
  return answer.get_json()["results"] if status == 200 else answer.get_json()


def testEachValueIsRecordedOnItsOwnWithWhoAndWhen(client, location):
  results = send(client, {"plot": 101, "value": 12.5, "observedAt": "2026-06-01T09:30:00Z", "observedBy": "Ana"}, {"plot": 102, "value": 150},
                 {"plot": 103, "value": 150, "confirmed": True}, {"plot": 999, "value": 3}, {"plot": 104, "value": "high"})
  assert [one["status"] for one in results] == ["saved", "refused", "saved", "refused", "refused"]
  assert "outside the rating's limits" in results[1]["message"] and "[999]" in results[3]["message"]
  workspace = Workspace.open(location)
  assert {one.plotNumber: (one.value, one.outOfRangeConfirmed) for one in workspace.loadObservations("KIT-1")} == {101: (12.5, False), 103: (150.0, True)}
  first = workspace.valueHistory("KIT-1", "SEV", 101)[0]
  assert (first.observedAt, first.observedBy, first.surface) == ("2026-06-01T09:30:00+00:00", "Ana", "web")
  workspace.close()


def testSendingAgainChangesNothingAndAnotherPersonsValueIsNotWrittenOver(client, location):
  one = {"plot": 101, "value": 12}
  assert send(client, one) == [{"status": "saved"}] and send(client, one) == [{"status": "saved"}]
  workspace = Workspace.open(location, Actor.operator("test"))
  assert len(workspace.valueHistory("KIT-1", "SEV", 101)) == 1
  [refused] = send(client, {"plot": 101, "value": 20})
  assert (refused["status"], refused["stored"], refused["who"]) == ("conflict", 12.0, "Someone else")
  assert send(client, {"plot": 101, "value": 20, "opened": 12}) == [{"status": "saved"}]
  workspace.setSetting("trial:KIT-1", "editing.changeReason", "required")
  assert send(client, {"plot": 101, "value": 21, "opened": 20})[0]["status"] == "reason"
  assert send(client, {"plot": 101, "value": 21, "opened": 20, "reason": "Misread"}) == [{"status": "saved"}]
  workspace.closeTrial("KIT-1", workspace._clock().date())
  [locked] = send(client, {"plot": 102, "value": 5})
  assert locked["status"] == "refused" and "closed" in locked["message"]
  workspace.close()


def testThePageCarriesTheTrialAlong(client):
  send(client, {"plot": 101, "subsample": 2, "value": 7}, {"plot": 101, "assessment": "VIG", "value": "good"}, assessment="SEV3")
  told = client.get("/trials/KIT-1/collect/data?assessment=SEV3&assessment=VIG&assessment=SEV3").get_json()
  assert told["assessments"] == [
    {"code": "SEV3", "name": "Severity", "unit": "%", "allowedValues": None, "minimum": 0.0, "maximum": 100.0, "limits": "0 to 100", "how": "flag leaf. By eye", "scores": None, "subsamples": 3, "day": False, "counted": False, "written": False},
    {"code": "VIG", "name": "Vigour", "unit": None, "allowedValues": ["poor", "good"], "minimum": None, "maximum": None, "limits": "", "how": "", "scores": None, "subsamples": None, "day": False, "counted": False, "written": False}]
  assert [plot["plot"] for plot in told["plots"]] == [101, 102, 103, 104, 201, 202, 203, 204]
  assert told["plots"][0]["values"] == [None, 7.0, None, "good"] and told["plots"][0]["treatment"] in ("UTC", "a-1", "a_1", 'B"2')
  assert told["facts"] == ["block", "place", "position", "treatment", "treatmentName"]
  assert told["treatments"]["a-1"] == {"name": "Treatment a-1", "levels": {}}
  blind = client.get("/trials/KIT-1/collect/data?assessment=VIG&blind=yes").get_json()
  assert {plot["treatment"] for plot in blind["plots"]} == {None}
  assert blind["treatments"] == {} and "treatment" not in blind["facts"]
  page = html.unescape(client.get("/trials/KIT-1/collect?assessment=SEV&plot=103").get_data(as_text=True))
  assert json.loads(re.search(r'data-words="(.*?)" data-data', page).group(1))["progress"] == "{done} of {all} plots"
  assert 'data-page="/trials/KIT-1/collect?assessment=SEV"' in page
  assert client.get("/trials/KIT-1/collect?assessment=NOPE").status_code == 404
  for locale in ("en-GB", "es", "fr", "ar"):
    assert client.get(f"/trials/KIT-1/collect?locale={locale}").status_code == 200 and client.get(f"/trials/KIT-1/labels?locale={locale}").status_code == 200


def testWithoutAChoiceThePageRatesWhatIsDueTogether():
  def due(*timings, rated=()):
    document = documentOf({"designType": "rcbd", "replications": 2}, treatments=codes, without=range(99), ratings=ratings,
                          assessments=[{"assessmentCode": code, "ratingCode": "SEV", "timing": timing} for code, timing in zip("ABCD", timings)])
    layout = TrialLayout.forPackage(document.package, document.layout, [])
    held = [Observation(plotNumber=plot.plotNumber, assessmentCode=code, value=1.0) for code in rated for plot in layout.plots]
    return dueNow(document.package, layout, held), dueNow(document.package, layout, held[:-1])
  assert due("7 days", "7 days", "14 days", "14 days", rated="AB") == (["C", "D"], ["A", "B"])
  assert due("7 days", "7 days", "14 days", "14 days", rated="ABCD")[0] == ["C", "D"]
  assert due(None, None, rated="A")[0] == ["B"]


def testTheWalkGoesUpOneRowAndDownTheNextOrByNumber():
  def order(**design):
    layout = documentOf({"designType": "rcbd", "replications": 2} | design, treatments=codes).layout
    package = documentOf({"designType": "rcbd", "replications": 2} | design, treatments=codes).package
    return [(plot["row"], plot["column"], plot["plot"]) for plot in walkingOrder(TrialLayout.forPackage(package, layout, []))]
  assert order(fieldMap={"plotsAcross": 2, "walking": "straight"})[:4] == [(1, 1, 101), (1, 2, 102), (2, 2, 104), (2, 1, 103)]
  assert [plot for _, _, plot in order()] == [101, 102, 103, 104, 201, 202, 203, 204]


def testTheWorkerMayServeTheWholeSiteAndOnlyKeepsTheCollectionPages(client):
  worker = client.get("/collectWorker.js")
  assert worker.mimetype == "text/javascript" and worker.headers["Cache-Control"] == "no-cache"
  kept = re.search(r"/(\^\\/trials.*?\$)/\.test", worker.get_data(as_text=True)).group(1).replace("\\/", "/")
  assert [bool(re.match(kept, path)) for path in ("/trials/A/collect", "/trials/A/collect/data", "/trials/A", "/trials/A/report", "/account")] == [
    True, False, False, False, False]


def testAPhotographOfAPlotIsKeptWithTheTrial(client):
  sent = client.post("/trials/KIT-1/collect/photo?plot=101&name=leaf.jpg&takenOn=2026-06-01", data=b"\xff\xd8\xff leaf")
  assert sent.status_code == 201
  [kept] = client.get("/api/v1/trials/KIT-1/attachments").get_json()
  assert (kept["plotNumber"], kept["fileName"], kept["takenOn"], kept["mediaType"]) == (101, "leaf.jpg", "2026-06-01", "image/jpeg")


def testANoteAboutAPlotIsKeptWithTheTrial(client, location):
  page = client.get("/trials/KIT-1/collect").get_data(as_text=True)
  assert "Something is wrong with this plot" in page and 'data-part="noteText"' in page
  said = {"plot": 101, "assessment": "SEV", "text": "Flooded; the water stood over half the plot",
          "writtenOn": "2026-06-01", "writtenBy": "Ana"}
  kept = client.post("/trials/KIT-1/collect/note", data=json.dumps(said))
  assert kept.status_code == 201 and kept.get_json() == {"note": 1}
  again = client.post("/trials/KIT-1/collect/note", data=json.dumps(said | {"text": "Still under water", "assessment": None}))
  assert again.get_json() == {"note": 2}
  workspace = Workspace.open(location)
  notes = workspace.plotNotes("KIT-1")
  assert [(one.number, one.plotNumber, one.assessmentCode, one.text) for one in notes] == [
    (1, 101, "SEV", said["text"]), (2, 101, None, "Still under water")]
  assert [one.writtenBy for one in notes] == ["Ana", "Ana"] and str(notes[0].writtenOn) == "2026-06-01"
  workspace.close()


def testANoteThatNamesNoPlotOfTheTrialOrNoWordsIsRefused(client):
  said = {"plot": 101, "text": "Flooded", "writtenOn": "2026-06-01", "writtenBy": "Ana"}
  for broken, says in ((said | {"plot": 999}, "which this trial does not have"), (said | {"text": " "}, "at least 1 character"),
                       (said | {"writtenBy": ""}, "at least 1 character"), (said | {"writtenOn": "the ninth"}, "date")):
    answer = client.post("/trials/KIT-1/collect/note", data=json.dumps(broken))
    assert answer.status_code == 400, broken
    assert says in answer.get_json()["error"], (broken, answer.get_json())


def testOnlyWhoMayEnterValuesWritesANote(location):
  workspace = Workspace.open(location, Actor.operator("test"))
  workspace.createAccount("vic", "Vic", None, "a long enough password")
  workspace.assignRole(RoleAssignment(roleCode="viewer", scope="trial:KIT-1", userName="vic"))
  workspace.createAccount("ada", "Ada", None, "a long enough password")
  workspace.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="ada"))
  workspace.setSetting("server", "identity.signInMode", "accounts")
  workspace.close()
  client = createApp(location).test_client()
  client.post("/signin", data={"userName": "vic", "password": "a long enough password"}, headers={"Origin": "http://localhost"})
  said = {"plot": 101, "text": "Flooded", "writtenOn": "2026-06-01", "writtenBy": "Vic"}
  assert client.post("/trials/KIT-1/collect/note", data=json.dumps(said)).status_code == 403


def testOnlyWhoMayEnterValuesOpensIt(location):
  workspace = Workspace.open(location, Actor.operator("test"))
  for userName, role in (("vic", "viewer"), ("cal", "dataCollector")):
    workspace.createAccount(userName, userName.title(), None, "a long enough password")
    workspace.assignRole(RoleAssignment(roleCode=role, scope="trial:KIT-1", userName=userName))
  workspace.createAccount("ada", "Ada", None, "a long enough password")
  workspace.assignRole(RoleAssignment(roleCode="administrator", scope="server", userName="ada"))
  workspace.setSetting("server", "identity.signInMode", "accounts")
  answers = {}
  for userName in ("vic", "cal"):
    client = createApp(location).test_client()
    client.post("/signin", data={"userName": userName, "password": "a long enough password"}, headers={"Origin": "http://localhost"})
    answers[userName] = (client.get("/trials/KIT-1/collect").status_code, client.get("/trials/KIT-1/collect/data").status_code)
  assert answers == {"vic": (403, 403), "cal": (200, 200)}
  assert 'value="Cal"' in client.get("/trials/KIT-1/collect").get_data(as_text=True)
  workspace.close()


# The digests are of the codes python-qrcode 8 draws for the same texts, bytes at level M.
@pytest.mark.parametrize("text, size, digest", [
  ("A", 21, "bc9009ae87ca68f1d256b69eb26362086d73d9f0b95f1e9f3dccae752626c3b6"),
  ("https://trials.example.edu/trials/ESV-2025-01/collect?plot=101", 33, "7aade93cc4cdb956bee1b42dc09ebf9e58e89f4c43f25aa8754994976d695fbb"),
  ("parcela ñ 42", 21, "eb3b8f737fdd3cc9dffecc61e93fca9a0bc540d398bd4cd125e24308d147c4da"),
  ("x" * 106, 41, "536f804ac066bd508901c3133f627c8fe275f79e23bcdf61ae9e1f3fa94dfb8c"),
  ("y" * 107, 45, "daba2141536c0813eedf94db35957566bf44b187f7894b4057d1c91bd9c229cd"),
  ("z" * 213, 57, "f6862dc828d614e511c1aea5f5a112d3daed5599ae635fd3e675eb5a0f04fc3a"),
])
def testACodeIsTheOneTheStandardMakes(text, size, digest):
  matrix = qrMatrix(text)
  assert len(matrix) == size
  assert hashlib.sha256("\n".join("".join("1" if dark else "0" for dark in row) for row in matrix).encode()).hexdigest() == digest


def testATextTooLongForALabelIsRefused():
  with pytest.raises(ValueError, match="214 bytes are more than a label's code holds"):
    qrMatrix("x" * 214)


def testEachLabelLeadsToItsPlot(client):
  page = client.get("/trials/KIT-1/labels").get_data(as_text=True)
  assert qrSVG("http://localhost/trials/KIT-1/collect?plot=101", "Opens plot 101") in page and page.count('class="qr-code"') == 8
  assert "a phone cannot open these codes" in page and "Treatment UTC" not in page
  assert "Treatment UTC" in client.get("/trials/KIT-1/labels?treatments=shown").get_data(as_text=True)
  second = client.get("/trials/KIT-1/labels?block=2").get_data(as_text=True)
  assert re.findall(r'label-plot code">(\d+)<', second) == ["201", "202", "203", "204"] and "<strong>Block 2</strong>" in second and 'labels?block=all"' in second
  assert client.get("/trials/KIT-1/labels?block=all").get_data(as_text=True).count('class="qr-code"') == 8


def pngOf(red, green, blue):
  """A picture of 8 by 8 pixels of one colour, to stand for a photograph of a score."""
  import struct
  import zlib
  chunk = lambda kind, data: struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
  raw = b"".join(b"\x00" + bytes([red, green, blue]) * 8 for _ in range(8))
  return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 8, 8, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")


def scoredTrial(workspace):
  document = documentOf({"designType": "rcbd", "replications": 3}, treatments=codes, without=range(10 ** 6),
                        ratings=[{"ratingCode": "SEV", "name": "Leaf spotting", "dataType": "numeric", "minValue": 0, "maxValue": 2, "scoreMeanings": ["no spots", "a few spots", "many spots"]}],
                        assessments=[{"assessmentCode": "SEV", "ratingCode": "SEV"}])
  return workspace.addDocument(document, standardStudy(workspace))


def testAPictureOfEachScoreIsHeldUpBesideItsButton(newStore):
  location = newStore("scores")
  workspace = Workspace.create(location, Actor.operator("t"))
  code = scoredTrial(workspace)
  client = createApp(location).test_client()
  held = client.get(f"/trials/{code}/collect/data").get_json()["assessments"][0]["scores"]
  assert [one["picture"] for one in held] == [None, None, None]
  first = workspace.addAttachment(code, "spots.png", pngOf(150, 180, 70), "What one spot looks like", None, None, "SEV", 1)
  assert first.score == 1
  held = client.get(f"/trials/{code}/collect/data").get_json()["assessments"][0]["scores"]
  assert [one["picture"] for one in held] == [None, f"/trials/{code}/attachments/{first.attachmentID}", None]
  assert client.get(held[1]["picture"]).mimetype == "image/png"
  page = client.get(f"/trials/{code}/attachments").text
  assert "What one spot looks like" in page and 'name="score"' in page


def testAPictureOfAScoreNamesAnAssessmentThatIsScored(newStore):
  location = newStore("scoresRefused")
  workspace = Workspace.create(location, Actor.operator("t"))
  code = scoredTrial(workspace)
  with pytest.raises(StoreError, match="has no score 7; its scores are 0, 1, 2"):
    workspace.addAttachment(code, "spots.png", pngOf(1, 2, 3), "", None, None, "SEV", 7)
  with pytest.raises(StoreError, match="names the assessment whose rating is scored"):
    workspace.addAttachment(code, "spots.png", pngOf(1, 2, 3), "", None, None, None, 1)
  client = createApp(location).test_client()
  answer = client.post(f"/trials/{code}/attachments", data={"files": (io.BytesIO(pngOf(1, 2, 3)), "spots.png"), "assessmentCode": "SEV", "score": "9"}, content_type="multipart/form-data")
  assert answer.status_code == 400 and "has no score 9" in answer.text


def testAPlotWithNothingToRecordIsKeptAndCountedAsDone(client, location):
  results = send(client, {"plot": 101, "value": None, "notAvailable": True}, {"plot": 102, "value": 3.5})
  assert [one["status"] for one in results] == ["saved", "saved"]
  workspace = Workspace.open(location)
  held = {one.plotNumber: one for one in workspace.loadObservations("KIT-1") if one.assessmentCode == "SEV"}
  assert (held[101].value, held[101].notAvailable) == (None, True) and (held[102].value, held[102].notAvailable) == (3.5, False)
  data = client.get("/trials/KIT-1/collect/data").get_json()
  plots = {one["plot"]: one for one in data["plots"]}
  assert plots[101]["values"] == [None] and plots[101]["absent"] == [True]
  assert plots[102]["values"] == [3.5] and plots[102]["absent"] == [False]
  assert plots[103]["absent"] == [False] and plots[103]["values"] == [None], "a plot nobody reached is told apart from one with nothing to record"
  [refusal] = send(client, {"plot": 101, "value": 7.0, "notAvailable": True})
  assert refusal["status"] == "refused" and "not both true" in refusal["message"], "a value and the mark are not both given"
  workspace.close()


@pytest.mark.parametrize("locale, said", [
  ("es", "no es un número finito"), ("fr", "n’est pas un nombre fini"),
  ("ar", "ليس عددًا منتهيًا"),
])
def testARefusedValueIsSaidInTheRatersOwnLanguage(client, location, locale, said):
  """A field technician reads the page in their language; the rule that refused their value is in it too."""
  answer = client.post(f"/trials/KIT-1/collect/values?locale={locale}",
                       data=json.dumps({"values": [{"opened": None, "assessment": "SEV", "plot": 101, "value": "a word"}]}))
  [result] = answer.get_json()["results"]
  assert result["status"] == "refused" and said in result["message"]
  assert "is not a finite number" not in result["message"]
  english = client.post("/trials/KIT-1/collect/values?locale=en-US",
                        data=json.dumps({"values": [{"opened": None, "assessment": "SEV", "plot": 102, "value": "a word"}]}))
  assert "'a word' is not a finite number" in english.get_json()["results"][0]["message"]
