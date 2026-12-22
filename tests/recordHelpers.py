# SPDX-License-Identifier: Apache-2.0
"""What the tests of the record's pages share: a page's form as a browser would send it, and filling it in."""

from html.parser import HTMLParser

from werkzeug.datastructures import MultiDict


class _RecordForm(HTMLParser):
  """The fields of a page's form that posts to a record page."""

  def __init__(self) -> None:
    super().__init__()
    self.fields: list[tuple[str, str]] = []
    self.disabled = 0
    self._inside = False
    self._select: str | None = None
    self._chosen: str | None = None
    self._first: str | None = None
    self._textarea: str | None = None

  def handle_starttag(self, tag, attributes):
    given = dict(attributes)
    if tag == "form":
      self._inside = given.get("method") == "post" and "/record/" in given.get("action", "")
    elif not self._inside:
      return
    elif "disabled" in given:
      self.disabled += 1
    elif tag == "input" and "name" in given:
      if given.get("type") not in ("checkbox", "radio") or "checked" in given:
        self.fields.append((given["name"], given.get("value", "")))
    elif tag == "select":
      self._select, self._chosen, self._first = given["name"], None, None
    elif tag == "option" and self._select is not None:
      if self._first is None:
        self._first = given.get("value", "")
      if "selected" in given:
        self._chosen = given.get("value", "")
    elif tag == "textarea":
      self._textarea = given["name"]
      self.fields.append((self._textarea, ""))

  def handle_endtag(self, tag):
    if tag == "form":
      self._inside = False
    elif tag == "select" and self._select is not None:
      self.fields.append((self._select, self._chosen if self._chosen is not None else self._first or ""))
      self._select = None
    elif tag == "textarea":
      self._textarea = None

  def handle_data(self, data):
    if self._textarea is not None:
      name, held = self.fields[-1]
      self.fields[-1] = (name, held + data)


def recordForm(page: str) -> list[tuple[str, str]]:
  parser = _RecordForm()
  parser.feed(page)
  assert parser.fields, "the page has no record form"
  return parser.fields


def disabledFields(page: str) -> int:
  parser = _RecordForm()
  parser.feed(page)
  return parser.disabled


def filled(fields: list[tuple[str, str]], changes: dict[str, str | list[str]], save: bool = True) -> list[tuple[str, str]]:
  sent = [(name, value) for name, value in fields if name not in changes]
  for name, value in changes.items():
    sent += [(name, one) for one in (value if isinstance(value, list) else [value])]
  return sent + ([("save", "yes")] if save else [])


def text(response) -> str:
  return response.get_data(as_text=True)


class RecordPages:
  """A browser on one trial's record pages."""

  def __init__(self, client, trialCode: str, query: str = "") -> None:
    self.client = client
    self.trialCode = trialCode
    self.query = query

  def address(self, part: str) -> str:
    return f"/trials/{self.trialCode}/record/{part}{self.query}"

  def show(self, part: str) -> str:
    response = self.client.get(self.address(part))
    assert response.status_code == 200, text(response)
    return text(response)

  def send(self, part: str, changes: dict, page: str | None = None, save: bool = True):
    fields = recordForm(page if page is not None else self.show(part))
    return self.client.post(self.address(part), data=MultiDict(filled(fields, changes, save)))

  def save(self, part: str, changes: dict, page: str | None = None) -> str:
    response = self.send(part, changes, page)
    assert response.status_code == 200 and "Saved." in text(response), text(response)
    return text(response)

  def more(self, part: str, group: str, page: str | None = None) -> str:
    response = self.send(part, {"more": group}, page, save=False)
    assert response.status_code == 200, text(response)
    return text(response)
