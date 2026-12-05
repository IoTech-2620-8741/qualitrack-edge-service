"""WSGI entry point of the QualiTrack Edge Service for production servers.

Gunicorn imports this module in its worker process (report 4.1.3.4): it
creates the application and starts the background cloud synchronization and
the reception of the telemetry through the MQTT broker in that process. Typical usage::

    gunicorn --config gunicorn.conf.py wsgi:app
"""
import logging

from app import app, start_cloud_sync, start_mqtt_consumer

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
start_cloud_sync(app)
start_mqtt_consumer(app)
