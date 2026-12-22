# SPDX-License-Identifier: Apache-2.0
"""Plot signs and the tour list: every plot once, in the order someone walks them, with what is on it."""

import re

import pytest

from openfurrow.identity import Actor
from openfurrow.service import createApp
from openfurrow.workspace import Workspace
from storeHelpers import standardStudy
from testUnits import trialOf


@pytest.fixture
def served(newStore):
  location = newStore("signs")
  workspace = Workspace.create(location, Actor.operator("t"))
  code = workspace.addDocument(trialOf(), standardStudy(workspace))
  yield workspace, createApp(location).test_client(), code
  workspace.close()


def testEveryPlotHasItsSign(served):
  _, client, code = served
  page = client.get(f"/trials/{code}/signs").text
  signs = re.findall(r'<p class="sign-plot code">(\d+)</p>', page)
  assert signs == ["101", "102", "103", "201", "202", "203", "301", "302", "303"] and 'class="signs signs-2"' in page
  assert page.count('<p class="sign-treatment"') == 9 and page.count("Fungicide B, 250 g/ha") == 3
  assert 'class="signs signs-4"' in client.get(f"/trials/{code}/signs?perPage=4").text
  assert 'class="signs signs-2"' in client.get(f"/trials/{code}/signs?perPage=7").text, "a number of signs a page cannot hold falls back to two"


def testTheSignsAndTheListHideTheTreatmentsWhereAsked(served):
  _, client, code = served
  page = client.get(f"/trials/{code}/signs?blind=yes").text
  assert "Fungicide B" not in page and "sign-treatment" not in page and page.count('class="sign-plot code"') == 9
  tour = client.get(f"/trials/{code}/tour?blind=yes").text
  assert "Fungicide B" not in tour and tour.count("not shown") == 9


def testTheTourListWalksThePlotsInOrder(served):
  workspace, client, code = served
  page = client.get(f"/trials/{code}/tour").text
  numbers = re.findall(r'<th scope="row" class="code">(\d+)</th>', page)
  assert numbers == [str(plot.plotNumber) for plot in sorted(workspace.layoutFor(code).plots, key=lambda plot: plot.plotNumber)]
  assert page.count("Fungicide A, 1.5 L/ha") == 3 and "Block 1" in page and f"/trials/{code}/signs" in page


def testTheOtherSystemOfUnitsFollowsTheSetting(served):
  workspace, client, code = served
  assert "20.53 fl oz/ac" not in client.get(f"/trials/{code}/signs").text
  workspace.setSetting("server", "report.otherUnits", True)
  assert client.get(f"/trials/{code}/signs").text.count("1.5 L/ha (20.53 fl oz/ac)") == 3
  assert "1.5 L/ha (20.53 fl oz/ac)" in client.get(f"/trials/{code}/tour").text


def testThePagesAreLinkedAndTranslated(served):
  _, client, code = served
  assert f"/trials/{code}/signs" in client.get(f"/trials/{code}").text
  for locale in ("en-GB", "es", "fr", "ar"):
    for page in ("signs", "tour"):
      text = client.get(f"/trials/{code}/{page}?locale={locale}").text
      assert "web.signs" not in text and "web.tour" not in text and ("dir=\"rtl\"" in text or locale != "ar")
