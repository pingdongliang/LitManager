"""Small HTTP client for the LitManager service (local or through the SSH tunnel)."""
import json
import mimetypes
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path


class ApiError(Exception):
    pass


class Api:
    def __init__(self, base_url: str):
        self.base = base_url.rstrip("/")

    def _req(self, method, path, params=None, body=None, raw=False, timeout=60, headers=None):
        url = self.base + path
        if params:
            params = {k: v for k, v in params.items() if v is not None and v != ""}
            url += "?" + urllib.parse.urlencode(params)
        data = None
        hdrs = dict(headers or {})
        if body is not None and not isinstance(body, bytes):
            data = json.dumps(body).encode()
            hdrs["Content-Type"] = "application/json"
        elif isinstance(body, bytes):
            data = body
        req = urllib.request.Request(url, data=data, method=method, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                content = r.read()
                if raw:
                    return content, r.headers
                return json.loads(content) if content else None
        except urllib.error.HTTPError as e:
            try:
                detail = json.loads(e.read()).get("detail", "")
            except Exception:
                detail = ""
            raise ApiError(detail or f"HTTP {e.code}")
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as e:
            raise ApiError(f"Cannot reach the LitManager service ({e})")

    def get(self, path, **params):
        return self._req("GET", path, params)

    def post(self, path, body=None, timeout=120):
        return self._req("POST", path, body=body if body is not None else {}, timeout=timeout)

    def patch(self, path, body):
        return self._req("PATCH", path, body=body)

    def put(self, path, body):
        return self._req("PUT", path, body=body)

    def delete(self, path):
        return self._req("DELETE", path)

    def raw(self, path, **params):
        return self._req("GET", path, params, raw=True, timeout=180)

    def upload(self, path, files, field="files", timeout=300):
        boundary = uuid.uuid4().hex
        parts = []
        for f in files:
            f = Path(f)
            ctype = mimetypes.guess_type(f.name)[0] or "application/octet-stream"
            parts.append(
                f'--{boundary}\r\nContent-Disposition: form-data; name="{field}"; filename="{f.name}"\r\n'
                f"Content-Type: {ctype}\r\n\r\n".encode() + f.read_bytes() + b"\r\n")
        body = b"".join(parts) + f"--{boundary}--\r\n".encode()
        return self._req("POST", path, body=body, timeout=timeout,
                         headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})

    def alive(self) -> bool:
        try:
            self._req("GET", "/api/status", timeout=3)
            return True
        except ApiError:
            return False
