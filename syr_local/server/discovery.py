"""Announce the state API to Home Assistant via Supervisor add-on discovery."""

from __future__ import annotations

import http.client
import json
import logging
import socket
import threading
import urllib.request
from typing import Any

_LOGGER = logging.getLogger(__name__)

SERVICE = "syr_local"
SUPERVISOR_URL = "http://supervisor"
RETRY_DELAYS_S = (5, 10, 20, 40, 60, 120)
HTTP_TIMEOUT_S = 10


class DiscoveryAnnouncer:
    """Send `{"host", "port", "serial"}` for the `syr_local` service.

    One background thread sends with retries, because Home Assistant may still
    be starting; it exits when nothing is pending. Without SUPERVISOR_TOKEN
    (standalone/dev) it does nothing.
    """

    def __init__(
        self,
        token: str | None,
        port: int,
        base_url: str = SUPERVISOR_URL,
        retry_delays_s: tuple[float, ...] = RETRY_DELAYS_S,
    ) -> None:
        self._token = token
        self._port = port
        self._base_url = base_url
        self._retry_delays_s = retry_delays_s
        # Guards the four fields below.
        self._changed = threading.Condition()
        self._stopped = False
        self._pending: str | None = None
        self._announced: str | None = None
        self._thread: threading.Thread | None = None

    def announce(self, serial: str) -> None:
        """Announce `serial` unless it is already announced or being announced."""
        if not self._token:
            _LOGGER.debug("No SUPERVISOR_TOKEN; skipping discovery")
            return
        with self._changed:
            if self._stopped or serial == (self._pending or self._announced):
                return
            self._pending = serial
            self._changed.notify_all()
            if self._thread is None:
                self._thread = threading.Thread(target=self._run, name="discovery", daemon=True)
                self._thread.start()

    def stop(self) -> None:
        with self._changed:
            self._stopped = True
            self._changed.notify_all()

    def join(self, timeout: float | None = None) -> None:
        with self._changed:
            thread = self._thread
        if thread is not None:
            thread.join(timeout)

    def _run(self) -> None:
        serial: str | None = None
        delays = iter(())
        while True:
            with self._changed:
                if self._stopped or self._pending is None:
                    self._thread = None
                    return
                if self._pending != serial:
                    serial = self._pending
                    delays = iter((0, *self._retry_delays_s))
                delay = next(delays, None)
                if delay is None:
                    _LOGGER.warning("Giving up on discovery; set up the integration manually")
                    self._pending = self._thread = None
                    return
                if self._changed.wait_for(
                    lambda: self._stopped or self._pending != serial, timeout=delay
                ):
                    continue
            if self._send(serial):
                with self._changed:
                    self._announced = serial
                    if self._pending == serial:
                        self._pending = None

    def _send(self, serial: str) -> bool:
        try:
            config = {"host": self._hostname(), "port": self._port, "serial": serial}
            result = self._request("POST", "/discovery", {"service": SERVICE, "config": config})
        except (OSError, ValueError, http.client.HTTPException) as err:
            _LOGGER.info("Discovery not sent yet (%s); retrying", err)
            return False
        _LOGGER.info(
            "Discovery sent for %s at %s:%s (%s)",
            serial, config["host"], self._port, result.get("data"),
        )
        return True

    def _hostname(self) -> str:
        try:
            info = self._request("GET", "/addons/self/info")
            hostname = info["data"]["hostname"]
            if isinstance(hostname, str) and hostname:
                return hostname
        except (OSError, ValueError, KeyError, TypeError, http.client.HTTPException) as err:
            _LOGGER.debug("Cannot read add-on hostname from Supervisor: %s", err)
        return socket.gethostname()

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        data = json.dumps(payload).encode() if payload is not None else None
        request = urllib.request.Request(
            self._base_url + path,
            data=data,
            method=method,
            headers={"Authorization": f"Bearer {self._token}", "Content-Type": "application/json"},
        )
        with urllib.request.urlopen(request, timeout=HTTP_TIMEOUT_S) as response:
            result = json.loads(response.read() or b"{}")
        if not isinstance(result, dict) or result.get("result", "ok") != "ok":
            raise ValueError(f"unexpected Supervisor response: {result!r}")
        return result
