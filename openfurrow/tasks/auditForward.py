# SPDX-License-Identifier: Apache-2.0
"""The kind `auditForward`: send the audit log on, every event once in order, to a file a collector reads or to a syslog server."""

from __future__ import annotations

import json
import os
import socket
import ssl
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from openfurrow.tasks.model import RunContext, TaskKind

if TYPE_CHECKING:
  from openfurrow.store.audit import AuditEvent

atOnce = 500
longestDatagram = 8192
_facility = 13  # Log audit, RFC 5424.
_warning, _informational = 4, 6


class AuditForwardParameters(BaseModel):
  model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

  to: Literal["file", "udp", "tcp", "tls"] = Field(description="file: a line of JSON for each event; udp, tcp, tls: a syslog server (RFC 5424).")
  file: str | None = Field(default=None, min_length=1, description="The file's path, for 'file'. It is only ever added to, so that logrotate may take it away.")
  host: str | None = Field(default=None, min_length=1, description="The syslog server.")
  port: Annotated[int, Field(ge=1, le=65535)] | None = Field(default=None, description="514 for udp and tcp and 6514 for tls unless given.")
  certificateAuthority: str | None = Field(default=None, min_length=1, description="A PEM file of the authority that signed the server's certificate, where it is one of your own.")

  @model_validator(mode="after")
  def placeGoesWithTheWay(self) -> AuditForwardParameters:
    if self.to == "file":
      if self.file is None or self.host is not None or self.port is not None or self.certificateAuthority is not None:
        raise ValueError("to 'file' takes file, and no host, port or certificateAuthority")
    elif self.host is None or self.file is not None:
      raise ValueError(f"to '{self.to}' takes host, and no file")
    elif self.certificateAuthority is not None and self.to != "tls":
      raise ValueError("a certificateAuthority goes with tls")
    return self


def written(event: AuditEvent) -> str:
  return json.dumps(event.model_dump(mode="json"), sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def syslogMessage(event: AuditEvent, host: str) -> bytes:
  """An event as RFC 5424 has it: what was refused is a warning."""
  severity = _warning if event.action.endswith(".refused") else _informational
  name = "".join(sign if sign.isascii() and sign.isprintable() and sign != " " else "-" for sign in event.action)[:32]
  return f"<{8 * _facility + severity}>1 {event.at} {host} openfurrow - {name} - \ufeff{written(event)}".encode("utf-8")


@contextmanager
def _sender(parameters: AuditForwardParameters) -> Iterator[Callable[[list[AuditEvent]], None]]:
  if parameters.to == "file":
    path = Path(parameters.file)
    with open(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o640), "a", encoding="utf-8", newline="\n") as file:
      def add(events: list[AuditEvent]) -> None:
        file.writelines(written(event) + "\n" for event in events)
        file.flush()
        os.fsync(file.fileno())
      yield add
    return
  host = socket.gethostname()
  address = (parameters.host, parameters.port or (6514 if parameters.to == "tls" else 514))
  if parameters.to == "udp":
    family, kind, protocol, _, place = socket.getaddrinfo(*address, type=socket.SOCK_DGRAM)[0]
    with socket.socket(family, kind, protocol) as sender:
      def cast(events: list[AuditEvent]) -> None:
        for event in events:
          message = syslogMessage(event, host)
          if len(message) > longestDatagram:
            message = syslogMessage(event.model_copy(update={"detail": {"leftOut": f"{len(message)} bytes do not fit a datagram"}}), host)
          sender.sendto(message, place)
      yield cast
    return
  with socket.create_connection(address, timeout=20) as plain:
    connection = ssl.create_default_context(cafile=parameters.certificateAuthority).wrap_socket(plain, server_hostname=parameters.host) if parameters.to == "tls" else plain
    with connection:
      def stream(events: list[AuditEvent]) -> None:
        # Each message with its length before it (RFC 5425), so that a line break in one ends nothing.
        messages = [syslogMessage(event, host) for event in events]
        connection.sendall(b"".join(b"%d %s" % (len(message), message) for message in messages))
      yield stream
      _sentEverything(connection)


def _sentEverything(connection: socket.socket) -> None:
  """Tell the far end there is no more, before the connection is closed.

  A close with nothing said first can reach the far end as a reset, and a reader that has not yet taken what was sent
  loses it; the audit trail's whole promise is that every event goes on. Where the far end has closed first there is
  nothing to tell it, and nothing of ours was lost by that.
  """
  try:
    if isinstance(connection, ssl.SSLSocket):
      connection.unwrap()
    else:
      connection.shutdown(socket.SHUT_WR)
  except OSError:
    return


def _run(context: RunContext, parameters: AuditForwardParameters) -> str:
  sent = 0
  while events := context.workspace.eventsToForward(context.taskName, atOnce):
    with _sender(parameters) as send:
      send(events)
    context.workspace.eventsForwarded(context.taskName, events[-1].eventID)
    sent += len(events)
  return f"{sent} events sent to {parameters.file or parameters.host}"


auditForward = TaskKind("auditForward", AuditForwardParameters, "*/5 * * * *", 600, _run)
