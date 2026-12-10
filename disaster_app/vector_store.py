"""Qdrant cosine index. PostgreSQL owns visibility and passage contents."""

import re
from urllib.parse import urlsplit

import httpx


class VectorStoreError(RuntimeError):
    pass


class QdrantIndex:
    def __init__(self, url, collection, key="", *, transport=None):
        parts = urlsplit(url)
        loopback = parts.hostname in {"localhost", "127.0.0.1", "::1"}
        if (not parts.hostname or parts.username is not None or parts.password is not None
                or parts.query or parts.fragment or parts.scheme != "https" and
                not (parts.scheme == "http" and loopback)):
            raise ValueError("Qdrant requires HTTPS or a loopback HTTP endpoint")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", collection):
            raise ValueError("Invalid Qdrant collection")
        self.client = httpx.Client(base_url=url.rstrip("/") + "/", timeout=12, trust_env=False,
                                   transport=transport, headers={"api-key": key} if key else {})
        self.route = f"collections/{collection}"

    def _request(self, method, route, *, payload=None, missing=False, conflict=False):
        try:
            response = self.client.request(method, route, json=payload)
            if response.status_code == 404 and missing or response.status_code == 409 and conflict:
                return None
            response.raise_for_status()
            return response.json()["result"]
        except (httpx.HTTPError, ValueError, KeyError, TypeError):
            raise VectorStoreError("Qdrant request failed") from None

    def check(self):
        result = self._request("GET", self.route, missing=True)
        if result is None:
            return False
        try:
            vector = result["config"]["params"]["vectors"]
            valid = vector["size"] == 1024 and vector["distance"].lower() == "cosine"
        except (KeyError, AttributeError, TypeError):
            valid = False
        if not valid:
            raise VectorStoreError("Qdrant collection has incompatible vector parameters")
        return True

    def initialize(self):
        if not self.check():
            self._request("PUT", self.route, payload={"vectors": {"size": 1024, "distance": "Cosine"}},
                          conflict=True)
        if not self.check():
            raise VectorStoreError("Qdrant collection is unavailable")
        self._request("PUT", self.route + "/index?wait=true",
                      payload={"field_name": "generation", "field_schema": "keyword"})

    def upsert(self, generation, points):
        for start in range(0, len(points), 64):
            batch = [{"id": str(key), "vector": vector, "payload": {"generation": str(generation)}}
                     for key, vector in points[start:start + 64]]
            self._request("PUT", self.route + "/points?wait=true", payload={"points": batch})

    def search(self, vector, generations, limit=20):
        if not generations:
            return []
        result = self._request("POST", self.route + "/points/query", payload={
            "query": vector, "limit": limit, "with_payload": False,
            "filter": {"must": [{"key": "generation", "match": {"any": list(map(str, generations))}}]},
        })
        try:
            return [str(point["id"]) for point in result["points"]]
        except (TypeError, KeyError):
            raise VectorStoreError("Invalid Qdrant response") from None
