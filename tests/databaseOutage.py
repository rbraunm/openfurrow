# SPDX-License-Identifier: Apache-2.0
"""A database a test takes away and gives back, with the driver's own errors in between."""

import socket
import sqlite3
import threading
from urllib.parse import urlsplit, urlunsplit


class _Relay:
  """Every connection to a port of the loopback address carried to a server and back, until it is cut."""

  def __init__(self, host: str, port: int) -> None:
    self._server = (host, port)
    self._lock = threading.Lock()
    self._sockets: list[socket.socket] = []
    self._listener: socket.socket | None = None
    self.port = 0
    self.restore()

  def restore(self) -> None:
    listener = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    listener.bind(("127.0.0.1", self.port))
    listener.listen()
    self.port = listener.getsockname()[1]
    self._listener = listener
    threading.Thread(target=self._accept, args=(listener,), daemon=True).start()

  def cut(self) -> None:
    # Closing a listening socket does not wake a thread waiting on it in accept() on Linux; shutting it down does.
    try:
      self._listener.shutdown(socket.SHUT_RDWR)
    except OSError:
      pass
    self._listener.close()
    with self._lock:
      held, self._sockets = self._sockets, []
    for one in held:
      one.close()

  def _accept(self, listener: socket.socket) -> None:
    while True:
      try:
        client, _ = listener.accept()
      except OSError:
        return
      try:
        server = socket.create_connection(self._server)
      except OSError:
        client.close()
        continue
      with self._lock:
        self._sockets += [client, server]
      for source, target in ((client, server), (server, client)):
        threading.Thread(target=self._carry, args=(source, target), daemon=True).start()

  @staticmethod
  def _carry(source: socket.socket, target: socket.socket) -> None:
    try:
      while data := source.recv(65536):
        target.sendall(data)
    except OSError:
      pass
    for one in (source, target):
      try:
        one.close()
      except OSError:
        pass


class Outage:
  """`location` is the store as the code under test opens it."""

  def __init__(self, location: str, storeKind: str) -> None:
    self._lock: sqlite3.Connection | None = None
    self._relay: _Relay | None = None
    if storeKind == "sqlite":
      self.location, self.fault = location, "database is locked"
      self._file = location
      return
    parts = urlsplit(location)
    self._relay = _Relay(parts.hostname, parts.port)
    credentials = parts.netloc.rpartition("@")[0]
    self.location = urlunsplit(parts._replace(netloc=f"{credentials}@127.0.0.1:{self._relay.port}"))
    self.fault = "Can't create a connection to host 127.0.0.1"

  def begin(self) -> None:
    if self._relay is not None:
      self._relay.cut()
      return
    self._lock = sqlite3.connect(self._file, isolation_level=None)
    self._lock.execute("BEGIN EXCLUSIVE")

  def end(self) -> None:
    if self._relay is not None:
      self._relay.restore()
      return
    self._lock.rollback()
    self._lock.close()
    self._lock = None

  def close(self) -> None:
    if self._relay is not None:
      self._relay.cut()
    elif self._lock is not None:
      self.end()
