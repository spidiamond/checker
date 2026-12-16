import json
import os
import sys
import urllib.request
import urllib.error
from datetime import datetime, timedelta, timezone

PLAYER_ID = os.environ.get("PLAYER_ID", "").strip()
STATE_FILE = "state.json"

SUMMARY_HOUR = 23   # send the daily summary at or after this hour, IST (23 = 11 PM)
KEEP_DAYS = 3       # how long to remember old sessions

UTC = timezone.utc
IST = timezone(timedelta(hours=5, minutes=30))

TOKEN = os.environ["RCG_TOKEN"].strip()
COOKIE = os.environ["RCG_COOKIE"].strip()
TOPIC = os.environ["NTFY_TOPIC"].strip()
DISCORD = os.environ.get("DISCORD_WEBHOOK", "").strip()
TEST = os.environ.get("TEST_NOTIFY") == "true"

NAME_KEYS = ["serverName", "server", "gameName", "game", "title", "name", "mode", "map"]


def send_ntfy(title, message, priority):
    req = urllib.request.Request(
        f"https://ntfy.sh/{TOPIC}",
        data=message.encode("utf-8"),
        headers={"Title": title, "Priority": priority},
        method="POST",
    )
    urllib.request.urlopen(req, timeout=15)


def send_discord(title, message):
    if not DISCORD:
        return
    body = json.dumps({"content": f"**{title}**\n{message}"}).encode("utf-8")
    req = urllib.request.Request(
        DISCORD,
        data=body,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "DiscordBot (friend-monitor, 1.0)",
        },
        method="POST",
    )
    urllib.request.urlopen(req, timeout=15)


def notify(title, message, priority="default"):
    try:
        send_ntfy(title, message, priority)
    except Exception as e:
        print(f"ntfy failed: {e}")
    try:
        send_discord(title, message)
    except Exception as e:
        print(f"discord failed: {e}")


def load_state():
    try:
        with open(STATE_FILE) as f:
            state = json.load(f)
    except Exception:
        state = {}
    state.setdefault("online", False)
    state.setdefault("auth_failed", False)
    state.setdefault("sessions", [])
    return state


def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)


def fetch():
    req = urllib.request.Request(
        f"https://rainbowcondogames.com/api/players/{PLAYER_ID}",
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


def parse_iso(s):
    return datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC)


def to_iso(dt):
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S")


def to_ist(iso):
    try:
        return parse_iso(iso).astimezone(IST).strftime("%d %b, %I:%M %p IST")
    except Exception:
        return iso or "unknown"


def fmt_time(dt):
    return dt.astimezone(IST).strftime("%I:%M %p").lstrip("0")


def fmt_dur(td):
    minutes = int(td.total_seconds() // 60)
    h, m = divmod(minutes, 60)
    if h and m:
        return f"{h}h {m}m"
    if h:
        return f"{h}h"
    return f"{m}m"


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


def build_summary(sessions, now):
    """Summary of the current IST day (midnight to midnight)."""
    today = now.astimezone(IST).date()
    day_start = datetime(today.year, today.month, today.day, tzinfo=IST)
    day_end = day_start + timedelta(days=1)

    lines = []
    total = timedelta()
    for s in sessions:
        start = parse_iso(s["start"])
        end = parse_iso(s["end"]) if s.get("end") else now
        a, b = max(start, day_start), min(end, day_end)
        if b <= a:
            continue
        total += b - a
        line = f"{len(lines) + 1}. {fmt_time(a)} - {fmt_time(b)} ({fmt_dur(b - a)})"
        if s.get("places"):
            line += " | " + ", ".join(s["places"][:3])
        lines.append(line)

    if not lines:
        return "Not seen online today."
    return "\n".join(lines) + f"\nTotal online: {fmt_dur(total)}"


def main():
    if not PLAYER_ID:
        print("PLAYER_ID is not set. Add it under Settings > Secrets and variables > Actions > Variables.")
        sys.exit(1)

    state = load_state()
    now = datetime.now(UTC)

    # a different player ID means a new account: start with a clean memory
    if state.get("player_id") != PLAYER_ID:
        print("Player ID changed, resetting saved state.")
        state["online"] = False
        state["sessions"] = []
        state.pop("place", None)
        state["player_id"] = PLAYER_ID

    if TEST:
        notify("Test alert", "Notifications are working.")

    try:
        data = fetch()
    except urllib.error.HTTPError as e:
        print(f"HTTP error {e.code}")
        if e.code in (401, 403) and not state.get("auth_failed"):
            notify(
                "Checker problem",
                f"The site returned error {e.code}. Your login token may have "
                "expired. Copy a fresh token/cookie and update the GitHub secrets.",
                "high",
            )
            state["auth_failed"] = True
        elif e.code == 404:
            print("404: the PLAYER_ID may be wrong, or the account was deleted.")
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

    # ---- instant alerts ----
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

    # ---- session tracking for the daily summary ----
    sessions = state["sessions"]
    open_session = sessions[-1] if sessions and sessions[-1].get("end") is None else None

    if is_online:
        if open_session is None:
            open_session = {"start": to_iso(now), "end": None, "places": []}
            sessions.append(open_session)
        if place and place not in open_session["places"]:
            open_session["places"].append(place)
    elif open_session is not None:
        end = now
        try:
            ls = parse_iso(last_seen)
            if parse_iso(open_session["start"]) <= ls <= now:
                end = ls
        except Exception:
            pass
        open_session["end"] = to_iso(end)

    if TEST:
        notify(f"{name} summary preview", build_summary(sessions, now))

    # ---- daily summary ----
    now_ist = now.astimezone(IST)
    today_key = now_ist.date().isoformat()
    if now_ist.hour >= SUMMARY_HOUR and state.get("last_summary") != today_key:
        notify(f"{name} daily summary ({now_ist.strftime('%d %b')})", build_summary(sessions, now))
        state["last_summary"] = today_key
        cutoff = now - timedelta(days=KEEP_DAYS)
        state["sessions"] = [
            s for s in sessions if s.get("end") is None or parse_iso(s["end"]) > cutoff
        ]

    state["online"] = is_online
    state["place"] = place if is_online else None
    state["auth_failed"] = False
    save_state(state)


main()
