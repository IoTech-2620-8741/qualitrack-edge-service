import os
import unittest
from datetime import UTC, datetime
from unittest.mock import patch

from app import create_app
from shared.infrastructure.cloud_session import CloudRejectedError, CloudSession, CloudUnavailableError
from sync.application.errors import (
    CloudSynchronizationDisabled,
    GatewayAlreadyLinked,
    GatewayNotLinked,
)
from sync.application.services import GatewayLinkApplicationService
from sync.domain.enums import DeviceStatus
from sync.domain.entities import GatewayLink, MonitoredDevice
from sync.infrastructure.cloud_credential_gateway import CloudCredentialGateway
from sync.infrastructure.models import GatewayLink as GatewayLinkModel
from sync.infrastructure.repositories import GatewayLinkRepository as SyncGatewayLinkRepository
from tests.test_cloud_session import FakeHttpClient, FakeResponse
from tracking.domain.enums import DeviceType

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


DEVICE = MonitoredDevice("NODE-1", DeviceType.ENVIRONMENTAL_DEVICE, 7, 2, 15, DeviceStatus.OPERATIONAL, NOW)


class FakeCredentialGateway:
    def __init__(self, valid, unavailable=False):
        self.valid = valid
        self.unavailable = unavailable
        self.verified = []
        self.activated = []
        self.deactivated = 0

    def verify(self, device_id, api_key):
        self.verified.append((device_id, api_key))
        if self.unavailable:
            raise CloudUnavailableError("down")
        if (device_id, api_key) not in self.valid:
            raise CloudRejectedError("rejected", 401)
        return [DEVICE]

    def activate(self, device_id, api_key):
        self.activated.append((device_id, api_key))

    def deactivate(self):
        self.deactivated += 1


class FakeLinkRepository:
    def __init__(self, link=None):
        self.link = link

    def find(self):
        return self.link

    def save(self, link):
        self.link = link

    def delete(self):
        self.link = None


class FakeMonitoredDevices:
    def __init__(self):
        self.devices = []

    def replace_all(self, devices):
        self.devices = devices


