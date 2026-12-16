import json
import os
import urllib.request
import urllib.error
from datetime import datetime, timedelta

PLAYER_ID = "53d2bd2a-c8b6-4d50-a16b-3d2c17ca9f89"
URL = f"https://rainbowcondogames.com/api/players/{PLAYER_ID}"
STATE_FILE = "state.json"

TOKEN = os.environ["RCG_TOKEN"].strip()
COOKIE = os.environ["RCG_COOKIE"].strip()
TOPIC = os.environ["NTFY_TOPIC"].strip()
TEST = os.environ.get("TEST_NOTIFY") == "true"

NAME_KEYS = ["serverName", "server", "gameName", "game", "title", "name", "mode", "map"]


def notify(title, message, priority="default"):
    req = urllib.request.Request(
        f"https://ntfy.sh/{TOPIC}",
        data=message.encode("utf-8"),
        headers={"Title": title, "Priority": priority},
        method="POST",
    )
    urllib.request.urlopen(req, timeout=15)


def load_state():
    try:
        with open(STATE_FILE) as f:
            state = json.load(f)
    except Exception:
        state = {}
    state.setdefault("online", False)
    state.setdefault("auth_failed", False)
    return state


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)


def fetch():
    req = urllib.request.Request(
        URL,
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Cookie": COOKIE,
            "Accept": "*/*",
            "Referer": f"https://rainbowcondogames.com/players?id={PLAYER_ID}",
            "User-Agent": (
                "Mozilla/5.0 (Linux; Android 16; Pixel 10) AppleWebKit/537.36 "
                "(KHTML, like Gecko) Chrome/158.0.0.0 Mobile Safari/537.36"
            ),
        },
    )
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read().decode("utf-8"))


def to_ist(iso):
    try:
        dt = datetime.strptime(iso[:19], "%Y-%m-%dT%H:%M:%S") + timedelta(hours=5, minutes=30)
        return dt.strftime("%d %b, %I:%M %p IST")
    except Exception:
        return iso or "unknown"


def describe(playing):
    """Turn the 'playing' field into a short readable label (or None)."""
    if not playing:
        return None
    if isinstance(playing, str):
        return playing
    if isinstance(playing, dict):
        parts = []
        for key in NAME_KEYS:
            val = playing.get(key)
            if isinstance(val, (str, int)) and str(val) not in parts:
                parts.append(str(val))
            if len(parts) == 2:
                break
        if parts:
            return " / ".join(parts)
    return json.dumps(playing, sort_keys=True)


def main():
    state = load_state()

    if TEST:
        notify("Test alert", "Notifications are working.")

    try:
        data = fetch()
    except urllib.error.HTTPError as e:
        print(f"HTTP error {e.code}")
        if not state.get("auth_failed"):
            notify(
                "Checker problem",
                f"The site returned error {e.code}. Your login token may have "
                "expired. Copy a fresh token/cookie and update the GitHub secrets.",
                "high",
            )
            state["auth_failed"] = True
            save_state(state)
        return
    except Exception as e:
        print(f"Request failed: {e}")
        return

    player = data.get("player", {})
    presence = player.get("presence") or {}
    status = presence.get("status", "offline")
    last_seen = presence.get("lastSeen")
    name = player.get("displayName", "Player")
    playing_raw = data.get("playing")
    place = describe(playing_raw)

    print(f"status={status} lastSeen={last_seen} playing={json.dumps(playing_raw)}")

    is_online = status != "offline"
    was_online = state.get("online", False)
    known_place = "place" in state
    old_place = state.get("place")

    if is_online and not was_online:
        extra = f" Playing: {place}" if place else ""
        notify(f"{name} is online", f"Status: {status}.{extra}", "high")
    elif was_online and not is_online:
        notify(f"{name} is offline", f"Last seen: {to_ist(last_seen)}")
    elif is_online and was_online and known_place and place != old_place:
        if place and old_place:
            notify(f"{name} changed server", f"{old_place}  ->  {place}")
        elif place:
            notify(f"{name} joined a game", f"Now playing: {place}")
        else:
            notify(f"{name} left the game", f"Was in: {old_place}")

    state["online"] = is_online
    state["place"] = place if is_online else None
    state["auth_failed"] = False
    save_state(state)


main()
