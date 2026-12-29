"""Queue and role identifiers shared by Dashen season and rank-history APIs."""

ROLE_LABELS = {"tank": "重装", "dps": "输出", "healer": "支援"}
# Rank cards display open queue alongside the three hero roles.
ROLE_ICON_FILENAMES = {
    "tank": "tank.png",
    "dps": "dps.png",
    "healer": "healer.png",
    "open": "open.png",  # Flex glyph from res/stat_icons/icons.zip (v7CB.png)
}
QUEUE_LABELS = {"preset": "预设职责", "open": "开放职责", "stadium": "角斗领域", "unknown": "竞技排位"}
ROLE_GUIDS = {
    972777519512029264: "tank",
    972777519512029262: "dps",
    972777519512029265: "healer",
}
RANKED_QUEUE_GUIDS = {
    445856363109679818: "open",  # Season 18 report
    445856363109679821: "preset",  # Season 20 report
    445856363109679822: "open",  # Season 20 report
    445856363109679825: "stadium",  # Season 16 report
    445856363109679850: "stadium",  # Season 18 report
    445856363109679852: "stadium",  # Season 20 report
    445856363109679912: "preset",
    445856363109679913: "open",
}
ROLE_ALIASES = {label: role for role, label in ROLE_LABELS.items()}
ROLE_ALIASES.update({"damage": "dps", "support": "healer", "坦克": "tank"})
QUEUE_MODES = {
    "sportpreset": "preset", "preset": "preset", "预设职责": "preset",
    "sportopen": "open", "open": "open", "开放职责": "open",
    "sportfight": "stadium", "stadium": "stadium", "角斗领域": "stadium",
}
RANK_QUEUE_ORDER = (
    "preset:tank", "preset:dps", "preset:healer", "open:overall",
    "stadium:tank", "stadium:dps", "stadium:healer",
)


def queue_mode(value):
    return QUEUE_MODES.get(str(value or "").strip().casefold())


def ranked_queue_guid(value):
    raw = str(value or "").strip().casefold()
    try:
        return RANKED_QUEUE_GUIDS.get(int(raw, 16 if raw.startswith("0x") else 10))
    except ValueError:
        return None


def normalize_rank_role(value):
    role = str(value or "").strip().casefold()
    role = ROLE_ALIASES.get(role, role)
    if role in ROLE_LABELS or role == "open":
        return role
    try:
        role_id = int(role, 16 if role.startswith("0x") else 10)
    except ValueError:
        return None
    return ROLE_GUIDS.get(role_id)


def rank_queue_key(queue, role):
    if queue == "open":
        return "open:overall"
    if queue in ("preset", "stadium") and role in ROLE_LABELS:
        return f"{queue}:{role}"
    return None


def rank_card_track(card, scope):
    """Classify a role card from queryCountInfo or fight/queryCount."""
    role = next((role for field in ("roleType", "role_type", "roleGuid", "role_guid")
                 if (role := normalize_rank_role(card.get(field)))), None)
    mode = card.get("gameMode") or card.get("game_mode")
    queue = queue_mode(mode)
    mode_key = str(mode or "").strip().casefold()
    if scope == "stadium":
        return ("stadium", role) if (queue == "stadium" or not mode_key) and role in ROLE_LABELS else (None, role)
    if queue == "open":
        return "open", "open"
    if (queue is None and mode_key in {"", "sport"}) or queue == "preset":
        return "open" if role == "open" and queue is None else "preset", role
    return None, role
