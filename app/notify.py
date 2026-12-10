"""
Phone notifications through ntfy (https://ntfy.sh), a free push service.

The person installs the free ntfy app on their phone and subscribes to a private
"topic" name that the app made up for them (long and random, so it works like a
password). The bot posts short messages to that topic. Nothing else is needed:
no account, no phone number, no email password.

Messages pass through ntfy.sh's servers, so they hold only what the person needs:
the ticker, what happened, and the amounts.
"""
from __future__ import annotations

import secrets

from brokers_common import http

SERVER = "https://ntfy.sh"
PRIORITY = {"approvals": 5, "problems": 4, "trades": 3, "daily": 2}
TAGS = {"approvals": ["warning"], "problems": ["rotating_light"], "trades": ["chart_with_upwards_trend"], "daily": ["memo"]}


def new_topic() -> str:
    """A private topic name, hard to guess (e.g. autostockbot-k3j9x2p8q1m4w7z5)."""
    return "autostockbot-" + "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(16))


def subscribe_link(topic: str) -> str:
    return f"{SERVER}/{topic}"


def send(topic: str, title: str, message: str, group: str = "trades", server: str = SERVER):
    """Posts one notification. Raises BrokerError if ntfy can't be reached."""
    if not topic:
        raise ValueError("No notification topic set up yet.")
    body = {"topic": topic, "title": title[:120], "message": message[:1500],
            "priority": PRIORITY.get(group, 3), "tags": TAGS.get(group, [])}
    return http("POST", server.rstrip("/") + "/", body=body, broker="ntfy", timeout=20)
