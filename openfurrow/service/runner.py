# SPDX-License-Identifier: Apache-2.0
"""Running the service, with optional HTTPS."""

from __future__ import annotations

import socket
import sys
from pathlib import Path

from flask import Flask
from werkzeug.serving import BaseWSGIServer, ThreadedWSGIServer, WSGIRequestHandler, get_sockaddr, select_address_family

from openfurrow.config import OpenFurrowConfig, defaultConfig

listenBacklog = 128


class ServiceError(RuntimeError):
  """The service cannot be started as configured."""


def runService(application: Flask, config: OpenFurrowConfig | None = None) -> None:
  """Bind and serve `application` per the config's service settings."""
  makeServer(application, config).serve_forever()


def makeServer(application: Flask, config: OpenFurrowConfig | None = None,
               server: type[BaseWSGIServer] = ThreadedWSGIServer,
               requestHandler: type[WSGIRequestHandler] | None = None) -> BaseWSGIServer:
  """The server, bound per the config's service settings and not yet serving."""
  settings = config or defaultConfig()
  certificate = tlsContext(settings)
  listener = listen(settings.service.host, settings.service.port)
  try:
    return server(settings.service.host, settings.service.port, application, requestHandler,
                  ssl_context=certificate, fd=listener.fileno())
  finally:
    listener.close()


def listen(host: str, port: int) -> socket.socket:
  """A socket listening on the address, which no other socket shares."""
  family = select_address_family(host, port)
  listener = socket.socket(family, socket.SOCK_STREAM)
  try:
    # Windows lets a second socket bind an address in use unless the first asked for it alone; elsewhere the
    # reuse option only lets a restarted server take its own address back without waiting.
    if sys.platform == "win32":
      listener.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
      listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(get_sockaddr(host, port, family))
    listener.listen(listenBacklog)
  except OSError as error:
    listener.close()
    raise ServiceError(f"cannot listen on {host}:{port}: {error.strerror or error}") from error
  return listener


def tlsContext(config: OpenFurrowConfig) -> tuple[str, str] | None:
  """The (certificate, key) pair to serve with, or None for plain HTTP."""
  tls = config.service.tls
  if not tls.enabled:
    return None

  missing = [
    path for path in (tls.certificateFile, tls.privateKeyFile)
    if not Path(path).exists()
  ]
  if missing:
    raise ServiceError(
      f"tls.enabled is true but these file(s) do not exist: {', '.join(missing)}"
    )
  return (tls.certificateFile, tls.privateKeyFile)


def serviceUrl(config: OpenFurrowConfig) -> str:
  """The URL the service will be reachable at, for an operator to click."""
  settings = config.service
  scheme = "https" if settings.tls.enabled else "http"
  return f"{scheme}://{settings.host}:{settings.port}"
