"""
Gunicorn configuration for Alterline.

Key zero-downtime deployment features
--------------------------------------
When Fly.io (or any orchestrator) sends SIGTERM to the old machine during a
rolling deploy, the ``post_worker_init`` hook wraps gunicorn's own SIGTERM
handler so that it:

1. Sets ``app._draining = True`` – the health endpoint immediately starts
   returning HTTP 503, which tells the load-balancer to stop routing new
   traffic to this instance.
2. Also returns 503 for new ``/api/users/connect`` requests so clients
   naturally reconnect to the freshly-deployed instance.
3. Sends a ``server_restarting`` data message to all active LiveKit rooms
   so connected clients can display a reconnect prompt.
4. Calls the original gunicorn handler so that the worker stops accepting
   new HTTP connections (gunicorn's normal graceful stop).

Meanwhile, the bridge-agent threads are **non-daemon** (see bridge_agent.py),
so the worker process stays alive until all active sessions finish on their
own.  Gunicorn waits up to ``graceful_timeout`` seconds before sending
SIGKILL to the worker, giving long-running sessions a chance to complete.
Set ``DRAIN_TIMEOUT_SECONDS`` (default 285 s) to tune this window.
Note: fly.toml ``kill_timeout`` is capped at 300 s by Fly.io, so
``DRAIN_TIMEOUT_SECONDS`` must not exceed 285 s (300 s − 15 s buffer).
"""
import os
import sys
import signal
import logging

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Server socket / worker configuration
# ---------------------------------------------------------------------------
bind = f"0.0.0.0:{os.environ.get('PORT', '4001')}"
workers = int(os.environ.get('GUNICORN_WORKERS', '1'))
threads = int(os.environ.get('GUNICORN_THREADS', '8'))
worker_class = 'gthread'

# How long (seconds) a worker may run after receiving a graceful-stop signal
# before gunicorn sends SIGKILL.  Must be <= fly.toml kill_timeout (300 s max).
# Fly.io caps kill_timeout at 300 s, so keep this at most 285 s (300 s − 15 s buffer).
graceful_timeout = int(os.environ.get('DRAIN_TIMEOUT_SECONDS', '285'))

# Regular request timeout (seconds)
timeout = 120
keepalive = 5


# ---------------------------------------------------------------------------
# Graceful-shutdown hook
# ---------------------------------------------------------------------------
def post_worker_init(worker):
    """Wrap gunicorn's SIGTERM handler to activate drain mode first."""
    original_sigterm = signal.getsignal(signal.SIGTERM)

    def _drain_then_stop(signum, frame):
        # 1. Tell the Flask app to start refusing new connections.
        #    Use sys.modules to access the already-loaded module safely.
        flask_app = sys.modules.get('app')
        if flask_app is not None:
            flask_app._draining = True
            logger.info(
                "Graceful shutdown: drain mode activated "
                "(health → 503, new connections refused)"
            )
        else:
            logger.warning("Could not find app module to set drain flag")

        # 2. Notify all active rooms that the server is restarting so clients
        #    can display a reconnect prompt before the connection drops.
        bridge_agent = sys.modules.get('agents.bridge_agent')
        if bridge_agent is not None:
            try:
                bridge_agent.notify_all_rooms_deployment()
            except Exception as e:
                logger.warning(f"Deployment notify failed: {e}")
        else:
            logger.warning("Could not find bridge_agent module to send deployment notification")

        # 3. Hand off to gunicorn's original handler so it stops the worker
        #    loop and finishes in-flight HTTP requests.
        if callable(original_sigterm):
            original_sigterm(signum, frame)

    signal.signal(signal.SIGTERM, _drain_then_stop)