class GatewayLinkServiceTestCase(unittest.TestCase):
    """Tests link, accept, unlink and drop of the link of the Edge."""

    def build(self, link=None, **gateway_options):
        self.gateway = FakeCredentialGateway({("EDGE-001", "gateway-secret"), ("EDGE-001", "new-secret")},
                                             **gateway_options)
        self.repository = FakeLinkRepository(link)
        self.monitored = FakeMonitoredDevices()
        self.service = GatewayLinkApplicationService(self.gateway, self.repository, self.monitored, lambda: NOW)
        return self.service

    def linked(self, api_key="gateway-secret"):
        return self.build(GatewayLink("EDGE-001", api_key, NOW))

    def test_links_with_credentials_the_cloud_accepts(self):
        link = self.build().link("EDGE-001", "gateway-secret")
        self.assertEqual(link, GatewayLink("EDGE-001", "gateway-secret", NOW))
        self.assertEqual(self.repository.find(), link)
        self.assertEqual(self.gateway.activated, [("EDGE-001", "gateway-secret")])
        self.assertEqual(self.monitored.devices, [DEVICE])

    def test_refuses_credentials_the_cloud_rejects_and_keeps_nothing(self):
        with self.assertRaises(CloudRejectedError):
            self.build().link("EDGE-001", "wrong")
        self.assertIsNone(self.repository.find())
        self.assertEqual(self.gateway.activated, [])

    def test_refuses_to_link_while_the_cloud_is_unreachable(self):
        with self.assertRaises(CloudUnavailableError):
            self.build(unavailable=True).link("EDGE-001", "gateway-secret")
        self.assertIsNone(self.repository.find())

    def test_refuses_a_second_link(self):
        with self.assertRaises(GatewayAlreadyLinked):
            self.linked().link("EDGE-001", "new-secret")
        self.assertEqual(self.gateway.verified, [])

    def test_cannot_link_while_the_synchronization_is_disabled(self):
        service = GatewayLinkApplicationService(None, FakeLinkRepository(), FakeMonitoredDevices())
        self.assertFalse(service.enabled)
        with self.assertRaises(CloudSynchronizationDisabled):
            service.link("EDGE-001", "gateway-secret")

    def test_accepts_the_stored_credentials_offline(self):
        service = self.build(GatewayLink("EDGE-001", "gateway-secret", NOW), unavailable=True)
        self.assertTrue(service.accepts("EDGE-001", "gateway-secret"))
        self.assertEqual(self.gateway.verified, [])

    def test_rejects_another_device_id_or_a_new_key_without_asking_the_cloud(self):
        service = self.linked()
        self.assertFalse(service.accepts("EDGE-002", "gateway-secret"))
        self.assertFalse(service.accepts("EDGE-001", "new-secret"))
        self.assertEqual(self.gateway.verified, [])
        self.assertFalse(self.build().accepts("EDGE-001", "gateway-secret"))

    def test_unlinks_and_deactivates(self):
        service = self.linked()
        service.unlink()
        self.assertIsNone(self.repository.find())
        self.assertEqual(self.gateway.deactivated, 1)
        with self.assertRaises(GatewayNotLinked):
            service.unlink()

    def test_restores_the_stored_link_on_start(self):
        self.linked().restore()
        self.assertEqual(self.gateway.activated, [("EDGE-001", "gateway-secret")])

    def test_drops_the_link_the_cloud_rejects(self):
        service = self.linked()
        with self.assertLogs("sync.application.services", "WARNING"):
            self.assertTrue(service.drop_rejected_link("EDGE-001", "gateway-secret"))
        self.assertIsNone(self.repository.find())
        self.assertEqual(self.gateway.deactivated, 1)
        self.assertEqual(service.rejected_at, NOW)
        service.link("EDGE-001", "new-secret")
        self.assertIsNone(service.rejected_at)

    def test_keeps_a_link_that_changed_meanwhile(self):
        service = self.linked("new-secret")
        self.assertFalse(service.drop_rejected_link("EDGE-001", "old-secret"))
        self.assertEqual(self.repository.find().api_key, "new-secret")
        self.assertEqual(self.gateway.deactivated, 0)
        self.assertIsNone(service.rejected_at)

    def test_stops_sending_a_key_whose_link_another_process_dropped(self):
        service = self.build()
        service.link("EDGE-001", "gateway-secret")
        self.repository.delete()
        self.assertFalse(service.drop_rejected_link("EDGE-001", "gateway-secret"))
        self.assertEqual(self.gateway.deactivated, 1)
        self.assertIsNone(service.rejected_at)


class CloudCredentialGatewayTestCase(unittest.TestCase):
    def test_verifies_with_the_candidate_credentials_only(self):
        http = FakeHttpClient(FakeResponse(200, []))
        session = CloudSession("https://cloud.example", http_client=http)
        self.assertEqual(CloudCredentialGateway(session).verify("EDGE-001", "candidate"), [])
        method, url, kwargs = http.calls[0]
        self.assertEqual(url, "https://cloud.example/api/v1/edge-gateways/EDGE-001/iot-devices")
        self.assertEqual(kwargs["headers"]["X-API-Key"], "candidate")
        self.assertFalse(session.is_linked)


class RestoreLinkOnStartTestCase(unittest.TestCase):
    def setUp(self):
        GatewayLinkModel.delete().execute()

    def tearDown(self):
        GatewayLinkModel.delete().execute()

    def test_an_enabled_edge_restores_its_link_on_restart(self):
        env = {"CLOUD_SYNC_ENABLED": "true", "CLOUD_API_URL": "http://127.0.0.1:1",
               "CLOUD_SYNC_INTERVAL_SECONDS": "60"}
        with patch.dict(os.environ, env):
            create_app()  # creates the schema
            SyncGatewayLinkRepository().save(GatewayLink("EDGE-001", "gateway-secret", NOW))
            app = create_app()
        self.assertTrue(app.extensions["edge_health_check"].report().cloud_sync.linked)
