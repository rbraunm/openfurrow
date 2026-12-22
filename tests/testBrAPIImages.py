# SPDX-License-Identifier: Apache-2.0
"""Pictures over BrAPI 2.1: announced, sent, changed and fetched, and kept as attachments of their plots."""

import base64

import pytest

from analysisDocuments import codes, documentOf
from openfurrow.identity import Actor
from openfurrow.service import createApp
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy

picture = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
jpeg = b"\xff\xd8\xff" + bytes(200)


@pytest.fixture
def served(newStore):
  location = newStore("brapiImages")
  workspace = Workspace.create(location, Actor.operator("t"))
  code = workspace.addDocument(documentOf({"designType": "rcbd", "replications": 2}, treatments=codes), standardStudy(workspace))
  yield workspace, createApp(location).test_client(), code
  workspace.close()


def announced(client, unit, **more):
  answer = client.post("/brapi/v2/images", json=[{"observationUnitDbId": unit, "imageFileName": "plot.jpg", "description": "Lodging after the storm"} | more])
  assert answer.status_code == 200
  return answer.get_json()["result"]["data"][0]


def unitsOf(client):
  return [one["observationUnitDbId"] for one in client.get("/brapi/v2/observationunits").get_json()["result"]["data"]]


def testAPictureIsAnnouncedSentAndFetched(served):
  workspace, client, code = served
  unit = unitsOf(client)[0]
  record = announced(client, unit, imageTimeStamp="2026-05-04T09:00:00Z")
  assert (record["imageDbId"], record["observationUnitDbId"], record["studyDbId"]) == (f"{code}.image.1", unit, code)
  assert record["description"] == "Lodging after the storm" and "imageURL" not in record and record["additionalInfo"]["plotNumber"] == "101"
  sent = client.put(f"/brapi/v2/images/{record['imageDbId']}/imagecontent", data=picture, content_type="image/png")
  assert sent.status_code == 200
  held = sent.get_json()["result"]
  assert (held["mimeType"], held["imageFileSize"]) == ("image/png", len(picture))
  assert held["imageURL"].endswith(f"/brapi/v2/images/{record['imageDbId']}/imagecontent")
  fetched = client.get(f"/brapi/v2/images/{record['imageDbId']}/imagecontent")
  assert fetched.data == picture and fetched.mimetype == "image/png" and fetched.headers["X-Content-Type-Options"] == "nosniff"
  [attachment] = workspace.attachments(code)
  assert (attachment.plotNumber, attachment.fileName, attachment.caption, attachment.sizeBytes) == (101, "plot.jpg", "Lodging after the storm", len(picture))
  assert workspace.attachment(code, attachment.attachmentID)[1] == picture


def testWhatAClientSaysAfterwardsIsKept(served):
  workspace, client, code = served
  record = announced(client, unitsOf(client)[1])
  client.put(f"/brapi/v2/images/{record['imageDbId']}/imagecontent", data=jpeg, content_type="image/jpeg")
  changed = client.put(f"/brapi/v2/images/{record['imageDbId']}", json={"description": "Lodging, rated again", "observationDbIds": [f"{code}.102~YIELD"]})
  assert changed.status_code == 200 and changed.get_json()["result"]["description"] == "Lodging, rated again"
  assert client.get(f"/brapi/v2/images?observationDbId={code}.102~YIELD").get_json()["metadata"]["pagination"]["totalCount"] == 1
  assert workspace.attachments(code)[0].caption == "Lodging after the storm", "the attachment keeps what it was given"


def testTheyAreFoundByWhatTheyBelongTo(served):
  _, client, code = served
  units = unitsOf(client)
  for unit in units[:2]:
    announced(client, unit)
  told = client.get("/brapi/v2/images").get_json()
  assert told["metadata"]["pagination"]["totalCount"] == 2 and [one["observationUnitDbId"] for one in told["result"]["data"]] == units[:2]
  assert client.get(f"/brapi/v2/images?observationUnitDbId={units[0]}").get_json()["metadata"]["pagination"]["totalCount"] == 1
  assert client.get(f"/brapi/v2/images?studyDbId={code}").get_json()["metadata"]["pagination"]["totalCount"] == 2
  assert client.get("/brapi/v2/images?studyDbId=NOPE").get_json()["metadata"]["pagination"]["totalCount"] == 0
  warned = client.get("/brapi/v2/images?imageLocation=here").get_json()
  assert warned["metadata"]["pagination"]["totalCount"] == 0 and "imageLocation" in warned["metadata"]["status"][0]["message"]
  assert client.get("/brapi/v2/images?nonsense=1").status_code == 400


def testWhatIsNoPictureOrNoPlotIsRefused(served):
  workspace, client, code = served
  unit = unitsOf(client)[0]
  assert client.post("/brapi/v2/images", json=[{"imageFileName": "plot.jpg"}]).status_code == 400
  assert client.post("/brapi/v2/images", json=[{"observationUnitDbId": f"{code}.9999"}]).status_code == 400
  assert client.post("/brapi/v2/images", json={}).status_code == 400 and client.post("/brapi/v2/images", json=[]).status_code == 400
  record = announced(client, unit)
  refused = client.put(f"/brapi/v2/images/{record['imageDbId']}/imagecontent", data=b"not a picture at all", content_type="image/png")
  assert refused.status_code == 400 and "no picture" in refused.text
  assert client.get(f"/brapi/v2/images/{record['imageDbId']}/imagecontent").status_code == 404, "nothing to fetch before the bytes come"
  client.put(f"/brapi/v2/images/{record['imageDbId']}/imagecontent", data=picture, content_type="image/png")
  again = client.put(f"/brapi/v2/images/{record['imageDbId']}/imagecontent", data=picture, content_type="image/png")
  assert again.status_code == 400 and "sent once" in again.text
  assert client.put(f"/brapi/v2/images/{record['imageDbId']}/imagecontent", data=b"").status_code == 400
  assert len(workspace.attachments(code)) == 1


@pytest.mark.parametrize("dbID", ["nonsense", "KIT-1.image.0", "KIT-1.image.9", "KIT-1.101", "KIT-1.image.1.2"])
def testAnIdentifierThatNamesNoPictureIsNotFound(served, dbID):
  _, client, _ = served
  assert client.get(f"/brapi/v2/images/{dbID}").status_code == 404
  assert client.put(f"/brapi/v2/images/{dbID}", json={"description": "x"}).status_code == 404


def testTheServerSaysItTakesThem(served):
  _, client, _ = served
  calls = {one["service"]: one["methods"] for one in client.get("/brapi/v2/serverinfo").get_json()["result"]["calls"]}
  assert calls["images"] == ["GET", "POST"] and calls["images/{imageDbId}"] == ["GET", "PUT"] and calls["images/{imageDbId}/imagecontent"] == ["GET", "PUT"]


def testThePageOfTheTrialShowsThePictureThatCameOverBrAPI(served):
  workspace, client, code = served
  record = announced(client, unitsOf(client)[0])
  client.put(f"/brapi/v2/images/{record['imageDbId']}/imagecontent", data=picture, content_type="image/png")
  page = client.get(f"/trials/{code}/attachments").text
  assert "Lodging after the storm" in page and "plot.jpg" in page
  assert [one.action for one in workspace.auditEvents(scope=f"trial:{code}") if one.action.startswith("brapi.image")] == ["brapi.image.announce"]
