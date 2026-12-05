import json
import os
import re
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from app import create_app
from iam.infrastructure.models import Device as DeviceModel
from sync.infrastructure.models import GatewayLink as GatewayLinkModel

BASE_URL = "https://localhost:8000"
_REGISTRY = "/api/v1/edge-gateways/EDGE-001/iot-devices"


class FakeGatewayCloud(BaseHTTPRequestHandler):
    """Answers the device registry of Edge Gateway EDGE-001 as the cloud does."""

    valid_keys = {"gateway-secret"}

    def do_GET(self):
        if self.path != _REGISTRY:
            return self._answer(403, {"message": "Gateway is not authorized for this environment"})
        if self.headers.get("X-API-Key") not in self.valid_keys:
            return self._answer(401, {"message": "Invalid Edge Gateway credentials"})
        self._answer(200, [{
            "id": 22, "laboratoryId": 1, "environmentId": 3, "sensorExternalId": "ENV-002",
            "deviceType": "ENVIRONMENTAL_DEVICE", "status": "OPERATIONAL",
        }])

    def _answer(self, status, body):
        payload = json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def log_message(self, *_arguments):
        pass


def build_app(cloud_url):
    env = {"CLOUD_SYNC_ENABLED": "true", "CLOUD_API_URL": cloud_url, "CLOUD_SYNC_INTERVAL_SECONDS": "60"}
    with patch.dict(os.environ, env):
        return create_app()


