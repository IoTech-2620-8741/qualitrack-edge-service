import unittest
from datetime import UTC, datetime, timedelta

from dashboard.application.errors import SignInRejected, TooManyAttempts
from dashboard.application.services import DashboardAccessService, LoginThrottle
from dashboard.domain.entities import OperatorSession
from dashboard.infrastructure.session_store import InMemorySessionStore
from shared.infrastructure.cloud_session import CloudRejectedError

CREDENTIALS = ("EDGE-001", "gateway-secret")


class FakeGatewayLinkService:
    def __init__(self, stored=None):
        self.stored = stored
        self.linked = []
        self.unlinked = 0
        self.link_error = None

    def current(self):
        return object() if self.stored else None

    def accepts(self, device_id, api_key):
        return self.stored == (device_id, api_key)

    def link(self, device_id, api_key):
        if self.link_error:
            raise self.link_error
        self.linked.append((device_id, api_key))
        self.stored = (device_id, api_key)

    def unlink(self):
        self.unlinked += 1
        self.stored = None


class DashboardAccessTestCase(unittest.TestCase):
    def setUp(self):
        self.now = [datetime(2026, 1, 1, 8, 0, tzinfo=UTC)]
        clock = lambda: self.now[0]  # noqa: E731
        self.fake = FakeGatewayLinkService()
        self.service = DashboardAccessService(
            self.fake, InMemorySessionStore(), LoginThrottle(clock=clock), clock=clock)

    def advance(self, **delta):
        self.now[0] += timedelta(**delta)

    def test_a_session_expires_after_30_idle_minutes(self):
        self.fake.stored = CREDENTIALS
        token = self.service.sign_in(*CREDENTIALS).token
        self.advance(minutes=29)
        self.assertIsNotNone(self.service.session(token))
        self.advance(minutes=31)
        self.assertIsNone(self.service.session(token))
        self.advance(minutes=1)
        self.assertIsNone(self.service.session(token))

    def test_a_session_ends_after_8_hours_even_when_used(self):
        self.fake.stored = CREDENTIALS
        token = self.service.sign_in(*CREDENTIALS).token
        for _ in range(24):
            self.advance(minutes=20)
            self.assertIsNotNone(self.service.session(token))
        self.advance(minutes=1)
        self.assertIsNone(self.service.session(token))

    def test_the_first_sign_in_links_the_edge(self):
        session = self.service.sign_in(*CREDENTIALS)
        self.assertEqual(self.fake.linked, [CREDENTIALS])
        self.assertNotEqual(session.token, session.csrf_token)
        self.assertEqual(len(session.token), 43)

    def test_signs_in_with_the_stored_credentials(self):
        self.fake.stored = CREDENTIALS
        session = self.service.sign_in(*CREDENTIALS)
        self.assertEqual(self.fake.linked, [])
        self.assertEqual(self.service.session(session.token).token, session.token)
        self.assertIsNone(self.service.session(None))
        self.service.sign_out(session.token)
        self.assertIsNone(self.service.session(session.token))

    def test_a_rejected_sign_in_counts_as_a_failure(self):
        self.fake.stored = CREDENTIALS
        for _ in range(5):
            with self.assertRaises(SignInRejected):
                self.service.sign_in("EDGE-001", "wrong")
        with self.assertRaises(TooManyAttempts):
            self.service.sign_in(*CREDENTIALS)
        self.assertEqual(self.fake.linked, [])
        self.advance(seconds=61)
        self.assertIsNotNone(self.service.sign_in(*CREDENTIALS))

    def test_a_session_ends_when_the_link_changes(self):
        self.fake.stored = CREDENTIALS
        first = self.service.sign_in(*CREDENTIALS).token
        second = self.service.sign_in(*CREDENTIALS).token
        self.fake.stored = None
        self.assertIsNone(self.service.session(first))
        self.assertIsNone(self.service.session(second))
        self.fake.stored = CREDENTIALS
        third = self.service.sign_in(*CREDENTIALS).token
        self.fake.stored = ("EDGE-001", "new-secret")
        self.assertIsNone(self.service.session(third))

    def test_unlinking_ends_every_session(self):
        self.fake.stored = CREDENTIALS
        tokens = [self.service.sign_in(*CREDENTIALS).token for _ in range(2)]
        self.service.unlink()
        self.fake.stored = CREDENTIALS  # linked again with the same credentials
        self.assertEqual(self.fake.unlinked, 1)
        self.assertEqual([self.service.session(t) for t in tokens], [None, None])

    def test_link_failures_count_for_the_throttle(self):
        self.fake.link_error = CloudRejectedError("rejected", 401)
        for _ in range(5):
            with self.assertRaises(CloudRejectedError):
                self.service.sign_in(*CREDENTIALS)
        with self.assertRaises(TooManyAttempts):
            self.service.sign_in(*CREDENTIALS)


class InMemorySessionStoreTestCase(unittest.TestCase):
    def test_saving_a_removed_session_does_not_bring_it_back(self):
        store = InMemorySessionStore()
        session = OperatorSession.start(CREDENTIALS, datetime(2026, 1, 1, tzinfo=UTC))
        store.add(session)
        store.remove(session.token)
        store.save(session)
        self.assertIsNone(store.find(session.token))


if __name__ == "__main__":
    unittest.main()
