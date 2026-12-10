"""
Phone notifications through ntfy (https://ntfy.sh), a free push service.

The person installs the free ntfy app on their phone and subscribes to a private
"topic" name that the app made up for them (eight random digits, so it works like a
PIN but is easy to type). On Android, scanning a QR code subscribes in one step. The bot posts short messages to that topic. Nothing else is needed:
no account, no phone number, no email password.

Messages pass through ntfy.sh's servers, so they hold only what the person needs:
the ticker, what happened, and the amounts.
"""
from __future__ import annotations

import re
import secrets

from brokers_common import http

SERVER = "https://ntfy.sh"
PRIORITY = {"approvals": 5, "problems": 4, "trades": 3, "practice": 2, "daily": 2}
TAGS = {"practice": ["chart_with_upwards_trend"], "approvals": ["warning"], "problems": ["rotating_light"], "trades": ["chart_with_upwards_trend"], "daily": ["memo"]}


def new_topic() -> str:
    """A short private name that is easy to type, e.g. stocks-4827-1953.
    Eight random digits is 100 million possibilities, enough that nobody stumbles on it."""
    return "stocks-%04d-%04d" % (secrets.randbelow(10000), secrets.randbelow(10000))


def clean_topic(name) -> str:
    """Checks a name the person picked: 4-64 letters, numbers, dashes or underscores."""
    name = str(name or "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{4,64}", name):
        raise ValueError("Use 4 to 64 letters, numbers, dashes or underscores, with no spaces.")
    return name


def app_link(topic: str) -> str:
    """Opens the ntfy app and subscribes in one tap (Android). Shown as a QR code."""
    return f"ntfy://{SERVER.split('//', 1)[1]}/{topic}?display=Auto%20Stock%20Bot"


def subscribe_link(topic: str) -> str:
    return f"{SERVER}/{topic}"


def send(topic: str, title: str, message: str, group: str = "trades", server: str = SERVER):
    """Posts one notification. Raises BrokerError if ntfy can't be reached."""
    if not topic:
        raise ValueError("No notification topic set up yet.")
    body = {"topic": topic, "title": title[:120], "message": message[:1500],
            "priority": PRIORITY.get(group, 3), "tags": TAGS.get(group, [])}
    return http("POST", server.rstrip("/") + "/", body=body, broker="ntfy", timeout=20)
