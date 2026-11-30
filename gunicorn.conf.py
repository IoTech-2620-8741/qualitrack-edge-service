"""Gunicorn settings of the QualiTrack Edge Service on the local station.

One worker process, because SQLite and the background cloud synchronization
expect a single process; its threads serve the nodes concurrently. Logs go to
the standard streams, where Docker collects them.
"""
import os

PORT = os.environ.get("PORT", "5000")
DASHBOARD_PORT = os.environ.get("DASHBOARD_PORT", "8000")
# 5000 serves the nodes over HTTP; 8000 serves the dashboard behind Caddy (ADR-0021).
# In development both can be the same port, hence the de-duplication.
bind = list(dict.fromkeys([f"0.0.0.0:{PORT}", f"0.0.0.0:{DASHBOARD_PORT}"]))
workers = 1
threads = int(os.environ.get("GUNICORN_THREADS", "4"))
timeout = 30
accesslog = "-"
errorlog = "-"
loglevel = "info"
