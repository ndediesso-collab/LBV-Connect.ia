from __future__ import annotations

import httpx

from oria_runtime.engine import LocalEngineSupervisor


class TestProtector:
    @staticmethod
    def protect(data: bytes) -> bytes:
        return data

    @staticmethod
    def unprotect(data: bytes) -> bytes:
        return data


def test_v2_readiness_uses_api_info_and_accepts_server_info(tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.method == "GET"
        assert request.url.path == "/api/info"
        assert request.headers.get("authorization", "").startswith("Basic ")
        return httpx.Response(200, json={
            "version": "2.4.5", "pid": 1234, "urls": [], "paths": {}
        })

    supervisor = LocalEngineSupervisor(
        "unused", 4096, tmp_path, health_transport=httpx.MockTransport(handler),
        secret_protector=TestProtector,
    )
    assert supervisor._healthy() is True


def test_v2_readiness_rejects_non_200(tmp_path):
    supervisor = LocalEngineSupervisor(
        "unused", 4096, tmp_path,
        health_transport=httpx.MockTransport(lambda request: httpx.Response(503)),
        secret_protector=TestProtector,
    )
    assert supervisor._healthy() is False
