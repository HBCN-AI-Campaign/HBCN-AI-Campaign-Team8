import unittest

from scripts.probe_paddle_route import inspect_http_contract


class FakeResponse:
    def __init__(self, status_code, payload=None):
        self.status_code = status_code
        self._payload = payload or {}

    def json(self):
        return self._payload


class GetOnlyClient:
    def __init__(self):
        self.methods = []

    def get(self, url):
        self.methods.append(("GET", url.rsplit("/", 1)[-1]))
        if url.endswith("/health"):
            return FakeResponse(200, {"status": "ok"})
        return FakeResponse(200, {"paths": {"/analyze": {"post": {}}}})

    def post(self, *args, **kwargs):
        raise AssertionError("route preflight must never POST")


class PaddleRouteProbeTests(unittest.TestCase):
    def test_contract_probe_uses_only_health_and_openapi_gets(self):
        client = GetOnlyClient()

        result = inspect_http_contract(client, "http://127.0.0.1:43210")

        self.assertEqual(result, {
            "health_status": 200,
            "openapi_status": 200,
            "analyze_path_present": True,
        })
        self.assertEqual(client.methods, [("GET", "health"), ("GET", "openapi.json")])


if __name__ == "__main__":
    unittest.main()
