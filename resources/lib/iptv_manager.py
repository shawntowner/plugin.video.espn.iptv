"""IPTV Manager (service.iptv.manager) local TCP socket integration."""

import json
import socket
from typing import Any, Callable, Dict


class IPTVManagerInterface:
    """Communicates generated channels and EPG to service.iptv.manager over localhost TCP."""

    def __init__(
        self,
        port: int,
        channels_provider: Callable[[], Dict[str, Any]],
        epg_provider: Callable[[], Dict[str, Any]],
        host: str = "127.0.0.1",
        timeout: float = 15.0,
    ) -> None:
        self.port = int(port)
        self.host = host
        self.timeout = timeout
        self._channels_provider = channels_provider
        self._epg_provider = epg_provider

    def _send_json(self, payload: Dict[str, Any]) -> None:
        raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(self.timeout)
        try:
            sock.connect((self.host, self.port))
            sock.sendall(raw)
        finally:
            sock.close()

    def send_channels(self) -> Dict[str, Any]:
        payload = self._channels_provider()
        self._send_json(payload)
        return payload

    def send_epg(self) -> Dict[str, Any]:
        payload = self._epg_provider()
        self._send_json(payload)
        return payload