class DashboardWebTestCase(unittest.TestCase):
    """Tests the dashboard pages that link the Edge, sign in and out, and show its status."""

    @classmethod
    def setUpClass(cls):
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), FakeGatewayCloud)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.cloud_url = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def setUp(self):
        GatewayLinkModel.delete().execute()
        DeviceModel.delete().where(DeviceModel.device_id == "ENV-002").execute()
        FakeGatewayCloud.valid_keys = {"gateway-secret"}
        self.app = build_app(self.cloud_url)
        self.client = self.app.test_client()

    def tearDown(self):
        GatewayLinkModel.delete().execute()
        DeviceModel.delete().where(DeviceModel.device_id == "ENV-002").execute()

    def get(self, path, client=None):
        return (client or self.client).get(path, base_url=BASE_URL)

    def post(self, path, data, client=None):
        return (client or self.client).post(path, data=data, base_url=BASE_URL, headers={"Origin": BASE_URL})

    def link(self, api_key="gateway-secret"):
        return self.post("/dashboard/sign-in", {"device_id": "EDGE-001", "api_key": api_key})

    def csrf_token(self):
        page = self.get("/dashboard/")
        return re.search(rb'name="csrf_token" value="([^"]+)"', page.data).group(1).decode()

    def sign_out(self):
        return self.post("/dashboard/sign-out", {"csrf_token": self.csrf_token()})

    def linked(self):
        return self.app.extensions["edge_health_check"].report().cloud_sync.linked

    def test_first_visit_asks_to_link_the_edge(self):
        response = self.get("/dashboard/")
        self.assertEqual(response.status_code, 303)
        self.assertTrue(response.headers["Location"].endswith("/dashboard/sign-in"))

        page = self.get("/dashboard/sign-in")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Link this Edge", page.data)
        self.assertIn(b'name="device_id"', page.data)
        self.assertIn(b'name="api_key"', page.data)

    def test_links_the_edge_and_signs_in(self):
        response = self.post("/dashboard/sign-in", {"device_id": "EDGE-001", "api_key": " gateway-secret\n"})
        self.assertEqual(response.status_code, 303)
        cookie = response.headers["Set-Cookie"]
        for flag in ("Secure", "HttpOnly", "SameSite=Strict", "Path=/dashboard"):
            self.assertIn(flag, cookie)

        page = self.get("/dashboard/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"EDGE-001", page.data)
        self.assertIn(b"<dt>MQTT broker</dt>\n  <dd>Disabled</dd>", page.data.replace(b"\r\n", b"\n"))
        self.assertNotIn(b"gateway-secret", page.data)
        self.assertTrue(self.linked())

    def test_in_development_a_plain_http_sign_in_gets_a_cookie_without_secure(self):
        """Browsers drop a Secure cookie over HTTP, so in development it is Secure only over HTTPS."""
        url = "http://192.168.1.50:8000"
        response = self.client.post("/dashboard/sign-in", data={"device_id": "EDGE-001", "api_key": "gateway-secret"},
                                    base_url=url, headers={"Origin": url})
        self.assertEqual(response.status_code, 303)
        cookie = response.headers["Set-Cookie"]
        self.assertNotIn("Secure", cookie)
        for flag in ("HttpOnly", "SameSite=Strict", "Path=/dashboard"):
            self.assertIn(flag, cookie)
        self.assertEqual(self.client.get("/dashboard/", base_url=url).status_code, 200)

    def test_keeps_nothing_when_the_cloud_refuses_the_link(self):
        response = self.link("wrong-secret")
        self.assertEqual(response.status_code, 401)
        self.assertIn(b"The cloud refused this DEVICE ID and API KEY.", response.data)
        self.assertEqual(GatewayLinkModel.select().count(), 0)
        self.assertNotIn("Set-Cookie", response.headers)
        self.assertNotIn(b"wrong-secret", response.data)

    def test_keeps_nothing_while_the_cloud_is_unreachable(self):
        client = build_app("http://127.0.0.1:1").test_client()
        response = self.post("/dashboard/sign-in", {"device_id": "EDGE-001", "api_key": "gateway-secret"}, client)
        self.assertEqual(response.status_code, 503)
        self.assertIn(b"The cloud cannot be reached. Nothing was saved; try again.", response.data)
        self.assertEqual(GatewayLinkModel.select().count(), 0)
        self.assertNotIn("Set-Cookie", response.headers)

    def test_signs_in_again_with_the_stored_credentials(self):
        self.link()
        self.assertEqual(self.sign_out().status_code, 303)

        page = self.get("/dashboard/sign-in")
        self.assertIn(b"Sign in", page.data)
        self.assertNotIn(b"Link this Edge", page.data)
        self.assertEqual(self.link().status_code, 303)
        response = self.link("wrong-secret")
        self.assertEqual(response.status_code, 401)
        self.assertIn(b"Invalid DEVICE ID or API KEY.", response.data)

    def test_a_rejected_key_signs_everyone_out(self):
        self.link()
        FakeGatewayCloud.valid_keys = {"new-secret"}

        with self.assertLogs(level="WARNING"):
            self.app.extensions["cloud_sync_scheduler"].run_once()

        self.assertEqual(self.app.extensions["cloud_sync_scheduler"].last_cycle.failed_tasks, ("device registry",))
        self.assertEqual(GatewayLinkModel.select().count(), 0)
        self.assertFalse(self.linked())
        response = self.get("/dashboard/")
        self.assertEqual(response.status_code, 303)
        self.assertTrue(response.headers["Location"].endswith("/dashboard/sign-in"))
        page = self.get("/dashboard/sign-in")
        self.assertIn(b"Link this Edge", page.data)
        self.assertIn(b"The cloud rejected the API KEY of this Edge", page.data)

        response = self.link("new-secret")
        self.assertEqual(response.status_code, 303)
        self.assertTrue(response.headers["Location"].endswith("/dashboard/"))
        self.assertTrue(self.linked())
        self.assertIsNone(self.app.extensions["gateway_link_service"].rejected_at)

    def test_refuses_posts_from_another_site(self):
        data = {"device_id": "EDGE-001", "api_key": "gateway-secret"}
        response = self.client.post("/dashboard/sign-in", data=data, base_url=BASE_URL,
                                    headers={"Origin": "https://evil.example"})
        self.assertEqual(response.status_code, 403)
        response = self.client.post("/dashboard/sign-in", data=data, base_url=BASE_URL)
        self.assertEqual(response.status_code, 403)
        self.assertEqual(GatewayLinkModel.select().count(), 0)

    def test_refuses_a_post_without_the_csrf_token(self):
        self.link()
        response = self.post("/dashboard/sign-out", {})
        self.assertEqual(response.status_code, 403)
        self.assertIn(b"The form expired. Reload the page and try again.", response.data)
        self.assertEqual(self.sign_out().status_code, 303)

    def test_serves_the_dashboard_only_on_its_port(self):
        self.assertEqual(self.client.get("/dashboard/", base_url="http://localhost:5000").status_code, 404)
        response = self.client.get("/dashboard/", base_url="http://localhost:5000", headers={"Host": "localhost:8000"})
        self.assertEqual(response.status_code, 404)

    def test_node_routes_ignore_the_dashboard_guards(self):
        self.link()
        token = self.client.get_cookie("qualitrack_edge_session", path="/dashboard").value
        # By hand: the jar of the test client sends no cookie outside Path=/dashboard.
        response = self.app.test_client(use_cookies=False).post(
            "/api/v1/auth/sign-in", base_url="http://localhost:5000", json={"device_id": "ENV-001"},
            headers={"X-API-Key": "test-only-key", "Origin": "https://evil.example",
                     "Cookie": f"qualitrack_edge_session={token}"},
        )
        self.assertEqual(response.status_code, 200)

    def test_sends_the_security_headers(self):
        response = self.get("/dashboard/sign-in")
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn("frame-ancestors 'none'", response.headers["Content-Security-Policy"])
        self.assertEqual(response.headers["X-Content-Type-Options"], "nosniff")
        # Not no-referrer: under it browsers send Origin: null and the Origin guard refuses every form.
        self.assertEqual(response.headers["Referrer-Policy"], "same-origin")

    def test_says_when_the_synchronization_is_disabled(self):
        response = create_app().test_client().get("/dashboard/", base_url=BASE_URL)
        self.assertEqual(response.status_code, 200)
        self.assertIn(b"CLOUD_SYNC_ENABLED=false", response.data)

    def test_throttles_failed_sign_ins(self):
        self.link()
        self.sign_out()
        for _ in range(5):
            self.assertEqual(self.link("wrong-secret").status_code, 401)
        response = self.link("wrong-secret")
        self.assertEqual(response.status_code, 429)
        self.assertIn(b"Too many failed attempts. Wait a minute and try again.", response.data)

    def register(self, device_id="ENV-002", device_type="ENVIRONMENTAL_DEVICE"):
        return self.post("/dashboard/nodes", {"device_id": device_id, "device_type": device_type,
                                              "csrf_token": self.csrf_token()})

    def test_lists_the_nodes_the_cloud_assigns(self):
        self.link()
        page = self.get("/dashboard/")
        self.assertIn(b"ENV-002", page.data)
        self.assertIn(b'action="/dashboard/nodes"', page.data)
        self.assertIn(b"Registered in this Edge but not in the cloud:", page.data)
        self.assertIn(b"ENV-001", page.data)

    def test_registers_a_node_and_shows_its_key_once(self):
        self.link()
        response = self.register()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["Cache-Control"], "no-store")
        self.assertIn(b"Write this API key to the firmware of ENV-002 now: it is shown only once.", response.data)
        api_key = re.search(rb"<code>([^<]+)</code>", response.data).group(1)
        self.assertEqual(len(api_key), 43)

        sign_in = self.app.test_client().post(
            "/api/v1/auth/sign-in", base_url="http://localhost:5000", json={"device_id": "ENV-002"},
            headers={"X-API-Key": api_key.decode()})
        self.assertEqual(sign_in.status_code, 200)
        page = self.get("/dashboard/")
        self.assertNotIn(b'name="device_id" value="ENV-002"', page.data)
        self.assertNotIn(api_key, page.data)

    def test_refuses_a_node_the_cloud_does_not_assign(self):
        self.link()
        response = self.register("ENV-999")
        self.assertEqual(response.status_code, 403)
        self.assertIn(b"The cloud does not assign this node to this Edge Gateway, or it is not operational.",
                      response.data)
        self.assertNotIn("ENV-999", [d.device_id for d in
                                     self.app.extensions["iam_authentication_service"].list_devices()])
        # The type must be the one the cloud gives the node, like the identifier.
        self.assertEqual(self.register(device_type="OTHER").status_code, 403)

    def test_refuses_a_second_registration(self):
        self.link()
        self.assertEqual(self.register().status_code, 200)
        response = self.register()
        self.assertEqual(response.status_code, 409)
        self.assertIn(b"This node is already registered in this Edge.", response.data)

    def test_unlinks_after_confirmation(self):
        self.link()
        token = self.csrf_token()
        response = self.post("/dashboard/unlink", {"confirm_device_id": "EDGE-999", "csrf_token": token})
        self.assertEqual(response.status_code, 400)
        self.assertIn(b"Type the DEVICE ID of the Edge Gateway to unlink it.", response.data)
        self.assertTrue(self.linked())

        response = self.post("/dashboard/unlink", {"confirm_device_id": " EDGE-001 ", "csrf_token": token})
        self.assertEqual(response.status_code, 303)
        self.assertTrue(response.headers["Location"].endswith("/dashboard/sign-in"))
        self.assertIn("Expires=Thu, 01 Jan 1970", response.headers["Set-Cookie"])
        self.assertEqual(GatewayLinkModel.select().count(), 0)
        page = self.get("/dashboard/sign-in")
        self.assertIn(b"Link this Edge", page.data)
        self.assertNotIn(b"The cloud rejected the API KEY", page.data)
        self.assertFalse(self.linked())
        sign_in = self.app.test_client().post(
            "/api/v1/auth/sign-in", base_url="http://localhost:5000", json={"device_id": "ENV-001"},
            headers={"X-API-Key": "test-only-key"})
        self.assertEqual(sign_in.status_code, 200)

    def test_registration_requires_a_signed_in_operator(self):
        response = self.post("/dashboard/nodes", {"device_id": "ENV-002", "device_type": "ENVIRONMENTAL_DEVICE"})
        self.assertEqual(response.status_code, 303)
        self.assertTrue(response.headers["Location"].endswith("/dashboard/sign-in"))


if __name__ == "__main__":
    unittest.main()
