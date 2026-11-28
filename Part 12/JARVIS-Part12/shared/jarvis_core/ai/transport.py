"""HTTP transport used by providers: one place that maps network/HTTP failures to ProviderError kinds."""
import http.client
import json
import socket
import urllib.error
import urllib.request
from typing import Dict, Iterator, Optional


class ProviderError(Exception):
    """kind: auth | rate_limit | server | timeout | unreachable | bad_request | invalid_response | offline | privacy"""
    def __init__(self, kind: str, message: str, status: Optional[int] = None):
        super().__init__(message)
        self.kind, self.status = kind, status


def _kind_for_status(status: int) -> str:
    if status in (401, 403):
        return "auth"
    if status == 429:
        return "rate_limit"
    if status >= 500:
        return "server"
    return "bad_request"


class UrllibTransport:
    def _open(self, req: urllib.request.Request, timeout: float):
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        except urllib.error.HTTPError as e:
            body = ""
            try:
                body = e.read(2000).decode("utf-8", "replace")
            except Exception:
                pass
            raise ProviderError(_kind_for_status(e.code), "HTTP %d %s" % (e.code, body[:200]), e.code)
        except (socket.timeout, TimeoutError):
            raise ProviderError("timeout", "the provider did not answer in time")
        except urllib.error.URLError as e:
            if isinstance(e.reason, (socket.timeout, TimeoutError)):
                raise ProviderError("timeout", "the provider did not answer in time")
            raise ProviderError("unreachable", "cannot reach the provider (%s)" % e.reason)
        except OSError as e:
            raise ProviderError("unreachable", "cannot reach the provider (%s)" % e)

    def get_json(self, url: str, headers: Dict[str, str], timeout: float) -> dict:
        with self._open(urllib.request.Request(url, headers=headers, method="GET"), timeout) as r:
            return self._json(self._read(r, 5_000_000))

    def post_json(self, url: str, headers: Dict[str, str], payload: dict, timeout: float) -> dict:
        req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json", **headers}, method="POST")
        with self._open(req, timeout) as r:
            return self._json(self._read(r, 20_000_000))

    def stream_lines(self, url: str, headers: Dict[str, str], payload: dict, timeout: float) -> Iterator[str]:
        req = urllib.request.Request(url, data=json.dumps(payload).encode(), headers={"Content-Type": "application/json", **headers}, method="POST")
        r = self._open(req, timeout)
        try:
            for raw in r:
                yield raw.decode("utf-8", "replace").rstrip("\r\n")
            if getattr(r, "length", None):            # EOF before the announced Content-Length: the connection was cut
                raise ProviderError("unreachable", "the connection dropped in the middle of the answer")
        except (socket.timeout, TimeoutError):
            raise ProviderError("timeout", "the stream stalled")
        except (http.client.HTTPException, OSError) as exc:
            raise ProviderError("unreachable", "the connection dropped in the middle of the answer (%s)" % type(exc).__name__)
        finally:
            r.close()

    @staticmethod
    def _read(r, limit: int) -> bytes:
        try:
            return r.read(limit)
        except (socket.timeout, TimeoutError):
            raise ProviderError("timeout", "the provider stopped answering")
        except (http.client.HTTPException, OSError) as exc:
            raise ProviderError("unreachable", "the connection dropped (%s)" % type(exc).__name__)

    @staticmethod
    def _json(raw: bytes) -> dict:
        try:
            d = json.loads(raw.decode("utf-8"))
        except Exception:
            raise ProviderError("invalid_response", "the provider returned something that is not JSON")
        if not isinstance(d, dict):
            raise ProviderError("invalid_response", "unexpected response shape")
        return d
