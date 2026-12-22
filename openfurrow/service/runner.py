# SPDX-License-Identifier: Apache-2.0
"""The web server: cheroot, over HTTP or HTTPS, bound before it serves."""

from __future__ import annotations

import logging
import socket
import ssl
import sys
import threading
from pathlib import Path

from cheroot.ssl.builtin import BuiltinSSLAdapter
from cheroot.wsgi import Server
from flask import Flask

from openfurrow.config import OpenFurrowConfig, defaultConfig

listenBacklog = 128
keepAliveSeconds = 30
largestHeaderBytes = 64 * 1024
serverLog = logging.getLogger("openfurrow.service.server")


class ServiceError(RuntimeError):
  """The service cannot be started as configured."""


class CertificateOnDisk(BuiltinSSLAdapter):
  """HTTPS with a certificate read again whenever its files change, so a renewed one needs no restart."""

  def __init__(self, certificate: str, privateKey: str) -> None:
    super().__init__(certificate, privateKey)
    self._loaded = self._written()

  def _written(self) -> tuple[int, int]:
    return Path(self.certificate).stat().st_mtime_ns, Path(self.private_key).stat().st_mtime_ns

  def _refresh(self) -> None:
    try:
      written = self._written()
      if written == self._loaded:
        return
      context = ssl.create_default_context(purpose=ssl.Purpose.CLIENT_AUTH)
      context.load_cert_chain(self.certificate, self.private_key)
    except (OSError, ssl.SSLError) as error:
      serverLog.warning("the changed certificate cannot be used yet (%s); serving with the one read before", type(error).__name__)
      return
    self.context, self._loaded = context, written
    serverLog.info("serving with the renewed certificate")

  def wrap(self, sock):
    self._refresh()
    return super().wrap(sock)


class WebServer(Server):
  """A cheroot server on a socket already bound, whose log names no person and no address."""

  def __init__(self, listener: socket.socket, application: Flask, threads: int, certificate: CertificateOnDisk | None) -> None:
    super().__init__(listener.getsockname()[:2], application, numthreads=threads, request_queue_size=listenBacklog,
                     timeout=keepAliveSeconds)
    self.max_request_header_size = largestHeaderBytes
    self.ssl_adapter = certificate
    self._listener = listener
    self._stopped = threading.Event()
    self._starting = threading.Lock()

  @property
  def port(self) -> int:
    return self._listener.getsockname()[1]

  def bind(self, family, type, proto=0):
    self.socket = self._listener
    return self.socket

  def error_log(self, msg="", level=logging.INFO, traceback=False) -> None:
    error = sys.exception()
    serverLog.log(level, "%s", "a connection failed" if error is None else f"a connection failed: {error.__class__.__name__}")

  def run(self) -> None:
    """Serve until `stop`, called from another thread, has answered what was under way."""
    with self._starting:
      if self._stopped.is_set():
        return
      self.prepare()
    self.serve()
    self._stopped.wait()

  def stop(self) -> None:
    with self._starting:
      try:
        super().stop()
      finally:
        self._listener.close()
        self._stopped.set()


def runService(application: Flask, config: OpenFurrowConfig | None = None) -> None:
  """Bind and serve `application` per the config's service settings, until interrupted."""
  server = makeServer(application, config)
  try:
    server.run()
  finally:
    server.stop()


def makeServer(application: Flask, config: OpenFurrowConfig | None = None) -> WebServer:
  """The server, bound per the config's service settings and not yet serving."""
  settings = (config or defaultConfig()).service
  certificate = certificateFor(settings.tls)
  return WebServer(listen(settings.host, settings.port), application, settings.threads, certificate)


def listen(host: str, port: int) -> socket.socket:
  """A socket listening on the address, which no other socket shares."""
  try:
    family, _, _, _, address = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM, flags=socket.AI_PASSIVE)[0]
  except socket.gaierror as error:
    raise ServiceError(f"cannot listen on {host}:{port}: {error.strerror or error}") from error
  listener = socket.socket(family, socket.SOCK_STREAM)
  try:
    # Windows lets a second socket bind an address in use unless the first asked for it alone; elsewhere the
    # reuse option only lets a restarted server take its own address back without waiting.
    if sys.platform == "win32":
      listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
      listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(address)
    listener.listen(listenBacklog)
  except OSError as error:
    listener.close()
    raise ServiceError(f"cannot listen on {host}:{port}: {error.strerror or error}") from error
  return listener


def certificateFor(tls) -> CertificateOnDisk | None:
  """The certificate to serve HTTPS with, or None for plain HTTP."""
  if not tls.enabled:
    return None
  missing = [path for path in (tls.certificateFile, tls.privateKeyFile) if not Path(path).exists()]
  if missing:
    raise ServiceError(f"tls.enabled is true but these file(s) do not exist: {', '.join(missing)}")
  try:
    return CertificateOnDisk(tls.certificateFile, tls.privateKeyFile)
  except (OSError, ssl.SSLError) as error:
    raise ServiceError(f"the certificate {tls.certificateFile} and its key cannot be used: {error}") from error


def serviceUrl(config: OpenFurrowConfig) -> str:
  """The address the service is reached at, for an operator to open."""
  settings = config.service
  if settings.publicAddress is not None:
    return settings.publicAddress
  scheme = "https" if settings.tls.enabled else "http"
  host = f"[{settings.host}]" if ":" in settings.host else settings.host
  return f"{scheme}://{host}:{settings.port}"
