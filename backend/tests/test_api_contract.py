"""Contract and SQLite persistence tests for Project Sentinel backend.

Runs cleanly with stdlib unittest even if FastAPI isn't installed locally
by providing a minimal decorator stub, while importing the real FastAPI app
when FastAPI is available (e.g., in CI after installing backend/requirements.txt).
"""

from __future__ import annotations

import importlib.util
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
_TEMP_DB_DIR = tempfile.TemporaryDirectory()
os.environ["SENTINEL_DB_PATH"] = str(Path(_TEMP_DB_DIR.name) / "test_sentinel.db")


def _load_backend_module():
    if importlib.util.find_spec("fastapi") is None:
        fastapi_stub = types.ModuleType("fastapi")

        class _App:
            def __init__(self, *args, **kwargs):
                self.routes = []

            def add_middleware(self, *args, **kwargs):
                pass

            def _reg(self, method, path):
                def dec(fn):
                    self.routes.append((method, path, fn.__name__))
                    return fn

                return dec

            def get(self, path):
                return self._reg("GET", path)

            def post(self, path):
                return self._reg("POST", path)

            def put(self, path):
                return self._reg("PUT", path)

            def websocket(self, path):
                return self._reg("WS", path)

        fastapi_stub.FastAPI = _App
        fastapi_stub.WebSocket = object
        fastapi_stub.WebSocketDisconnect = Exception
        cors_stub = types.ModuleType("fastapi.middleware.cors")
        cors_stub.CORSMiddleware = object
        sys.modules["fastapi"] = fastapi_stub
        sys.modules["fastapi.middleware"] = types.ModuleType("fastapi.middleware")
        sys.modules["fastapi.middleware.cors"] = cors_stub

    if str(BACKEND_DIR) not in sys.path:
        sys.path.insert(0, str(BACKEND_DIR))

    spec = importlib.util.spec_from_file_location("sentinel_backend_main", BACKEND_DIR / "main.py")
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sentinel = _load_backend_module()


class ProjectSentinelBackendTests(unittest.TestCase):
    def test_health_and_provider_status(self) -> None:
        h = sentinel.health()
        self.assertEqual(h["status"], "ok")
        self.assertEqual(h["service"], "sentinel-backend")

        p = sentinel.provider_status()
        self.assertIn("safety", p)
        self.assertTrue(p["safety"]["require_human_approval"])

    def test_services_and_incidents_present(self) -> None:
        services = sentinel.list_services()
        self.assertGreaterEqual(len(services), 3)
        incidents = sentinel.list_incidents()
        self.assertGreaterEqual(len(incidents), 1)
        self.assertEqual(sentinel.get_service("svc-billing")["name"], "billing-service")

    def test_telemetry_logs_filtering(self) -> None:
        all_logs = sentinel.telemetry_logs()
        billing_logs = sentinel.telemetry_logs(service="billing-service")
        self.assertGreaterEqual(len(all_logs), len(billing_logs))
        self.assertTrue(all(log["service"] == "billing-service" for log in billing_logs))

    def test_recovery_lifecycle_persists_to_sqlite(self) -> None:
        import db as state_db

        db_path = os.environ["SENTINEL_DB_PATH"]
        action_id = sentinel.recovery_actions()[0]["id"]

        approved = sentinel.approve_recovery(action_id, {"comment": "phase4-sqlite-approve"})
        self.assertEqual(approved["authorizationStatus"], "authorized")
        self.assertEqual(approved["executionStatus"], "approved")

        # Re-read straight from SQLite to prove state persisted beyond in-memory dicts
        persisted = state_db.get_recovery_action(action_id, db_path=db_path)
        self.assertIsNotNone(persisted)
        assert persisted is not None
        self.assertEqual(persisted["authorizationStatus"], "authorized")
        self.assertEqual(persisted["auditTrail"][-1]["detail"], "phase4-sqlite-approve")

        executed = sentinel.execute_recovery(action_id, {})
        self.assertEqual(executed["executionStatus"], "succeeded")

        verified = sentinel.verify_recovery(action_id, {})
        self.assertEqual(verified["verificationResult"]["status"], "passed")

        persisted_after = state_db.get_recovery_action(action_id, db_path=db_path)
        assert persisted_after is not None
        self.assertEqual(persisted_after["executionStatus"], "succeeded")
        self.assertEqual(persisted_after["verificationResult"]["canonicalStatus"], "RECOVERED")

    def test_monitoring_summary_and_dependencies(self) -> None:
        summary = sentinel.monitoring_summary()
        self.assertEqual(summary["total_services"], len(sentinel.SERVICES))
        deps = sentinel.monitoring_dependencies()
        self.assertIn("nodes", deps)
        self.assertIn("edges", deps)
        self.assertGreater(len(deps["edges"]), 0)


if __name__ == "__main__":
    unittest.main()
