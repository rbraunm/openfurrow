# SPDX-License-Identifier: Apache-2.0
"""The web server as a service runs it: what it logs holds no personal data."""

from __future__ import annotations

import logging

from flask import Flask, Response, request

from openfurrow.osService.host import describe

requestLog = logging.getLogger("openfurrow.service.request")


def _route() -> str:
  return "(no route)" if request.url_rule is None else request.url_rule.rule


def logRequestsByRoute(application: Flask) -> None:
  @application.after_request
  def logRequest(response: Response) -> Response:
    requestLog.info("%s %s %s", request.method, _route(), response.status_code)
    return response

  def logException(errorInformation) -> None:
    requestLog.error("%s %s failed: %s", request.method, _route(), describe(errorInformation[1]))

  application.log_exception = logException
