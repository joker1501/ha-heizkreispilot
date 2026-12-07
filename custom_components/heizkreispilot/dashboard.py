"""Overview of the installation for a dashboard, from built-in cards only."""

LABELS = {
    "de": {
        "title": "Heizung",
        "rooms": "Räume",
        "radiators": "Heizkörper",
        "plant": "Anlage",
        "control": "Regelung",
        "reason": "Grund für Sollwert",
        "target": "Soll",
        "actual": "Ist",
        "outdoor": "Außen",
        "flow": "Vorlauf",
        "problem": "Störung",
        "active": "Aktive Regelung",
        "setback": "Nachtabsenkung",
    },
    "en": {
        "title": "Heating",
        "rooms": "Rooms",
        "radiators": "Radiators",
        "plant": "Installation",
        "control": "Control",
        "reason": "Reason for setpoint",
        "target": "target",
        "actual": "actual",
        "outdoor": "Outdoor",
        "flow": "Flow",
        "problem": "Fault",
        "active": "Active control",
        "setback": "Night setback",
    },
}
MEASURED = ("measured_head", "measured_flow", "measured_power", "measured_rpm")


def tile(entity, name=None, columns=12, **extra):
    card = {"type": "tile", "entity": entity}
    if name:
        card["name"] = name
    return {**card, **extra, "grid_options": {"columns": columns}}


def thermostat(entity, name):
    """Room temperature, heating state and the setpoint with its buttons."""
    return tile(
        entity,
        name,
        state_content=["hvac_action", "current_temperature"],
        features=[{"type": "target-temperature"}],
    )


def pair(cards):
    """Two short tiles share a row, a single one takes it."""
    cards = [card for card in cards if card]
    for card in cards:
        card["grid_options"] = {"columns": 6 if len(cards) > 1 else 12}
    return cards


def badge(entity, name=None):
    item = {"type": "entity", "entity": entity}
    if name:
        item.update(name=name, show_name=True)
    return item


def section(title, cards):
    heading = {"type": "heading", "heading": title, "heading_style": "title"}
    return {"type": "grid", "cards": [heading, *cards]}


def overview(profile, find, bound, language="de"):
    """Dashboard configuration for the rooms, radiators and pumps of a profile.

    find(kind, key) gives the entity id of a thermostat or sensor of the
    integration, or None while it does not exist. bound maps a room to the
    profile that sets its thermostat."""
    text = LABELS["de" if language.startswith("de") else "en"]

    def by_name(pair):
        return pair[1]["name"].casefold()

    sections = []
    circuits = profile["circuits"]
    for circuit, item in circuits.items():
        cards = []
        rooms = (r for r in profile["rooms"].items() if r[1]["circuit"] == circuit)
        for key, room in sorted(rooms, key=by_name):
            if climate := find("climate", key):
                cards.append(thermostat(climate, room["name"]))
            decision = find("decision", key)
            phase = find("phase", bound[key]) if key in bound else None
            cards += pair(
                [
                    decision
                    and tile(
                        decision,
                        text["control"],
                        state_content=["state", "next_change"],
                    ),
                    phase and tile(phase, text["reason"]),
                ]
            )
        if cards:
            title = item["name"] if len(circuits) > 1 else text["rooms"]
            sections.append(section(title, cards))

    cards = []
    comfort = profile.get("comfort", {})
    for key, rule in sorted(comfort.items(), key=by_name):
        if key in bound.values():
            continue
        cards.append(thermostat(rule["target"], rule["name"]))
        if phase := find("phase", key):
            cards.append(tile(phase, text["reason"]))
    if cards:
        sections.append(section(text["radiators"], cards))

    badges, state = [], []
    for kind in ("active", "problem"):
        if entity := find(kind):
            badges.append(badge(entity, text[kind]))
            state.append(tile(entity, text[kind]))
    cards = pair(state)
    for key, pump in profile["pumps"].items():
        # The status sensor carries what the controller wants: on or off for a
        # relay, the head in metres for a pressure pump. The pump entity beside
        # it shows what is set.
        status = find("pump", key)
        if status:
            wanted = f"{pump['name']} · {text['target']}"
            badges.append(badge(status, wanted))
            cards.append(tile(status, wanted))
        cards.append(tile(pump["entity"], f"{pump['name']} · {text['actual']}"))
        cards += [tile(pump[f], columns=6) for f in MEASURED if pump.get(f)]
    if setback := find("setback"):
        badges.append(badge(setback, text["setback"]))
        cards.append(tile(setback, text["setback"]))
    shared = []
    for field in ("outdoor", "flow"):
        if profile.get(field):
            badges.append(badge(profile[field], text[field]))
            shared.append(tile(profile[field], text[field]))
    cards += pair(shared)
    sections.append(section(text["plant"], cards))

    view = {
        "type": "sections",
        "title": text["title"],
        "path": "heizung",
        "icon": "mdi:heating-coil",
        "max_columns": 3,
        "badges": badges,
        "sections": sections,
    }
    return {"views": [view]}
