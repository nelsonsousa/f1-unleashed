import unittest
from unittest import mock

from fastapi.testclient import TestClient

from app.main import app
import app.routers.auth as auth_router
from app.services.auth_service import AuthStatus


class AuthStatusEndpoint(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_status_returns_authenticated_details(self):
        status = AuthStatus(
            is_authenticated=True,
            subscription_status="active",
            subscribed_product="F1TV Pro",
            expires_at="2026-08-01T00:00:00Z",
            expires_in_hours=120.0,
            expires_in_days=5.0,
            expiring_soon=False,
        )
        with mock.patch.object(auth_router.auth_service, "get_status", return_value=status):
            r = self.client.get("/api/v1/auth/status")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["is_authenticated"])
        self.assertEqual(body["subscription_status"], "active")
        self.assertEqual(body["expires_in_hours"], 120.0)

    def test_status_reports_not_authenticated(self):
        status = AuthStatus(is_authenticated=False, error="No authentication token found. Please log in.")
        with mock.patch.object(auth_router.auth_service, "get_status", return_value=status):
            r = self.client.get("/api/v1/auth/status")
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertFalse(body["is_authenticated"])
        self.assertIn("log in", body["error"])


class MiscAuthEndpoints(unittest.TestCase):
    def setUp(self):
        self.client = TestClient(app)

    def test_logout_success(self):
        with mock.patch.object(auth_router.auth_service, "logout",
                                return_value={"success": True, "message": "Logged out successfully"}):
            r = self.client.post("/api/v1/auth/logout")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["success"])


if __name__ == "__main__":
    unittest.main()
