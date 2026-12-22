# SPDX-License-Identifier: Apache-2.0
"""The site a browser sees: its address, which requests are its own, who sent them, and what every answer carries."""

from __future__ import annotations

import gzip
import ipaddress
import threading
import time
from collections import deque
from urllib.parse import urlparse

from flask import Flask, Request, Response, request

from openfurrow.config.profile import ServiceSettings, isLoopback

phoneMark = "openfurrow.phone"

contentPolicy = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; object-src 'none'; "
                 "base-uri 'none'; frame-ancestors 'none'")
compressible = {"text/html", "text/css", "text/javascript", "text/csv", "text/plain", "application/json", "image/svg+xml"}


class Site:
  """What the service's settings say about the address people use."""

  def __init__(self, settings: ServiceSettings) -> None:
    self.settings = settings
    self.address = None if settings.publicAddress is None else urlparse(settings.publicAddress)
    self.secure = settings.tls.enabled if self.address is None else self.address.scheme == "https"
    self.reachable = not isLoopback(settings.host) or (self.address is not None and not isLoopback(self.address.hostname))
    self._proxies = [ipaddress.ip_network(proxy) for proxy in settings.trustedProxies]

  def origin(self, request: Request) -> str:
    return request.host_url.rstrip("/") if self.address is None else f"{self.address.scheme}://{self.address.netloc}"

  def isOwnOrigin(self, request: Request) -> bool | None:
    """Whether a request comes from this site's own pages; None when the sender does not say, as scripts do not."""
    source = request.headers.get("Origin") or request.headers.get("Referer")
    if not source:
      return False if request.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site") else None
    parsed = urlparse(source)
    return f"{parsed.scheme}://{parsed.netloc}" == self.origin(request)

  def isOwnHost(self, request: Request, openMode: bool) -> bool:
    """Whether the Host a request names is this site; another name for a loopback address is a DNS rebinding."""
    host = urlparse(f"//{request.host}").hostname or ""
    if self.address is not None and host == self.address.hostname:
      return True
    if isLoopback(host) or request.environ.get(phoneMark):
      return True
    return self.address is None and (not openMode or self.settings.openToNetwork)

  def clientAddress(self, request: Request) -> str:
    """The address a request came from, past the proxies the settings trust."""
    address = request.remote_addr or ""
    for forwarded in reversed([part.strip() for part in request.headers.get("X-Forwarded-For", "").split(",") if part.strip()]):
      if not self._trusted(address):
        break
      address = forwarded
    return address

  def _trusted(self, address: str) -> bool:
    try:
      found = ipaddress.ip_address(address)
    except ValueError:
      return False
    return any(found in proxy for proxy in self._proxies)


def installHeaders(application: Flask, site: Site) -> None:
  @application.after_request
  def protect(response: Response) -> Response:
    headers = {
      "Content-Security-Policy": contentPolicy, "X-Content-Type-Options": "nosniff", "Referrer-Policy": "same-origin",
      "Cross-Origin-Opener-Policy": "same-origin",
    }
    if site.secure:
      headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.endpoint == "web.static" and request.args.get("v") and response.status_code == 200:
      headers["Cache-Control"] = "public, max-age=31536000, immutable"
      response.headers.pop("Cache-Control", None)
    elif response.cache_control.max_age is None and not response.cache_control.no_store:
      headers.setdefault("Cache-Control", "private, no-cache")
    for name, value in headers.items():
      response.headers.setdefault(name, value)
    return response

  @application.after_request
  def compress(response: Response) -> Response:
    """Text goes out compressed: a field phone may have one bar."""
    if response.mimetype not in compressible or response.status_code != 200 or "Content-Encoding" in response.headers:
      return response
    response.vary.add("Accept-Encoding")
    if not request.accept_encodings["gzip"] or (response.content_length or 0) < 1000:
      return response
    response.direct_passthrough = False
    response.set_data(gzip.compress(response.get_data(), 6, mtime=0))
    response.headers["Content-Encoding"] = "gzip"
    tag, isWeak = response.get_etag()
    if tag is not None and not isWeak:
      response.set_etag(tag, weak=True)
    return response


class SignInThrottle:
  """Refuses further tries after too many failures for one name or from one address, for a while."""

  def __init__(self, failures: int = 5, failuresFromAddress: int = 30, seconds: float = 900.0, clock=time.monotonic) -> None:
    self.limits = {"name": failures, "address": failuresFromAddress}
    self.seconds = seconds
    self._clock = clock
    self._lock = threading.Lock()
    self._failed: dict[tuple[str, str], deque[float]] = {}

  def _keys(self, userName: str, address: str) -> list[tuple[str, str]]:
    return [("name", f"{userName.strip().casefold()}\n{address}"), ("address", address)]

  def waitFor(self, userName: str, address: str) -> int:
    """How many seconds the next try has to wait; 0 when it need not."""
    now = self._clock()
    with self._lock:
      waits = []
      for key in self._keys(userName, address):
        failed = self._failed.get(key)
        while failed and failed[0] <= now - self.seconds:
          failed.popleft()
        if failed and len(failed) >= self.limits[key[0]]:
          waits.append(failed[-self.limits[key[0]]] + self.seconds - now)
        elif failed is not None and not failed:
          del self._failed[key]
      return int(max(waits) + 1) if waits else 0

  def failed(self, userName: str, address: str) -> None:
    now = self._clock()
    with self._lock:
      if len(self._failed) > 10_000:
        self._failed = {key: held for key, held in self._failed.items() if held and held[-1] > now - self.seconds}
      for key in self._keys(userName, address):
        self._failed.setdefault(key, deque(maxlen=self.limits[key[0]] + 1)).append(now)

  def succeeded(self, userName: str, address: str) -> None:
    with self._lock:
      self._failed.pop(self._keys(userName, address)[0], None)
