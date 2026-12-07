"""Tiny in-process Hindsight REST mock — stdlib only, no pytest dependency.

Shared by the regression suite (conftest.py) and the demo-output generator
(scripts/make_demo_outputs.py). Never reaches the network or real credentials.
"""
import json
import re
import urllib.parse
from http.server import BaseHTTPRequestHandler


class MockStore:
    """In-memory bank state + a call log for assertions."""

    def __init__(self, api_key="test-secret"):
        self.api_key = api_key
        self.banks = {}          # bank_id -> {"config": {...}, "memories": {...}}
        self.calls = []          # (method, path_without_query, body_or_None)

    def bank(self, bank_id):
        return self.banks.setdefault(bank_id, {"config": {}, "memories": {}, "_next": 1})

    def add_memory(self, bank_id, text, fact_type="world", state="valid", mid=None):
        bank = self.bank(bank_id)
        mid = mid or f"m{bank['_next']}"
        bank["_next"] += 1
        bank["memories"][mid] = {
            "id": mid, "text": text, "fact_type": fact_type, "state": state,
            "mentioned_at": "2026-01-15", "created_at": "2026-01-15",
        }
        return mid


class MockHandler(BaseHTTPRequestHandler):
    server_version = "MockHindsight/1.0"

    @property
    def store(self):
        return self.server.store

    def log_message(self, *args):  # keep test/demo output clean
        pass

    def _send(self, status, obj):
        body = json.dumps(obj).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        if not length:
            return None
        return json.loads(self.rfile.read(length).decode())

    def _authorized(self):
        if not self.store.api_key:
            return True
        return self.headers.get("Authorization") == f"Bearer {self.store.api_key}"

    def _route(self, method):
        if not self._authorized():
            return self._send(401, {"error": "unauthorized"})
        parsed = urllib.parse.urlparse(self.path)
        path = parsed.path
        query = urllib.parse.parse_qs(parsed.query)
        body = self._body() if method in ("POST", "PATCH", "PUT") else None
        self.store.calls.append((method, path, body))

        m = re.fullmatch(r"/v1/default/banks/([^/]+)/stats", path)
        if m and method == "GET":
            bank_id = m.group(1)
            if bank_id not in self.store.banks:
                return self._send(404, {"error": "unknown bank"})
            return self._send(200, {"bank_id": bank_id, "total_nodes": len(self.store.banks[bank_id]["memories"])})

        m = re.fullmatch(r"/v1/default/banks/([^/]+)/config", path)
        if m:
            bank = self.store.bank(m.group(1))
            if method == "GET":
                return self._send(200, {"bank_id": m.group(1), "config": dict(bank["config"])})
            if method == "PATCH":
                bank["config"].update((body or {}).get("updates", {}))
                return self._send(200, {"bank_id": m.group(1), "config": dict(bank["config"])})

        m = re.fullmatch(r"/v1/default/banks/([^/]+)/memories/list", path)
        if m and method == "GET":
            bank = self.store.bank(m.group(1))
            type_filter = (query.get("type") or [None])[0]
            limit = int((query.get("limit") or ["200"])[0])
            offset = int((query.get("offset") or ["0"])[0])
            items = [it for it in bank["memories"].values()
                     if type_filter is None or it["fact_type"] == type_filter]
            total = len(items)
            page = items[offset:offset + limit]
            return self._send(200, {"items": page, "total": total,
                                    "limit": limit, "offset": offset})

        m = re.fullmatch(r"/v1/default/banks/([^/]+)/memories", path)
        if m and method == "POST":
            bank = self.store.bank(m.group(1))
            items = (body or {}).get("items", [])
            for item in items:
                mid = f"m{bank['_next']}"
                bank["_next"] += 1
                bank["memories"][mid] = {
                    "id": mid, "text": item.get("content", ""),
                    "fact_type": "world", "state": "valid",
                    "tags": item.get("tags", []),
                    "metadata": item.get("metadata", {}),
                    "document_id": item.get("document_id"),
                    "mentioned_at": "2026-02-01", "created_at": "2026-02-01",
                }
            return self._send(200, {"success": True, "count": len(items)})

        m = re.fullmatch(r"/v1/default/banks/([^/]+)/memories/([^/]+)", path)
        if m:
            bank = self.store.bank(m.group(1))
            mid = m.group(2)
            item = bank["memories"].get(mid)
            if item is None:
                return self._send(404, {"error": "no such memory"})
            if method == "GET":
                return self._send(200, dict(item))
            if method == "PATCH":
                if "state" in (body or {}):
                    item["state"] = body["state"]
                if body and body.get("reason"):
                    item["invalidation_reason"] = body["reason"]
                return self._send(200, dict(item))

        return self._send(404, {"error": f"no route {method} {path}"})

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_PATCH(self):
        self._route("PATCH")
