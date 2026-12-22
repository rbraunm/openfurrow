# SPDX-License-Identifier: Apache-2.0
"""How pages reach a browser: compressed, with files it may keep, in the language someone chose."""

import gzip
import re

import pytest

from openfurrow.identity import Actor
from openfurrow.service import createApp
from openfurrow.workspace import Workspace

compressed = {"Accept-Encoding": "gzip"}


@pytest.fixture
def client(newStore):
  path = newStore("delivery")
  Workspace.create(path, Actor.operator("test")).close()
  return createApp(path).test_client()


def testTextIsCompressedForABrowserThatTakesIt(client):
  plain, packed = client.get("/"), client.get("/", headers=compressed)
  assert plain.headers.get("Content-Encoding") is None and packed.headers["Content-Encoding"] == "gzip"
  assert gzip.decompress(packed.get_data()) == plain.get_data() and plain.vary.to_header() == packed.vary.to_header() == "Accept-Encoding"
  assert int(packed.headers["Content-Length"]) == len(packed.get_data()) < len(plain.get_data()) / 2
  assert client.get("/health", headers=compressed).headers.get("Content-Encoding") is None


def testAFileKeepsItsAddressAsLongAsItsContentAndIsKeptByTheBrowser(client):
  addresses = re.findall(r'(?:src|href)="(/static/[^"]+)"', client.get("/").get_data(as_text=True))
  assert [address.split("?")[0] for address in addresses] == ["/static/page.js", "/static/openfurrow.css", "/static/icon.svg", "/static/icon180.png"]
  for address in addresses:
    assert client.get(address).headers["Cache-Control"] == "public, max-age=31536000, immutable"
    bare = client.get(address.split("?")[0], headers=compressed)
    assert bare.headers["Cache-Control"] == "no-cache"
    assert client.get(address.split("?")[0], headers=compressed | {"If-None-Match": bare.headers["ETag"]}).status_code == 304


def testALanguageChosenOnceHoldsAndTheBrowsersComesBeforeEnglish(client):
  def language(address="/", **headers):
    return re.search(r'<html lang="([^"]+)"', client.get(address, headers=headers).get_data(as_text=True)).group(1)
  spanish = {"Accept-Language": "es-MX,es;q=0.9,en;q=0.5"}
  assert language() == "en-US" and language(**{"Accept-Language": "de"}) == "en-US"
  assert language(**spanish) == "es" and language("/?locale=en-US", **spanish) == "en-US" and language(**spanish) == "en-US"
  assert language("/?locale=fr") == "fr" and language("/places") == "fr"


def testAPhoneMayPutAPageOnItsHomeScreen(client):
  told = client.get("/manifest.webmanifest?page=/trials/A/collect&title=A").get_json(force=True)
  assert (told["name"], told["start_url"]) == ("A - OpenFurrow", "/trials/A/collect")
  assert [client.get(icon["src"]).mimetype for icon in told["icons"]] == ["image/png", "image/png"]
  assert {client.get(f"/manifest.webmanifest?page={page}").get_json(force=True)["start_url"] for page in ("//elsewhere.example", "https://elsewhere.example", "")} == {"/"}
