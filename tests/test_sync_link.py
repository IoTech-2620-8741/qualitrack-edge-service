import unittest
from datetime import UTC, datetime

from app import create_app
from sync.domain.entities import GatewayLink
from sync.infrastructure.models import GatewayLink as GatewayLinkModel
from sync.infrastructure.repositories import GatewayLinkRepository as SyncGatewayLinkRepository

NOW = datetime(2026, 11, 29, 12, 0, tzinfo=UTC)


class GatewayLinkTestCase(unittest.TestCase):
    """Tests the link of the Edge with its Gateway."""

    def test_a_link_accepts_only_its_own_credentials(self):
        link = GatewayLink("EDGE-001", "gateway-secret", NOW)
        self.assertTrue(link.accepts("EDGE-001", "gateway-secret"))
        self.assertFalse(link.accepts("EDGE-001", "other"))
        self.assertFalse(link.accepts("EDGE-002", "gateway-secret"))
        self.assertFalse(link.accepts("EDGE-001", "clé"))

    def test_a_link_needs_its_device_id_and_api_key(self):
        for device_id, api_key in (("", "k"), ("E" * 51, "k"), ("EDGE-001", ""), ("EDGE-001", "k" * 257)):
            with self.subTest(device_id=device_id[:5], api_key=api_key[:5]), self.assertRaises(ValueError):
                GatewayLink(device_id, api_key, NOW)

    def test_the_api_key_stays_out_of_the_repr(self):
        self.assertNotIn("gateway-secret", repr(GatewayLink("EDGE-001", "gateway-secret", NOW)))


class GatewayLinkRepositoryTestCase(unittest.TestCase):
    """Tests the persistence of the single link of the Edge."""

    @classmethod
    def setUpClass(cls):
        create_app()

    def setUp(self):
        GatewayLinkModel.delete().execute()
        self.repository = SyncGatewayLinkRepository()

    def tearDown(self):
        GatewayLinkModel.delete().execute()

    def test_keeps_a_single_link(self):
        self.repository.save(GatewayLink("EDGE-001", "a", NOW))
        self.repository.save(GatewayLink("EDGE-002", "b", NOW))
        self.assertEqual(self.repository.find(), GatewayLink("EDGE-002", "b", NOW))
        self.assertEqual(GatewayLinkModel.select().count(), 1)

    def test_forgets_the_link(self):
        self.repository.save(GatewayLink("EDGE-001", "a", NOW))
        self.repository.delete()
        self.assertIsNone(self.repository.find())
