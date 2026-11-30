import unittest

import requests

from shared.infrastructure.cloud_session import (
    CloudNotLinkedError,
    CloudRejectedError,
    CloudRequestError,
    CloudSession,
    CloudUnavailableError,
)


class FakeResponse:
    def __init__(self, status_code, body=None):
        self.status_code = status_code
        self._body = body

    def json(self):
        if self._body is None:
            raise ValueError("No JSON body")
        return self._body


class FakeHttpClient:
    def __init__(self, *responses):
        self.responses = list(responses)
        self.calls = []

    def request(self, method, url, **kwargs):
        self.calls.append((method, url, kwargs))
        response = self.responses.pop(0)

        if isinstance(response, Exception):
            raise response

        return response


class CloudSessionTestCase(unittest.TestCase):
    """Tests the authenticated session with the QualiTrack Cloud REST API.

    Validates that the API key travels in the X-API-Key header on every request,
    that rejected credentials raise CloudRejectedError, that unreachable or
    failing clouds raise CloudUnavailableError, and that other client errors are
    returned to the gateway.
    """

    def session(self, *responses):
        self.http = FakeHttpClient(*responses)

        return CloudSession(
            "https://cloud.example/",
            "EDGE-001",
            "gateway-secret",
            self.http,
        )

    def test_sends_api_key_on_every_request_without_sign_in(self):
        """The API key is sent in X-API-Key on every request, with no sign-in."""
        session = self.session(
            FakeResponse(200, []),
            FakeResponse(200, []),
        )

        path = "/api/v1/edge-gateways/EDGE-001/iot-devices"

        self.assertEqual(session.device_id, "EDGE-001")
        self.assertEqual(session.request("GET", path).status_code, 200)
        self.assertEqual(session.request("GET", path).status_code, 200)

        self.assertEqual(len(self.http.calls), 2)

        for method, url, kwargs in self.http.calls:
            self.assertEqual(
                (method, url),
                ("GET", "https://cloud.example" + path),
            )
            self.assertEqual(
                kwargs["headers"]["X-API-Key"],
                "gateway-secret",
            )
            self.assertNotIn("Authorization", kwargs["headers"])
            self.assertGreater(kwargs["timeout"], 0)

    def test_rejects_invalid_or_forbidden_gateway_credentials(self):
        """401 and 403 raise CloudRejectedError with the original status code."""
        for status, message in (
            (401, "Invalid Edge Gateway credentials"),
            (403, "Edge Gateway is not authorized"),
        ):
            with self.subTest(status=status):
                session = self.session(FakeResponse(status))

                with self.assertRaisesRegex(
                    CloudRejectedError, message
                ) as raised:
                    session.request("GET", "/api/v1/any")

                self.assertEqual(raised.exception.status_code, status)
                self.assertEqual(len(self.http.calls), 1)

    def test_tells_the_reason_the_cloud_gives_for_a_refused_gateway(self):
        """A 403 with an error body carries the reason of the cloud."""
        session = self.session(FakeResponse(403, {
            "code": "EDGE_GATEWAY_NOT_ALLOWED",
            "message": "The Edge Gateway is in MAINTENANCE status; "
                       "only operational Gateways connect",
        }))

        with self.assertRaises(CloudRejectedError) as raised:
            session.request("GET", "/api/v1/any")

        self.assertEqual(raised.exception.status_code, 403)
        self.assertIn("is not authorized", str(raised.exception))
        self.assertIn("MAINTENANCE", str(raised.exception))

    def test_reports_an_unreachable_or_failing_cloud(self):
        """Connection errors, timeouts, and 503 raise CloudUnavailableError."""
        for response in (
            requests.ConnectionError("offline"),
            requests.Timeout("slow"),
            FakeResponse(503),
        ):
            with self.subTest(response=response):
                session = self.session(response)

                with self.assertRaises(CloudUnavailableError):
                    session.request("GET", "/api/v1/any")

    def test_returns_other_client_errors_to_the_gateway(self):
        """400 and other client errors are returned, not raised."""
        session = self.session(
            FakeResponse(400, {"message": "Invalid reading"})
        )

        response = session.request(
            "POST",
            "/api/v1/any",
            json={},
        )

        self.assertEqual(response.status_code, 400)

    def test_requires_gateway_credentials(self):
        """A blank device ID or API key raises ValueError."""
        with self.assertRaisesRegex(ValueError, "device ID"):
            CloudSession(
                "https://cloud.example",
                " ",
                "gateway-secret",
            )

        with self.assertRaisesRegex(ValueError, "API key"):
            CloudSession(
                "https://cloud.example",
                "EDGE-001",
                " ",
            )

        with self.assertRaisesRegex(ValueError, "API key"):
            CloudSession("https://cloud.example", "EDGE-001", None)

        with self.assertRaisesRegex(ValueError, "device ID"):
            CloudSession("https://cloud.example").set_credentials(
                " ", "gateway-secret"
            )

    def test_an_unlinked_session_sends_nothing(self):
        http = FakeHttpClient()
        session = CloudSession("https://cloud.example", http_client=http)
        self.assertFalse(session.is_linked)
        with self.assertRaises(CloudNotLinkedError):
            session.request("GET", "/api/v1/edge-gateways/EDGE-001/iot-devices")
        with self.assertRaises(CloudNotLinkedError):
            session.device_id
        self.assertEqual(http.calls, [])
        self.assertTrue(issubclass(CloudNotLinkedError, CloudRequestError))

    def test_sets_and_clears_the_credentials(self):
        http = FakeHttpClient(FakeResponse(200, []))
        session = CloudSession("https://cloud.example", http_client=http)
        session.set_credentials(" EDGE-001 ", " gateway-secret ")
        self.assertTrue(session.is_linked)
        self.assertEqual(session.device_id, "EDGE-001")
        session.request("GET", "/x")
        self.assertEqual(http.calls[0][2]["headers"]["X-API-Key"], "gateway-secret")
        session.clear_credentials()
        self.assertFalse(session.is_linked)

    def test_with_credentials_leaves_the_session_unchanged(self):
        http = FakeHttpClient(FakeResponse(200, []))
        session = CloudSession("https://cloud.example/", http_client=http)
        candidate = session.with_credentials("EDGE-002", "other-secret")
        candidate.request("GET", "/x")
        self.assertEqual(http.calls[0][1], "https://cloud.example/x")
        self.assertEqual(http.calls[0][2]["headers"]["X-API-Key"], "other-secret")
        self.assertFalse(session.is_linked)

    def test_reports_only_the_credentials_the_cloud_rejects(self):
        rejected = []
        http = FakeHttpClient(FakeResponse(401), FakeResponse(403), FakeResponse(401))
        session = CloudSession("https://cloud.example", "EDGE-001", "gateway-secret", http_client=http)
        session.on_rejected_credentials(lambda device_id, api_key: rejected.append((device_id, api_key)))
        for _ in range(2):
            with self.assertRaises(CloudRejectedError):
                session.request("GET", "/x")
        with self.assertRaises(CloudRejectedError):
            session.with_credentials("EDGE-002", "candidate").request("GET", "/x")
        self.assertEqual(rejected, [("EDGE-001", "gateway-secret")])


if __name__ == "__main__":
    unittest.main()
