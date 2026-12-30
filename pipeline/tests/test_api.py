# -*- coding: utf-8 -*-
import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from pipeline import api, config


class _Handler(BaseHTTPRequestHandler):
    calls: list[dict] = []
    retry_count: int = 0

    def log_message(self, fmt, *args):  # noqa: A003 - silence test server logs
        return

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length) if length else b""
        type(self).calls.append(
            {
                "path": self.path,
                "headers": {k.lower(): v for k, v in self.headers.items()},
                "body": body,
            }
        )
        if self.path == "/retry":
            type(self).retry_count += 1
            if type(self).retry_count == 1:
                self._send(503, b'{"ok":false,"error":"busy","message":"\xd0\x97\xd0\xb0\xd0\xbd\xd1\x8f\xd1\x82\xd0\xbe"}')
                return
            self._send(200, b'{"ok":true,"new":["g1"],"recent":[]}')
            return
        if self.path == "/unauthorized":
            self._send(401, '{"ok":false,"error":"unauthorized","message":"Неверный токен"}'.encode("utf-8"))
            return
        if self.path == "/html-error":
            self._send(502, "<html><body>Bad gateway</body></html>".encode("utf-8"))
            return
        if self.path == "/pipeline/check":
            self._send(200, b'{"ok":true,"new":["g1"],"recent":[{"id":"d1","kind":"digest","sourceGuids":["g1"]}]}')
            return
        self._send(404, b'{"ok":false,"error":"not_found"}')

    def _send(self, status: int, body: bytes):
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class _Server:
    def __enter__(self):
        _Handler.calls = []
        _Handler.retry_count = 0
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        return self

    def __exit__(self, *exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(timeout=3)


class ErrorBodyTests(unittest.TestCase):
    def test_worker_error_json_is_parsed(self):
        msg = api._error_message_from_body(
            '{"ok":false,"error":"unauthorized","message":"Неверный токен"}'.encode("utf-8"), 401
        )
        self.assertEqual(msg, "HTTP 401: Неверный токен [unauthorized]")

    def test_code_only_and_non_json(self):
        self.assertEqual(api._error_message_from_body(b'{"error":"rate_limited"}', 429), "HTTP 429: rate_limited")
        msg = api._error_message_from_body(b"<html><body>Bad gateway</body></html>", 502)
        self.assertEqual(msg, "HTTP 502: Bad gateway")


class HttpRequestTests(unittest.TestCase):
    def test_invalid_url_rejected(self):
        with self.assertRaises(api.ApiError):
            api.http_request("file:///etc/passwd")

    def test_retry_then_success(self):
        with _Server() as srv:
            with mock.patch("pipeline.api.time.sleep") as sleep:
                status, body, headers = api.http_request(
                    srv.base + "/retry", method="POST", data=b"{}", attempts=2
                )
            self.assertEqual(status, 200)
            self.assertEqual(json.loads(body)["new"], ["g1"])
            self.assertEqual(_Handler.retry_count, 2)
            sleep.assert_called_once()
            self.assertEqual(len(_Handler.calls), 2)
            self.assertEqual(_Handler.calls[0]["headers"]["user-agent"], config.USER_AGENT)

    def test_http_error_parsed_and_not_retried_for_401(self):
        with _Server() as srv:
            with self.assertRaises(api.ApiError) as ctx:
                api.http_request(srv.base + "/unauthorized", method="POST", data=b"{}", attempts=3)
            self.assertEqual(ctx.exception.status, 401)
            self.assertIn("Неверный токен", str(ctx.exception))
            self.assertEqual(len(_Handler.calls), 1)

    def test_retry_status_exhaustion(self):
        with _Server() as srv:
            with mock.patch("pipeline.api.time.sleep"):
                with self.assertRaises(api.ApiError) as ctx:
                    api.http_request(srv.base + "/html-error", method="POST", data=b"{}", attempts=2)
            self.assertEqual(ctx.exception.status, 502)
            self.assertEqual(len(_Handler.calls), 2)

    def test_network_error_is_wrapped(self):
        # Порт 9 на localhost обычно закрыт — проверяем обработку сетевой ошибки без реального ожидания.
        with mock.patch("pipeline.api.time.sleep"):
            with self.assertRaises(api.ApiError):
                api.http_request("http://127.0.0.1:9/nope", method="GET", attempts=1, timeout=1.0)


class PipelineCallTests(unittest.TestCase):
    def test_check_builds_authorized_post(self):
        captured = {}

        def fake_http(url, *, method="GET", data=None, headers=None, timeout=45.0, attempts=3, retry_statuses=None):
            captured.update(url=url, method=method, data=data, headers=headers, timeout=timeout, attempts=attempts)
            return 200, b'{"ok":true,"new":["g1"],"recent":[]}', {}

        with mock.patch.object(config, "api_base_url", return_value="https://worker.example"), \
             mock.patch.object(config, "pipeline_token", return_value="secret-token-value"), \
             mock.patch.object(api, "http_request", side_effect=fake_http):
            result = api.check(["g1", "g2"])
        self.assertTrue(result["ok"])
        self.assertEqual(captured["url"], "https://worker.example/api/pipeline/check")
        self.assertEqual(captured["method"], "POST")
        self.assertEqual(captured["headers"]["Authorization"], "Bearer secret-token-value")
        self.assertEqual(captured["headers"]["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(json.loads(captured["data"].decode("utf-8")), {"guids": ["g1", "g2"]})

    def test_path_without_leading_slash_and_relative_url(self):
        captured = {}

        def fake_http(url, **kwargs):
            captured["url"] = url
            return 200, b'{"ok":true}', {}

        with mock.patch.object(config, "api_base_url", return_value="https://worker.example/"), \
             mock.patch.object(config, "pipeline_token", return_value="t"), \
             mock.patch.object(api, "http_request", side_effect=fake_http):
            api.pipeline_call("api/pipeline/rebuild", {"horizonHours": 24})
        self.assertEqual(captured["url"], "https://worker.example/api/pipeline/rebuild")

    def test_missing_token_rejected(self):
        with mock.patch.object(config, "pipeline_token", return_value=""):
            with self.assertRaises(api.ApiError) as ctx:
                api.check(["g1"])
        self.assertIn("PIPELINE_TOKEN", str(ctx.exception))

    def test_non_json_response_does_not_leak_token(self):
        with mock.patch.object(config, "api_base_url", return_value="https://worker.example"), \
             mock.patch.object(config, "pipeline_token", return_value="super-secret-token"), \
             mock.patch.object(api, "http_request", return_value=(200, b"<html>oops</html>", {})):
            with self.assertRaises(api.ApiError) as ctx:
                api.check(["g1"])
        self.assertNotIn("super-secret-token", str(ctx.exception))

    def test_music_and_ingest_payloads(self):
        calls = []

        def fake_call(path, payload=None, **kwargs):
            calls.append((path, payload, kwargs))
            return {"ok": True}

        with mock.patch.object(api, "pipeline_call", side_effect=fake_call):
            api.ingest([{"id": "x"}])
            api.music({"tracks": []})
            api.music_check()
            api.music_upload("t1", "t1.m4a", 150.0, "QUJD")
            api.rebuild(12)
        self.assertEqual(calls[0][0], "/api/pipeline/ingest")
        self.assertEqual(calls[0][1], {"capsules": [{"id": "x"}]})
        self.assertEqual(calls[0][2]["timeout"], 150.0)
        self.assertEqual(calls[1][0], "/api/pipeline/music")
        self.assertEqual(calls[1][1], {"manifest": {"tracks": []}})
        self.assertEqual(calls[2][0], "/api/pipeline/music/check")
        self.assertEqual(calls[2][1], {})
        self.assertEqual(calls[3][0], "/api/pipeline/music/upload")
        self.assertEqual(
            calls[3][1],
            {"id": "t1", "file": "t1.m4a", "duration": 150.0, "audioBase64": "QUJD"},
        )
        self.assertEqual(calls[3][2]["timeout"], 180.0)
        self.assertEqual(calls[4][0], "/api/pipeline/rebuild")
        self.assertEqual(calls[4][1], {"horizonHours": 12})


class ReportTests(unittest.TestCase):
    def test_report_without_token_returns_false(self):
        with mock.patch.object(config, "pipeline_token", return_value=""):
            self.assertFalse(api.report("test", source="news"))

    def test_report_is_best_effort(self):
        with mock.patch.object(config, "pipeline_token", return_value="t"), \
             mock.patch.object(api, "pipeline_call", side_effect=api.ApiError("boom")):
            self.assertFalse(api.report("test", source="news", level="error", data={"x": 1}))

    def test_report_payload(self):
        captured = {}

        def fake_call(path, payload=None, **kwargs):
            captured.update(path=path, payload=payload)
            return {"ok": True}

        with mock.patch.object(config, "pipeline_token", return_value="t"), \
             mock.patch.object(api, "pipeline_call", side_effect=fake_call):
            ok = api.report("Привет", source="music", level="warn", data={"a": 2})
        self.assertTrue(ok)
        self.assertEqual(captured["path"], "/api/pipeline/report")
        self.assertEqual(captured["payload"], {"source": "music", "level": "warn", "message": "Привет", "data": {"a": 2}})


class ConfigTests(unittest.TestCase):
    def test_daypart_boundaries_minsk(self):
        # 2026-12-30 00:00 UTC = 03:00 Минск (night).
        base = 1_798_588_800  # 2026-12-30T00:00:00Z
        cases = {
            3: "night",   # 06:59
            4: "morning",  # 07:00
            7: "day",      # 10:00
            14: "evening",  # 17:00
            17: "attention",  # 20:00
            20: "night",   # 23:00
        }
        for hour_utc, expected in cases.items():
            self.assertEqual(config.daypart_for_epoch(base + hour_utc * 3600), expected, hour_utc)
            self.assertEqual(config.daypart_for_epoch(base + hour_utc * 3600 + 3599), expected, hour_utc)
        self.assertEqual(config.daypart_for_epoch(base + 3 * 3600 - 1), "night")
        self.assertEqual(config.daypart_for_epoch(base + 23 * 3600 + 3599), "night")

    def test_api_and_assets_base_precedence(self):
        with mock.patch.dict(os.environ, {"TZ_API_BASE": "https://a.example/", "WORKER_URL": "https://w.example"}, clear=False):
            self.assertEqual(config.api_base_url(), "https://a.example")
        with mock.patch.dict(os.environ, {"WORKER_URL": "https://w.example/"}, clear=False):
            os.environ.pop("TZ_API_BASE", None)
            self.assertEqual(config.api_base_url(), "https://w.example")
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("TZ_API_BASE", None)
            os.environ.pop("WORKER_URL", None)
            self.assertEqual(config.api_base_url(), config.DEFAULT_PUBLIC_URL)
            os.environ.pop("TZ_ASSETS_BASE", None)
            self.assertEqual(config.assets_base_url(), config.DEFAULT_PUBLIC_URL)
            self.assertEqual(config.public_base_url(), config.DEFAULT_PUBLIC_URL)


if __name__ == "__main__":
    unittest.main()
