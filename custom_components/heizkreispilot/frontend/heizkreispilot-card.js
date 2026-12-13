/* HeizkreisPilot dashboard card: every room as a tile, all settings behind it.
   Plain custom elements, no build step and no outside dependency. */

const DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];
const RULE_FIELDS = [
  "home", "people", "away", "delay", "slots", "windows", "window_temp",
  "window_minutes", "device", "device_temp", "device_start", "device_end",
  "boost", "boost_temp", "boost_minutes", "override_minutes",
];
const PUMP_FIELDS = [
  "head_min", "head_per_valve", "head_max", "night_head_max", "night_start",
  "night_end", "deadband",
];
const CONTACTS = ["window", "door", "opening", "garage_door"];
const SIGNALS = ["input_boolean", "binary_sensor", "switch", "light"];
const DEVICES = [...SIGNALS, "media_player"];
const SETTINGS_PATH = "/config/integrations/integration/heizkreispilot";

const TEXT = {
  de: {
    days: ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"],
    loading: "HeizkreisPilot lädt …",
    missing: "HeizkreisPilot ist nicht eingerichtet oder gerade nicht geladen.",
    rooms: "Räume", radiators: "Heizkörper", plant: "Anlage",
    control: "Regelung", controlOn: "Aktiv", controlOff: "Beobachtet nur",
    fault: "Störung", none: "Keine", open: "offen", pump: "Pumpe",
    outdoor: "Außen", flow: "Vorlauf", on: "An", off: "Aus",
    settings: "Einstellen", boost: "Boost", boostOff: "Boost aus",
    boostLeft: "Boost · noch {n} min", windowOpen: "Fenster offen",
    byHand: "Von Hand · bis {t}", backToPlan: "Zurück zum Plan",
    heating: "heizt", waiting: "wartet", warm: "warm genug", paused: "pausiert",
    fallback: "Notbetrieb ohne Fühler", starting: "startet", isOff: "aus",
    phase: {
      home: "Zuhause", away: "Niemand da", waiting: "Absenkung wartet",
      unknown: "Anwesenheit unklar", guest: "Gast", device: "Gerätekomfort",
      schedule: "Zeitplan", manual: "Handbetrieb", external: "Extern geführt",
      source_paused: "Externe Regel pausiert", error: "Fehler",
      source_unavailable: "Externe Quelle fehlt",
      manual_unavailable: "Handsollwert ungültig",
    },
    temperature: "Temperatur", heatRoom: "Diesen Raum heizen",
    atHome: "Zuhause", atHomeAlways: "Temperatur", people: "Wer wohnt hier?",
    peopleHint: "Ist niemand davon zuhause, wird abgesenkt.",
    nobody: "Niemand da", afterMinutes: "Absenken nach",
    handHold: "Am Thermostat verstellt gilt für", handHoldHint: "danach wieder nach Plan",
    handHoldOff: "aus = wird gleich zurückgestellt",
    tilePlan: "＋ und − an der Kachel gelten {n}, danach wieder der Plan.",
    tileFixed: "＋ und − an der Kachel ändern diese Temperatur dauerhaft.",
    device: "Gerätekomfort", chooseDevice: "Gerät wählen", noDevice: "Kein Gerät gewählt.",
    deviceHint: "Gilt, solange das Gerät an ist (Vorrang vor Zeitplan und Zeiten, nicht vor Abwesenheit, Fenster, Boost, Handbetrieb).",
    devicePick: "Ein Schalter, Licht oder Abspielgerät. Solange es an ist, gilt die Temperatur des Geräts.",
    deviceTemp: "Temperatur bei Gerät an", deviceWindow: "Nur in diesem Zeitraum",
    deviceWindowHint: "geht auch über Mitternacht",
    deviceActive: "Gerätekomfort: {e}", deviceUntil: "Gerätekomfort: {e} bis {t}",
    never: "aus", boostHint: "heizt kurz stärker",
    boostRunning: "Boost läuft noch {n} min", stop: "Beenden",
    boostTemp: "Boost-Temperatur", boostDefault: "Dauer beim Boost-Knopf",
    trigger: "Auslöser", chooseTrigger: "Auslöser wählen",
    noTrigger: "Kein Auslöser gewählt. Der Boost startet über den Knopf.",
    triggerHint: "Ein Schalter oder Taster: Geht er von Aus auf Ein, startet der Boost.",
    minutes: "30 min", hour: "1 Std", hours: "2 Std",
    times: "Zeiten", week: "Wochenplan", addTime: "Zeit hinzufügen",
    otherwise: "Sonst gilt {t}.", from: "Von", to: "Bis", done: "Fertig",
    remove: "Löschen", clock: "Uhr",
    fromSchedule: "Die Zeiten kommen aus dem Zeitplan {e}. Geändert werden sie dort.",
    windows: "Fenster", noContact: "Kein Fensterkontakt gewählt",
    chooseContact: "Fensterkontakt wählen", search: "Suchen",
    airing: "Beim Lüften absenken auf", airingAfter: "Erst wenn offen länger als",
    closed: "zu", bindings: "Fühler & Ventil ändern",
    external: "Dieser Thermostat übernimmt den Sollwert von {e}. Eigene Zeiten gibt es dafür nicht.",
    firstSave: "Für diesen Raum gibt es noch keine Regeln. Stelle die Temperatur ein und speichere – danach gehen auch Boost, Zeiten und Fenster.",
    save: "Speichern", discard: "Verwerfen", saved: "Gespeichert", saving: "Speichert …",
    operation: "Betrieb", activeControl: "Aktiv regeln", observeOnly: "aus = nur beobachten",
    handover: "Bisherige Regler für diese Ventile und Pumpen sind beendet",
    faults: "Störungen", setback: "Nachtabsenkung", lowerBy: "Absenken um",
    noSetback: "keine", now: "Jetzt", valvesOpen: "{n} Ventile offen",
    atPump: "an der Pumpe {v}", headMin: "Kleinste Förderhöhe",
    perValve: "Je offenem Ventil dazu", headMax: "Größte Förderhöhe",
    nightMax: "Nachts höchstens", night: "Nacht", deadband: "Erst ändern ab",
    allRooms: "Für alle Räume", resumeAll: "Alle zurück zum Plan",
    resumeAllHint: "beendet Boost und Änderungen von Hand", copyTimes: "Zeiten kopieren",
    copyHint: "Wochenplan eines Raums in andere übernehmen", copy: "Kopieren",
    copyFrom: "Zeiten von", copyTo: "übernehmen in", allOthers: "Alle auswählen",
    setup: "Räume, Heizkreise & Pumpe einrichten", details: "Einstellen",
    errors: {
      numeric_range: "Ein Wert liegt außerhalb des erlaubten Bereichs.",
      invalid_time: "Beginn und Ende müssen verschiedene Uhrzeiten sein.",
      invalid_days: "Bitte mindestens einen Tag wählen.",
      slots_or_schedule: "Zeiten gehen nicht zusammen mit einem HA-Zeitplan.",
      conflicting_profile: "Dieser Thermostat wird extern geführt.",
      handover_required: "Bitte bestätigen, dass die bisherigen Regler beendet sind.",
      bindings_missing: "Nicht alle Geräte sind erreichbar: {d}",
      actuator_conflict: "Ein anderer Regler schaltet dieselben Ventile: {d}",
      unauthorized: "Nur Verwalter dürfen Einstellungen ändern.",
      unknown_entity: "Das gewählte Gerät gibt es in Home Assistant nicht.",
      invalid_entity: "Dieses Gerät passt hier nicht.",
      fallback: "Das konnte nicht gespeichert werden.",
    },
  },
  en: {
    days: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
    loading: "HeizkreisPilot is loading …",
    missing: "HeizkreisPilot is not set up or not loaded right now.",
    rooms: "Rooms", radiators: "Radiators", plant: "Installation",
    control: "Control", controlOn: "Active", controlOff: "Observing only",
    fault: "Fault", none: "None", open: "open", pump: "Pump",
    outdoor: "Outdoor", flow: "Flow", on: "On", off: "Off",
    settings: "Settings", boost: "Boost", boostOff: "Boost off",
    boostLeft: "Boost · {n} min left", windowOpen: "Window open",
    byHand: "By hand · until {t}", backToPlan: "Back to plan",
    heating: "heating", waiting: "waiting", warm: "warm enough", paused: "paused",
    fallback: "emergency mode without sensor", starting: "starting", isOff: "off",
    phase: {
      home: "Home", away: "Nobody home", waiting: "Setback waiting",
      unknown: "Presence unclear", guest: "Guest", device: "Device comfort",
      schedule: "Schedule", manual: "Manual", external: "Led externally",
      source_paused: "External rule paused", error: "Error",
      source_unavailable: "External source missing",
      manual_unavailable: "Manual value invalid",
    },
    temperature: "Temperature", heatRoom: "Heat this room",
    atHome: "At home", atHomeAlways: "Temperature", people: "Who lives here?",
    peopleHint: "With none of them home the room is lowered.",
    nobody: "Nobody home", afterMinutes: "Lower after",
    handHold: "A change at the thermostat lasts", handHoldHint: "then back to the plan",
    handHoldOff: "off = it is set back at once",
    tilePlan: "＋ and − on the tile last {n}, then the plan applies again.",
    tileFixed: "＋ and − on the tile change this temperature for good.",
    device: "Device comfort", chooseDevice: "Choose device", noDevice: "No device chosen.",
    deviceHint: "Applies while the device is on (ahead of schedule and times, not ahead of absence, windows, boost, manual mode).",
    devicePick: "A switch, light or media player. While it is on, the temperature of the device applies.",
    deviceTemp: "Temperature while the device is on", deviceWindow: "Only during this time",
    deviceWindowHint: "may run past midnight",
    deviceActive: "Device comfort: {e}", deviceUntil: "Device comfort: {e} until {t}",
    never: "off", boostHint: "heats more for a while",
    boostRunning: "Boost runs {n} more min", stop: "Stop",
    boostTemp: "Boost temperature", boostDefault: "Length for the boost button",
    trigger: "Trigger", chooseTrigger: "Choose trigger",
    noTrigger: "No trigger chosen. The boost starts with the button.",
    triggerHint: "A switch or button: when it goes from off to on, the boost starts.",
    minutes: "30 min", hour: "1 h", hours: "2 h",
    times: "Times", week: "Weekly plan", addTime: "Add a time",
    otherwise: "Otherwise {t}.", from: "From", to: "To", done: "Done",
    remove: "Delete", clock: "",
    fromSchedule: "The times come from the schedule {e}. Change them there.",
    windows: "Windows", noContact: "No window contact chosen",
    chooseContact: "Choose window contact", search: "Search",
    airing: "While airing lower to", airingAfter: "Only when open longer than",
    closed: "closed", bindings: "Change sensor & valve",
    external: "This thermostat takes its setpoint from {e}. It has no times of its own.",
    firstSave: "This room has no rules yet. Set the temperature and save – then boost, times and windows work too.",
    save: "Save", discard: "Discard", saved: "Saved", saving: "Saving …",
    operation: "Operation", activeControl: "Active control", observeOnly: "off = observe only",
    handover: "Previous controllers of these valves and pumps are stopped",
    faults: "Faults", setback: "Night setback", lowerBy: "Lower by",
    noSetback: "none", now: "Now", valvesOpen: "{n} valves open",
    atPump: "at the pump {v}", headMin: "Lowest head",
    perValve: "Added per open valve", headMax: "Highest head",
    nightMax: "At night at most", night: "Night", deadband: "Change only from",
    allRooms: "For all rooms", resumeAll: "All back to plan",
    resumeAllHint: "ends boosts and changes by hand", copyTimes: "Copy times",
    copyHint: "Take the weekly plan of one room over to others", copy: "Copy",
    copyFrom: "Times of", copyTo: "copy to", allOthers: "Select all",
    setup: "Set up rooms, circuits & pump", details: "Settings",
    errors: {
      numeric_range: "A value is outside its allowed range.",
      invalid_time: "Start and end must be different times.",
      invalid_days: "Please choose at least one day.",
      slots_or_schedule: "Times cannot be combined with an HA schedule.",
      conflicting_profile: "This thermostat is led externally.",
      handover_required: "Please confirm that the previous controllers are stopped.",
      bindings_missing: "Not every device can be reached: {d}",
      actuator_conflict: "Another controller switches the same valves: {d}",
      unauthorized: "Only administrators may change settings.",
      unknown_entity: "The chosen device does not exist in Home Assistant.",
      invalid_entity: "This device does not fit here.",
      fallback: "This could not be saved.",
    },
  },
};

const STYLE = `
  :host, .hp-root {
    --hp-card: var(--ha-card-background, var(--card-background-color, #fff));
    --hp-line: var(--ha-card-border-color, var(--divider-color, #e0e0e0));
    --hp-text: var(--primary-text-color, #1c1c1e);
    --hp-sub: var(--secondary-text-color, #6a6f77);
    --hp-accent: var(--primary-color, #0b7fc2);
    --hp-heat: var(--state-climate-heat-color, #e8590c);
    --hp-cool: var(--info-color, #0b7fc2);
    --hp-night: var(--indigo-color, #4f5fb8);
    --hp-ok: var(--success-color, #2e7d32);
    --hp-bad: var(--error-color, #c62828);
    --hp-soft: rgba(127, 127, 127, 0.13);
    --hp-radius: var(--ha-card-border-radius, 12px);
    color: var(--hp-text);
    font-family: var(--ha-font-family-body, var(--paper-font-body1_-_font-family, Roboto, sans-serif));
    font-size: 14px; line-height: 1.35;
  }
  * { box-sizing: border-box; }
  button { font: inherit; color: inherit; border: 0; background: none; padding: 0; cursor: pointer; }
  button:disabled { opacity: .45; cursor: default; }
  .wrap { padding: 8px; }
  .note { padding: 24px; color: var(--hp-sub); text-align: center; }
  .badges { display: flex; flex-wrap: wrap; gap: 8px; margin-bottom: 4px; }
  .badge { background: var(--hp-card); border: 1px solid var(--hp-line); border-radius: 18px;
    padding: 5px 14px; font-size: 13px; line-height: 1.2; }
  .badge span { display: block; color: var(--hp-sub); font-size: 11px; }
  .badge b { font-weight: 500; } .badge.bad b { color: var(--hp-bad); } .badge.ok b { color: var(--hp-ok); }
  button.badge { text-align: left; }
  h2 { font-size: 16px; font-weight: 500; margin: 18px 4px 8px; }
  .grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(290px, 1fr)); gap: 10px; }
  .tile { background: var(--hp-card); border: 1px solid var(--hp-line); border-radius: var(--hp-radius);
    padding: 12px; min-width: 0; }
  .row { display: flex; align-items: center; gap: 11px; min-width: 0; }
  .ico { width: 38px; height: 38px; border-radius: 50%; display: grid; place-items: center; flex: none;
    background: var(--hp-soft); color: var(--hp-sub); --mdc-icon-size: 21px; }
  .ico.heat { background: color-mix(in srgb, var(--hp-heat) 15%, transparent); color: var(--hp-heat); }
  .ico.cool { background: color-mix(in srgb, var(--hp-cool) 15%, transparent); color: var(--hp-cool); }
  .ico.night { background: color-mix(in srgb, var(--hp-night) 15%, transparent); color: var(--hp-night); }
  .ico.ok { background: color-mix(in srgb, var(--hp-ok) 15%, transparent); color: var(--hp-ok); }
  .grow { flex: 1; min-width: 0; }
  .name { font-weight: 500; font-size: 15px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  /* Up to two lines: a reason with a name and a time has to stay readable on a phone. */
  .state { color: var(--hp-sub); font-size: 13px; overflow: hidden; display: -webkit-box;
    -webkit-box-orient: vertical; -webkit-line-clamp: 2; line-clamp: 2; overflow-wrap: anywhere; }
  .state.heat { color: var(--hp-heat); } .state.cool { color: var(--hp-cool); }
  .big { font-size: 20px; white-space: nowrap; } .big small { font-size: 12px; color: var(--hp-sub); }
  .ctl { display: grid; grid-template-columns: 46px 1fr 46px; gap: 7px; margin-top: 10px; }
  .ctl > * { background: var(--hp-soft); border-radius: 10px; height: 40px; display: grid; place-items: center; font-size: 19px; }
  .ctl .val { font-size: 16px; font-weight: 500; }
  .ctl .val.pending { color: var(--hp-accent); }
  .chips { display: flex; flex-wrap: wrap; gap: 7px; margin-top: 10px; align-items: center; }
  .chip { border-radius: 15px; padding: 6px 12px; font-size: 13px; font-weight: 500; background: var(--hp-soft);
    display: inline-flex; align-items: center; gap: 5px; --mdc-icon-size: 16px; white-space: nowrap; }
  .chip.on { background: var(--hp-heat); color: #fff; }
  .chip.cool { background: color-mix(in srgb, var(--hp-cool) 16%, transparent); color: var(--hp-cool); }
  .chip.time { background: color-mix(in srgb, var(--hp-night) 14%, transparent); color: var(--hp-night); }
  .chip.sel { background: var(--hp-accent); color: var(--text-primary-color, #fff); }
  .more { margin-left: auto; color: var(--hp-accent); font-weight: 500; font-size: 13px; padding: 6px 0 6px 8px; white-space: nowrap; }
  .slim { display: flex; align-items: center; gap: 11px; }
  .slim .v { margin-left: auto; font-weight: 500; text-align: right; white-space: nowrap; }

  .shade { position: fixed; inset: 0; background: rgba(0, 0, 0, .45); z-index: 990; display: flex;
    align-items: center; justify-content: center; }
  .dialog { background: var(--primary-background-color, #f3f4f6); width: min(480px, 100vw);
    max-height: min(92vh, 900px); border-radius: 18px; display: flex; flex-direction: column;
    overflow: hidden; box-shadow: 0 12px 40px rgba(0, 0, 0, .35); }
  @media (max-width: 600px) {
    .dialog { width: 100vw; height: 100%; max-height: none; border-radius: 0; }
  }
  .bar { background: var(--hp-card); border-bottom: 1px solid var(--hp-line); padding: 12px 8px 12px 16px;
    display: flex; align-items: center; gap: 8px; }
  .bar .title { font-size: 18px; font-weight: 500; }
  .bar .sub { font-size: 13px; color: var(--hp-sub); }
  .bar .x { margin-left: auto; width: 44px; height: 44px; border-radius: 50%; display: grid; place-items: center; color: var(--hp-sub); }
  .body { padding: 12px 12px 18px; overflow-y: auto; flex: 1; -webkit-overflow-scrolling: touch; }
  .group { background: var(--hp-card); border: 1px solid var(--hp-line); border-radius: var(--hp-radius);
    margin-bottom: 11px; overflow: hidden; }
  .gh { display: flex; align-items: center; gap: 10px; padding: 11px 12px 7px; font-weight: 500; font-size: 15px; }
  .gh .ico { width: 30px; height: 30px; --mdc-icon-size: 18px; }
  .gh small { margin-left: auto; font-weight: 400; color: var(--hp-sub); font-size: 12.5px; text-align: right; }
  .line { display: flex; align-items: center; gap: 10px; padding: 8px 12px; border-top: 1px solid var(--hp-soft); min-height: 52px; }
  .line .l { flex: 1; min-width: 0; } .line .l small { display: block; color: var(--hp-sub); font-size: 12.5px; }
  .hint { color: var(--hp-sub); font-size: 13px; padding: 4px 12px 11px; }
  .step { display: flex; align-items: center; background: var(--hp-soft); border-radius: 10px; height: 38px; flex: none; }
  .step button { width: 40px; height: 38px; font-size: 19px; }
  .step span { min-width: 70px; text-align: center; font-weight: 500; white-space: nowrap; }
  input[type=time], input[type=search] { font: inherit; color: var(--hp-text); background: var(--hp-soft);
    border: 0; border-radius: 10px; height: 38px; padding: 0 10px; color-scheme: light dark; }
  input[type=search] { width: 100%; }
  .btns { display: grid; grid-template-columns: repeat(3, 1fr); gap: 8px; padding: 4px 12px 10px; }
  .btn { height: 42px; border-radius: 10px; font-weight: 500; padding: 0 14px;
    background: color-mix(in srgb, var(--hp-heat) 14%, transparent); color: var(--hp-heat); }
  .btn.flat { background: var(--hp-soft); color: var(--hp-accent); height: 38px; flex: none; }
  .btn.danger { background: none; color: var(--hp-bad); }
  .btn.main { background: var(--hp-accent); color: var(--text-primary-color, #fff); }
  .pick { display: flex; flex-wrap: wrap; gap: 7px; padding: 2px 12px 11px; }
  .week { padding: 2px 12px 6px; }
  .wr { display: grid; grid-template-columns: 52px 1fr; align-items: center; gap: 8px; margin: 5px 0; font-size: 12.5px; color: var(--hp-sub); }
  .track { height: 24px; border-radius: 6px; position: relative; overflow: hidden;
    background: color-mix(in srgb, var(--hp-night) 16%, transparent); }
  .seg { position: absolute; top: 0; bottom: 0; background: color-mix(in srgb, var(--hp-heat) 62%, var(--hp-card));
    color: #fff; font-size: 11.5px; font-weight: 500; display: grid; place-items: center; overflow: hidden;
    box-shadow: inset 1px 0 var(--hp-card), inset -1px 0 var(--hp-card); }
  .scale { display: grid; grid-template-columns: 52px 1fr; gap: 8px; font-size: 11px; color: var(--hp-sub); }
  .scale div { display: flex; justify-content: space-between; }
  .slot { display: flex; align-items: center; gap: 8px; padding: 8px 12px; border-top: 1px solid var(--hp-soft);
    width: 100%; text-align: left; min-height: 46px; }
  .slot .d { width: 74px; color: var(--hp-sub); flex: none; } .slot .t { flex: 1; } .slot b { font-weight: 500; }
  .slot small { display: block; color: var(--hp-sub); font-size: 12px; overflow-wrap: anywhere; }
  .slot ha-icon { color: var(--hp-accent); --mdc-icon-size: 18px; }
  .edit { border-top: 1px solid var(--hp-soft); background: color-mix(in srgb, var(--hp-accent) 6%, transparent); }
  .edit .line { border-top: 0; }
  .add { display: block; width: 100%; text-align: left; padding: 12px; border-top: 1px solid var(--hp-soft);
    color: var(--hp-accent); font-weight: 500; }
  .link { display: flex; width: 100%; padding: 13px 12px; color: var(--hp-accent); font-weight: 500; text-align: left; }
  .link span { margin-left: auto; }
  .tog { width: 44px; height: 24px; border-radius: 12px; background: rgba(127, 127, 127, .5); position: relative; flex: none; }
  .tog::after { content: ""; position: absolute; top: 3px; left: 3px; width: 18px; height: 18px; border-radius: 50%; background: #fff; transition: left .12s; }
  .tog.on { background: var(--hp-accent); } .tog.on::after { left: 23px; }
  .check { width: 22px; height: 22px; border-radius: 6px; border: 2px solid var(--hp-sub); flex: none; display: grid; place-items: center; --mdc-icon-size: 16px; color: #fff; }
  .check.on { background: var(--hp-accent); border-color: var(--hp-accent); }
  .list { max-height: 260px; overflow-y: auto; }
  .foot { background: var(--hp-card); border-top: 1px solid var(--hp-line); padding: 10px 12px;
    display: flex; align-items: center; gap: 10px; }
  .foot .msg { flex: 1; font-size: 13px; color: var(--hp-sub); }
  .foot .msg.err { color: var(--hp-bad); } .foot .msg.ok { color: var(--hp-ok); }
  .okline { color: var(--hp-ok); font-weight: 500; } .badline { color: var(--hp-bad); font-weight: 500; }
`;

const esc = (value) =>
  String(value ?? "").replace(/[&<>"']/g, (c) => `&#${c.charCodeAt(0)};`);
const clone = (value) => JSON.parse(JSON.stringify(value ?? null));
const same = (a, b) => JSON.stringify(a ?? null) === JSON.stringify(b ?? null);
const minutes = (clock) => Number(clock.slice(0, 2)) * 60 + Number(clock.slice(3, 5));
const icon = (name) => `<ha-icon icon="mdi:${name}"></ha-icon>`;
const clockOf = (minute) =>
  `${String(Math.floor(minute / 60)).padStart(2, "0")}:${String(minute % 60).padStart(2, "0")}`;
const inWindow = (minute, start, end) =>
  (start < end ? minute >= start && minute < end : minute >= start || minute < end);

/* Whether the device of a rule runs, as the integration sees it: a player is
   on unless it is off. */
function deviceOn(id, state) {
  if (!id || !state) return false;
  if (id.startsWith("media_player.")) return !["off", "standby", "unavailable", "unknown"].includes(state.state);
  return state.state === "on";
}

/* The slot that sets the target at a minute of a weekday; the first one wins. */
function slotAt(slots, day, minute) {
  for (const item of slots || []) {
    const start = minutes(item.start);
    const end = minutes(item.end);
    const today = item.days.includes(DAYS[day]);
    if (start < end) {
      if (today && minute >= start && minute < end) return item;
    } else if ((today && minute >= start) || (item.days.includes(DAYS[(day + 6) % 7]) && minute < end)) {
      return item;
    }
  }
  return null;
}

/* Stretches of one day with a slot temperature: [{from, to, value}], minutes. */
function daySegments(slots, day) {
  const marks = new Set([0, 1440]);
  for (const item of slots || []) {
    marks.add(minutes(item.start));
    marks.add(minutes(item.end));
  }
  const edges = [...marks].sort((a, b) => a - b);
  const result = [];
  for (let i = 0; i < edges.length - 1; i += 1) {
    const hit = slotAt(slots, day, edges[i]);
    if (!hit) continue;
    const last = result[result.length - 1];
    if (last && last.to === edges[i] && last.value === hit.temperature) last.to = edges[i + 1];
    else result.push({ from: edges[i], to: edges[i + 1], value: hit.temperature });
  }
  return result;
}

class Texts {
  constructor(hass) {
    const language = (hass.locale && hass.locale.language) || hass.language || "en";
    this.t = TEXT[language.startsWith("de") ? "de" : "en"];
    this.language = language;
    this.zone = hass.config.time_zone;
    this.one = new Intl.NumberFormat(language, { minimumFractionDigits: 1, maximumFractionDigits: 1 });
    this.two = new Intl.NumberFormat(language, { minimumFractionDigits: 1, maximumFractionDigits: 2 });
  }
  temp(value) {
    return value === null || value === undefined || Number.isNaN(Number(value))
      ? "–" : `${this.one.format(Number(value))} °C`;
  }
  head(value) { return `${this.two.format(Number(value))} m`; }
  days(list) {
    const index = DAYS.map((d, i) => (list.includes(d) ? i : -1)).filter((i) => i >= 0);
    const runs = [];
    let start = 0;
    for (let i = 1; i <= index.length; i += 1) {
      if (i === index.length || index[i] !== index[i - 1] + 1) {
        const run = index.slice(start, i);
        if (run.length >= 3) runs.push(`${this.t.days[run[0]]}–${this.t.days[run[run.length - 1]]}`);
        else runs.push(...run.map((d) => this.t.days[d]));
        start = i;
      }
    }
    return runs.join(", ");
  }
  /* Weekday (0 = Monday) and minute of the day where HA runs. */
  now() {
    const parts = new Intl.DateTimeFormat("en-GB", {
      timeZone: this.zone, weekday: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    }).formatToParts(new Date());
    const get = (type) => parts.find((p) => p.type === type).value;
    return {
      day: ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"].indexOf(get("weekday")),
      minute: Number(get("hour")) * 60 + Number(get("minute")),
    };
  }
  clock(iso) {
    return new Intl.DateTimeFormat(this.language, {
      timeZone: this.zone, hour: "2-digit", minute: "2-digit",
    }).format(new Date(iso));
  }
  /* The next time the plan of the room changes the target: "22:00 → 21,0".
     A device that is on (running) is taken to stay on. */
  nextChange(settings, running = false) {
    const slots = settings.slots || [];
    const during = running && settings.device_start
      ? [minutes(settings.device_start), minutes(settings.device_end)] : null;
    if (!slots.length && !during) return null;
    const plan = (day, minute) => {
      if (running && (!during || inWindow(minute, during[0], during[1]))) return settings.device_temp;
      const hit = slotAt(slots, day, minute);
      return hit ? hit.temperature : settings.home;
    };
    const now = this.now();
    const current = plan(now.day, now.minute);
    const marks = new Set(during || []);
    for (const item of slots) {
      marks.add(minutes(item.start));
      marks.add(minutes(item.end));
    }
    const edges = [...marks].sort((a, b) => a - b);
    for (let offset = 0; offset <= 7; offset += 1) {
      for (const edge of edges) {
        if (offset === 0 && edge <= now.minute) continue;
        const day = (now.day + offset) % 7;
        const value = plan(day, edge);
        if (value !== current) {
          return `${offset ? `${this.t.days[day]} ` : ""}${clockOf(edge)} → ${this.one.format(value)}`;
        }
      }
    }
    return null;
  }
}

/* A tap is lost when its button is replaced between press and release, so
   painting waits while a finger or the mouse is down. */
function holdWhilePressed(root, owner, paint) {
  const release = () => {
    window.removeEventListener("pointerup", release, true);
    window.removeEventListener("pointercancel", release, true);
    owner.pressed = false;
    // After the click that belongs to this release.
    setTimeout(() => {
      if (owner.stale && !owner.pressed) { owner.stale = false; paint(); }
    }, 0);
  };
  root.addEventListener("pointerdown", () => {
    owner.pressed = true;
    // The finger may be lifted anywhere on the page.
    window.addEventListener("pointerup", release, true);
    window.addEventListener("pointercancel", release, true);
  });
}

function fire(path) {
  history.pushState(null, "", path);
  window.dispatchEvent(new CustomEvent("location-changed", { detail: { replace: false } }));
}

/* What a room does right now, from its entities. */
function roomState(hass, texts, room, optimistic) {
  const t = texts.t;
  const state = (id) => (id ? hass.states[id] : undefined);
  const climate = state(room.climate);
  const attrs = (climate && climate.attributes) || {};
  const phase = state(room.phase) ? state(room.phase).state : null;
  const report = (state(room.target) && state(room.target).attributes) || {};
  const decision = state(room.decision);
  const settings = room.settings || {};
  const off = !climate || climate.state === "off" || climate.state === "unavailable";
  let heating = false;
  let action = "";
  if (!climate || climate.state === "unavailable") action = "–";
  else if (off) action = t.isOff;
  else if (decision) {
    const value = decision.state;
    heating = ["heat", "hold", "extend"].includes(value);
    action = heating ? t.heating
      : { wait: t.waiting, stop: t.warm, paused: t.paused, fallback: t.fallback, starting: t.starting }[value] || "";
  } else if (attrs.hvac_action) {
    heating = attrs.hvac_action === "heating";
    action = heating ? t.heating : attrs.hvac_action === "idle" ? t.warm : "";
  }
  let boost = phase === "boost" || report.boost_remaining_minutes > 0;
  let held = phase === "override";
  if (optimistic && optimistic.until > Date.now()) {
    boost = optimistic.boost;
    if (!optimistic.boost) held = false;
  }
  const open = (settings.windows || []).some((id) => state(id) && state(id).state === "on");
  // While nobody is home the device changes nothing.
  const running = deviceOn(settings.device, state(settings.device)) && !["away", "unknown"].includes(phase);
  let reason = "";
  let tone = heating ? "heat" : "";
  if (off) reason = "";
  else if (phase === "window") { reason = t.windowOpen; tone = "cool"; }
  else if (boost) {
    reason = report.boost_remaining_minutes
      ? t.boostLeft.replace("{n}", report.boost_remaining_minutes) : t.boost;
    tone = "heat";
  } else if (held && report.override_ends_at) {
    reason = t.byHand.replace("{t}", texts.clock(report.override_ends_at));
  } else if (phase === "device" && settings.device) {
    const device = state(settings.device);
    reason = (settings.device_end ? t.deviceUntil : t.deviceActive)
      .replace("{e}", (device && device.attributes.friendly_name) || settings.device)
      .replace("{t}", settings.device_end || "");
  } else if (phase && t.phase[phase]) reason = t.phase[phase];
  return {
    climate, attrs, phase, report, off, heating, boost, held, open, tone,
    current: attrs.current_temperature,
    target: attrs.temperature,
    line: [reason, action].filter(Boolean).join(" · "),
    next: !settings.schedule && (settings.slots || (running && settings.device_start))
      ? texts.nextChange(settings, running)
      : !running && decision && decision.attributes.next_target_at
        ? `${texts.clock(decision.attributes.next_target_at)} → ${texts.one.format(decision.attributes.next_target)}`
        : null,
  };
}

class HeizkreispilotCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this._config = {};
    this._data = null;
    this._pending = {};
    this._optimistic = {};
    this._signature = "";
    this.shadowRoot.addEventListener("click", (event) => this._click(event));
    holdWhilePressed(this.shadowRoot, this, () => { this._signature = ""; this._render(); });
  }

  setConfig(config) {
    this._config = config || {};
    this._signature = "";
    if (this._hass) this._render();
  }

  static getStubConfig() { return {}; }
  getCardSize() { return 10; }
  getGridOptions() { return { columns: "full" }; }

  set hass(hass) {
    this._hass = hass;
    this._texts = new Texts(hass);
    this._subscribe();
    this._render();
    if (this._dialog) this._dialog.update(hass, this._texts, this._data);
  }

  connectedCallback() {
    if (this._hass) this._subscribe();
    clearInterval(this._tick);
    this._tick = setInterval(() => this._hass && this._render(), 30000);
  }

  disconnectedCallback() {
    clearInterval(this._tick);
    if (this._unsub) {
      this._unsub.then((unsub) => unsub()).catch(() => {});
      this._unsub = null;
    }
  }

  _subscribe() {
    if (this._unsub || !this.isConnected) return;
    this._unsub = this._hass.connection.subscribeMessage(
      (data) => {
        // While the installation restarts the last picture stays.
        if (data.loaded || !this._data) this._data = data;
        this._signature = "";
        this._render();
        if (this._dialog) this._dialog.update(this._hass, this._texts, this._data);
      },
      { type: "heizkreispilot/subscribe" },
    );
    this._unsub.catch(() => {
      this._unsub = null;
      this._data = { loaded: false };
      this._render();
    });
  }

  _sections() {
    const wanted = this._config.sections;
    return Array.isArray(wanted) && wanted.length ? wanted : ["rooms", "radiators", "plant"];
  }

  _watch() {
    const ids = [];
    const data = this._data;
    for (const room of data.rooms) {
      ids.push(room.climate, room.phase, room.target, room.decision, ...((room.settings || {}).windows || []));
    }
    for (const pump of data.pumps) ids.push(pump.status, pump.entity, ...pump.valves);
    ids.push(data.problem, data.outdoor, data.flow);
    return ids.filter(Boolean);
  }

  _render() {
    const hass = this._hass;
    const data = this._data;
    const t = this._texts.t;
    if (!data) {
      this._paint(`<div class="note">${esc(t.loading)}</div>`, "loading");
      return;
    }
    if (!data.loaded) {
      this._paint(`<div class="note">${esc(t.missing)}</div>`, "missing");
      return;
    }
    const now = Date.now();
    const parts = this._watch().map((id) => {
      const s = hass.states[id];
      return s ? `${s.state}|${s.last_updated}` : "";
    });
    const waiting = Object.entries(this._pending).map(([k, v]) => `${k}${v.value}`);
    const signature = [
      parts.join(";"), waiting.join(";"), Math.floor(now / 30000),
      Object.entries(this._optimistic).map(([k, v]) => `${k}${v.boost}${v.until > now}`).join(";"),
    ].join("#");
    if (signature === this._signature) return;
    if (this.pressed) { this.stale = true; return; }
    this._signature = signature;

    const sections = this._sections();
    const tiles = (rooms) => `<div class="grid">${rooms.map((r) => this._tile(r)).join("")}</div>`;
    const byName = (a, b) => a.name.localeCompare(b.name);
    let html = this._badges();
    if (sections.includes("rooms")) {
      const keys = Object.keys(data.circuits);
      for (const key of keys) {
        const rooms = data.rooms.filter((r) => r.kind === "floor" && r.circuit === key).sort(byName);
        if (rooms.length) {
          html += `<h2>${esc(keys.length > 1 ? data.circuits[key] : t.rooms)}</h2>${tiles(rooms)}`;
        }
      }
    }
    if (sections.includes("radiators")) {
      const rooms = data.rooms.filter((r) => r.kind === "radiator").sort(byName);
      if (rooms.length) html += `<h2>${esc(t.radiators)}</h2>${tiles(rooms)}`;
    }
    if (sections.includes("plant")) html += `<h2>${esc(t.plant)}</h2>${this._plant()}`;
    this._paint(html);
  }

  _paint(html) {
    this.shadowRoot.innerHTML = `<style>${STYLE}</style><div class="wrap">${html}</div>`;
  }

  _problems() {
    const state = this._data.problem && this._hass.states[this._data.problem];
    return state && state.state === "on" ? Number(state.attributes.count) || 1 : 0;
  }

  _pumpNow(pump) {
    const hass = this._hass;
    const t = this._texts.t;
    const wanted = pump.status && hass.states[pump.status];
    const open = pump.valves.filter((id) => hass.states[id] && hass.states[id].state === "on").length;
    let value = "–";
    if (wanted && !["unknown", "unavailable"].includes(wanted.state)) {
      value = pump.kind === "pressure" ? this._texts.head(wanted.state) : wanted.state === "on" ? t.on : t.off;
    } else if (pump.kind === "pressure") {
      const set = hass.states[pump.entity];
      if (set && !Number.isNaN(Number(set.state))) value = this._texts.head(set.state);
    }
    return { value, open };
  }

  _badges() {
    const data = this._data;
    const hass = this._hass;
    const t = this._texts.t;
    const badge = (label, value, tone = "", action = "") =>
      `<${action ? `button data-act="${action}"` : "div"} class="badge ${tone}"><span>${esc(label)}</span><b>${esc(value)}</b></${action ? "button" : "div"}>`;
    const problems = this._problems();
    let html = badge(t.control, data.active ? t.controlOn : t.controlOff);
    html += badge(t.fault, problems ? `${problems} ${t.open}` : t.none, problems ? "bad" : "ok", problems ? "repairs" : "");
    for (const pump of data.pumps) html += badge(pump.name, this._pumpNow(pump).value);
    for (const [field, label] of [["outdoor", t.outdoor], ["flow", t.flow]]) {
      const state = data[field] && hass.states[data[field]];
      if (state && !Number.isNaN(Number(state.state))) html += badge(label, this._texts.temp(state.state));
    }
    return `<div class="badges">${html}</div>`;
  }

  _tile(room) {
    const t = this._texts.t;
    const info = roomState(this._hass, this._texts, room, this._optimistic[room.id]);
    const pending = this._pending[room.climate];
    const target = pending ? pending.value : info.target;
    const settings = room.settings;
    const usable = settings && !settings.reference;
    let chips = "";
    if (usable && !info.off) {
      chips += info.boost
        ? `<button class="chip on" data-act="resume" data-room="${esc(room.id)}">${icon("fire")}${esc(t.boostOff)}</button>`
        : `<button class="chip" data-act="boost" data-room="${esc(room.id)}">${icon("fire")}${esc(t.boost)}</button>`;
      if (info.held && !info.boost) {
        chips += `<button class="chip" data-act="resume" data-room="${esc(room.id)}">${icon("restore")}${esc(t.backToPlan)}</button>`;
      }
    }
    if (info.open) chips += `<span class="chip cool">${icon("window-open-variant")}${esc(t.windowOpen)}</span>`;
    if (info.next && !info.off) chips += `<span class="chip time">${esc(info.next)}</span>`;
    if (this._data.admin) {
      chips += `<button class="more" data-act="room" data-room="${esc(room.id)}">${esc(t.settings)} ›</button>`;
    }
    const control = info.off || target === undefined || target === null ? "" : `
      <div class="ctl">
        <button data-act="temp" data-room="${esc(room.id)}" data-delta="-1">−</button>
        <div class="val ${pending ? "pending" : ""}">${esc(this._texts.temp(target))}</div>
        <button data-act="temp" data-room="${esc(room.id)}" data-delta="1">+</button>
      </div>`;
    return `<div class="tile">
      <div class="row">
        <div class="ico ${info.tone}">${icon(room.kind === "floor" ? "heating-coil" : "radiator")}</div>
        <div class="grow"><div class="name">${esc(room.name)}</div>
          <div class="state ${info.tone}">${esc(info.line || "–")}</div></div>
        <div class="big">${esc(this._texts.temp(info.current).replace(" °C", ""))}<small> °C</small></div>
      </div>${control}
      <div class="chips">${chips}</div></div>`;
  }

  _plant() {
    const data = this._data;
    const t = this._texts.t;
    let html = "";
    for (const pump of data.pumps) {
      const now = this._pumpNow(pump);
      html += `<div class="tile slim"><div class="ico heat">${icon("pump")}</div>
        <div class="grow"><div class="name">${esc(pump.name)}</div>
        <div class="state">${esc(t.valvesOpen.replace("{n}", now.open))}</div></div>
        <div class="v">${esc(now.value)}</div></div>`;
    }
    const night = data.setback;
    html += `<div class="tile slim"><div class="ico night">${icon("weather-night")}</div>
      <div class="grow"><div class="name">${esc(t.setback)}</div>
      <div class="state">${night ? `${esc(night.start)} – ${esc(night.end)}` : esc(t.noSetback)}</div></div>
      <div class="v">${night ? `−${esc(this._texts.temp(night.delta))}` : ""}</div></div>`;
    const more = data.admin
      ? `<button class="more" data-act="plant">${esc(t.details)} ›</button>` : "";
    html += `<div class="tile slim"><div class="ico ${data.active ? "ok" : ""}">${icon(data.active ? "check" : "eye-outline")}</div>
      <div class="grow"><div class="name">${esc(t.control)}</div>
      <div class="state">${esc(data.active ? t.controlOn : t.controlOff)}</div></div>${more}</div>`;
    return `<div class="grid">${html}</div>`;
  }

  _room(id) {
    return this._data.rooms.find((room) => room.id === id);
  }

  _click(event) {
    const target = event.target.closest("[data-act]");
    if (!target) return;
    const act = target.dataset.act;
    const room = target.dataset.room && this._room(target.dataset.room);
    if (act === "temp" && room) this._nudge(room, Number(target.dataset.delta));
    else if (act === "boost" && room) this._boost(room, true);
    else if (act === "resume" && room) this._boost(room, false);
    else if (act === "room" && room) this._open("room", room.id);
    else if (act === "plant") this._open("plant");
    else if (act === "repairs") fire("/config/repairs");
  }

  /* Several taps become one command a moment after the last one. */
  _nudge(room, direction) {
    const state = this._hass.states[room.climate];
    if (!state) return;
    const attrs = state.attributes;
    const step = Math.max(Number(attrs.target_temp_step) || 0.5, 0.5);
    const waiting = this._pending[room.climate];
    const from = waiting ? waiting.value : Number(attrs.temperature);
    const low = Number(attrs.min_temp ?? 5);
    const high = Number(attrs.max_temp ?? 35);
    const value = Math.min(high, Math.max(low, Math.round((from + direction * step) / step) * step));
    if (waiting) clearTimeout(waiting.timer);
    const entry = { value: Math.round(value * 10) / 10 };
    entry.timer = setTimeout(() => {
      // The integration decides: a fixed room keeps the value, one with a
      // plan holds it for a while.
      this._hass.callService("heizkreispilot", "set_temperature", {
        entity_id: room.climate, temperature: entry.value,
      }).catch(() => {});
      // Shown until the thermostat reports the new value.
      entry.timer = setTimeout(() => {
        if (this._pending[room.climate] === entry) delete this._pending[room.climate];
        this._render();
      }, 4000);
    }, 900);
    this._pending[room.climate] = entry;
    this._render();
  }

  _boost(room, start) {
    this._optimistic[room.id] = { boost: start, until: Date.now() + 6000 };
    this._hass.callService("heizkreispilot", start ? "boost" : "resume", { entity_id: [room.climate] })
      .catch(() => {});
    this._render();
    setTimeout(() => this._render(), 6100);
  }

  _open(kind, id) {
    if (this._dialog) this._dialog.close();
    this._dialog = new Dialog(this, kind, id);
    this._dialog.update(this._hass, this._texts, this._data);
  }
}

/* One overlay for a room or for the installation. Changes collect in a draft
   and are stored with "Save"; boost and heating on/off act at once. */
class Dialog {
  constructor(card, kind, id) {
    this.card = card;
    this.kind = kind;
    this.id = id;
    this.draft = null;
    this.base = null;
    this.view = "main";
    this.message = null;
    this.busy = false;
    this.edit = null;
    this.filter = "";
    this.copy = { from: null, to: [] };
    this.host = document.createElement("div");
    this.host.className = "hp-root";
    this.root = this.host.attachShadow({ mode: "open" });
    this.root.addEventListener("click", (event) => this.click(event));
    this.root.addEventListener("change", (event) => this.change(event));
    this.root.addEventListener("input", (event) => this.input(event));
    holdWhilePressed(this.root, this, () => this.render());
    this.key = (event) => event.key === "Escape" && this.close();
    window.addEventListener("keydown", this.key);
    document.body.appendChild(this.host);
  }

  close() {
    window.removeEventListener("keydown", this.key);
    this.host.remove();
    if (this.card._dialog === this) this.card._dialog = null;
  }

  get room() {
    return this.data.rooms.find((room) => room.id === this.id);
  }

  source() {
    if (this.kind === "plant") {
      const pumps = {};
      for (const pump of this.data.pumps) {
        if (pump.kind !== "pressure") continue;
        pumps[pump.key] = Object.fromEntries(PUMP_FIELDS.map((f) => [f, pump[f] ?? (f === "deadband" ? 0.3 : null)]));
      }
      return {
        active: this.data.active, handover: false, pumps,
        setback: clone(this.data.setback) || { start: "22:00", end: "06:00", delta: 0 },
      };
    }
    const room = this.room;
    const settings = room.settings || {};
    const draft = Object.fromEntries(RULE_FIELDS.map((f) => [f, clone(settings[f])]));
    if (draft.home === null) {
      const state = this.hass.states[room.climate];
      draft.home = state && Number(state.attributes.temperature) ? Number(state.attributes.temperature) : 21;
    }
    return draft;
  }

  update(hass, texts, data) {
    this.hass = hass;
    this.texts = texts;
    const fresh = this.data !== data;
    this.data = data;
    if (!data || !data.loaded || (this.kind === "room" && !this.room)) {
      if (!this.draft) this.close();
      return;
    }
    if (!this.draft) {
      this.base = this.source();
      this.draft = clone(this.base);
    } else if (fresh) {
      // The installation changed: what was not touched follows.
      const base = this.source();
      if (same(this.draft, this.base)) this.draft = clone(base);
      this.base = base;
    }
    // HA reports every change of any entity; only those shown here matter.
    const seen = this.card._watch().map((id) => {
      const state = hass.states[id];
      return state ? `${state.state}|${state.last_updated}` : "";
    }).join(";");
    if (!fresh && seen === this.seen) return;
    this.seen = seen;
    const active = this.root.activeElement;
    if (!fresh && active && active.tagName === "INPUT") return;
    if (this.pressed) { this.stale = true; return; }
    this.render();
  }

  get dirty() {
    return !same(this.draft, this.base);
  }

  render() {
    const body = this.root.querySelector(".body");
    const scroll = body ? body.scrollTop : 0;
    const t = this.texts.t;
    const title = this.kind === "plant" ? t.plant : this.room.name;
    let sub = "";
    if (this.kind === "room") {
      const info = roomState(this.hass, this.texts, this.room);
      sub = [this.texts.temp(info.current), info.line].filter(Boolean).join(" · ");
    }
    const content = this.kind === "plant" ? this.plant() : this.rules();
    let foot = "";
    if (this.dirty || this.busy || this.message) {
      const msg = this.busy ? t.saving : this.message ? this.message.text : "";
      const tone = this.message ? this.message.tone : "";
      foot = `<div class="foot"><div class="msg ${tone}">${esc(msg)}</div>
        ${this.dirty ? `<button class="btn flat" data-act="discard" ${this.busy ? "disabled" : ""}>${esc(t.discard)}</button>
        <button class="btn main" data-act="save" ${this.busy ? "disabled" : ""}>${esc(t.save)}</button>` : ""}</div>`;
    }
    this.root.innerHTML = `<style>${STYLE}</style>
      <div class="shade" data-act="shade"><div class="dialog">
        <div class="bar"><div class="grow"><div class="title">${esc(title)}</div>
          ${sub ? `<div class="sub">${esc(sub)}</div>` : ""}</div>
          <button class="x" data-act="close" aria-label="close">${icon("close")}</button></div>
        <div class="body">${content}</div>${foot}</div></div>`;
    const next = this.root.querySelector(".body");
    if (next) next.scrollTop = scroll;
  }

  step(scope, field, value, options) {
    const { step = 0.5, min = 5, max = 35, show } = options;
    const text = show ? show(value) : this.texts.temp(value);
    return `<div class="step">
      <button data-act="step" data-scope="${scope}" data-field="${field}" data-step="${-step}" data-min="${min}" data-max="${max}">−</button>
      <span>${esc(text)}</span>
      <button data-act="step" data-scope="${scope}" data-field="${field}" data-step="${step}" data-min="${min}" data-max="${max}">+</button></div>`;
  }

  line(label, control, hint = "") {
    return `<div class="line"><div class="l">${esc(label)}${hint ? `<small>${esc(hint)}</small>` : ""}</div>${control}</div>`;
  }

  head(name, tone, title, side = "") {
    return `<div class="gh"><div class="ico ${tone}">${icon(name)}</div>${esc(title)}${side ? `<small>${esc(side)}</small>` : ""}</div>`;
  }

  mins(value) {
    const t = this.texts.t;
    if (!value) return t.never;
    return value % 60 === 0 && value >= 120 ? `${value / 60} ${t.hours.split(" ")[1]}` : `${value} min`;
  }

  /* ---- a room ---- */

  rules() {
    const t = this.texts.t;
    const room = this.room;
    const settings = room.settings;
    const d = this.draft;
    const state = this.hass.states[room.climate];
    const own = room.kind === "floor" && state && (state.attributes.hvac_modes || []).includes("off");
    const link = `<div class="group"><button class="link" data-act="setup">${esc(t.bindings)}<span>›</span></button></div>`;
    if (settings && settings.reference) {
      return `<div class="group"><div class="hint" style="padding-top:11px">${esc(t.external.replace("{e}", this.label(settings.reference)))}</div></div>${link}`;
    }
    if (this.view === "contacts") return this.contacts();
    if (this.view === "triggers" || this.view === "devices") return this.picker(this.view);
    const info = roomState(this.hass, this.texts, room, this.card._optimistic[room.id]);

    const persons = Object.keys(this.hass.states).filter((id) => id.startsWith("person.")).sort();
    const people = d.people || [];
    const tracked = people.length > 0 || Boolean(settings && settings.home_signal);
    let temperature = this.head("thermometer", "heat", t.temperature);
    if (own) {
      temperature += this.line(t.heatRoom, `<button class="tog ${state.state !== "off" ? "on" : ""}" data-act="power"></button>`);
    }
    temperature += this.line(tracked ? t.atHome : t.atHomeAlways, this.step("rule", "home", d.home, {}));
    if (persons.length || people.length) {
      temperature += `<div class="line" style="border-bottom:0"><div class="l">${esc(t.people)}<small>${esc(t.peopleHint)}</small></div></div>
        <div class="pick">${[...new Set([...persons, ...people])].map((id) =>
          `<button class="chip ${people.includes(id) ? "sel" : ""}" data-act="person" data-id="${esc(id)}">${esc(this.label(id))}</button>`).join("")}</div>`;
    }
    if (tracked) {
      temperature += this.line(t.nobody, this.step("rule", "away", d.away ?? d.home - 3, {}));
      temperature += this.line(t.afterMinutes, this.step("rule", "delay", d.delay ?? 30, {
        step: 5, min: 0, max: 1440, show: (v) => `${v} min`,
      }));
    }
    temperature += this.line(t.handHold, this.step("rule", "override_minutes", d.override_minutes || 0, {
      step: 30, min: 0, max: 1440, show: (v) => this.mins(v),
    }), d.override_minutes ? t.handHoldHint : t.handHoldOff);
    const planned = tracked || (d.slots || []).length > 0
      || Boolean(d.device || (settings && (settings.schedule || settings.manual)));
    temperature += `<div class="hint" style="padding-top:8px">${esc(planned
      ? t.tilePlan.replace("{n}", this.mins(d.override_minutes || 120)) : t.tileFixed)}</div>`;

    const deviceState = d.device ? this.hass.states[d.device] : null;
    let device = this.head("power-plug", "heat", t.device,
      d.device ? (deviceOn(d.device, deviceState) ? t.on : t.off) : "");
    if (d.device) {
      device += `<div class="pick" style="padding-top:11px">
        <button class="chip sel" data-act="device" data-id="">${esc(this.label(d.device))} ✕</button></div>`;
      device += this.line(t.deviceTemp, this.step("rule", "device_temp", d.device_temp ?? Math.min(35, d.home + 2), {}));
      const timed = Boolean(d.device_start || d.device_end);
      device += this.line(t.deviceWindow,
        `<button class="tog ${timed ? "on" : ""}" data-act="device-window"></button>`, t.deviceWindowHint);
      if (timed) {
        device += `<div class="line"><div class="l">${esc(t.from)}</div>
          <input type="time" data-scope="rule" data-field="device_start" value="${esc(d.device_start || "")}">
          <div>${esc(t.to)}</div><input type="time" data-scope="rule" data-field="device_end" value="${esc(d.device_end || "")}"></div>`;
      }
    } else device += `<div class="hint" style="padding-top:11px">${esc(t.noDevice)}</div>`;
    device += `<div class="hint"${d.device ? ' style="padding-top:8px"' : ""}>${esc(t.deviceHint)}</div>`;
    device += `<button class="add" data-act="devices">＋ ${esc(t.chooseDevice)}</button>`;

    let boost = this.head("fire", "heat", t.boost, t.boostHint);
    if (!settings) boost += `<div class="hint">${esc(t.firstSave)}</div>`;
    else {
      if (info.boost) {
        const left = info.report.boost_remaining_minutes;
        boost += this.line(left ? t.boostRunning.replace("{n}", left) : t.boost,
          `<button class="btn flat" data-act="boost" data-minutes="0">${esc(t.stop)}</button>`);
      }
      boost += `<div class="btns">${[[30, t.minutes], [60, t.hour], [120, t.hours]].map(([n, label]) =>
        `<button class="btn" data-act="boost" data-minutes="${n}">${esc(label)}</button>`).join("")}</div>`;
      boost += this.line(t.boostTemp, this.step("rule", "boost_temp", d.boost_temp ?? Math.min(35, d.home + 2), {}));
      boost += this.line(t.boostDefault, this.step("rule", "boost_minutes", d.boost_minutes ?? 60, {
        step: 15, min: 15, max: 240, show: (v) => `${v} min`,
      }));
      boost += d.boost
        ? `<div class="line"><div class="l">${esc(t.trigger)}</div></div><div class="pick">
          <button class="chip sel" data-act="trigger" data-id="">${esc(this.label(d.boost))} ✕</button></div>
          <div class="hint">${esc(t.triggerHint)}</div>`
        : `<div class="hint" style="padding-top:11px">${esc(t.noTrigger)}</div>`;
      boost += `<button class="add" data-act="triggers">＋ ${esc(t.chooseTrigger)}</button>`;
    }

    let times = this.head("clock-outline", "night", t.times, t.week);
    if (settings && settings.schedule) {
      times += `<div class="hint">${esc(t.fromSchedule.replace("{e}", this.label(settings.schedule)))}</div>`;
    } else times += this.week();

    const windows = d.windows || [];
    const openNow = windows.some((id) => this.hass.states[id] && this.hass.states[id].state === "on");
    let airing = this.head("window-closed-variant", "cool", t.windows,
      windows.length ? (openNow ? t.windowOpen : t.closed) : "");
    airing += windows.length
      ? `<div class="pick">${windows.map((id) =>
        `<button class="chip sel" data-act="contact" data-id="${esc(id)}">${esc(this.label(id))} ✕</button>`).join("")}</div>`
      : `<div class="hint">${esc(t.noContact)}</div>`;
    airing += `<button class="add" data-act="contacts">＋ ${esc(t.chooseContact)}</button>`;
    if (windows.length) {
      airing += this.line(t.airing, this.step("rule", "window_temp", d.window_temp ?? 12, {}));
      airing += this.line(t.airingAfter, this.step("rule", "window_minutes", d.window_minutes ?? 1, {
        step: 1, min: 0, max: 30, show: (v) => `${v} min`,
      }));
    }
    return `<div class="group">${temperature}</div><div class="group">${device}</div><div class="group">${boost}</div>
      <div class="group">${times}</div><div class="group">${airing}</div>${link}`;
  }

  label(id) {
    const state = this.hass.states[id];
    return (state && state.attributes.friendly_name) || id;
  }

  week() {
    const t = this.texts.t;
    const d = this.draft;
    const slots = d.slots || [];
    let html = "";
    if (slots.length) {
      // Days with the same course share one bar.
      const rows = [];
      for (let day = 0; day < 7; day += 1) {
        const segments = daySegments(slots, day);
        const last = rows[rows.length - 1];
        if (last && same(last.segments, segments)) last.days.push(DAYS[day]);
        else rows.push({ days: [DAYS[day]], segments });
      }
      html += `<div class="week">${rows.map((row) => `<div class="wr"><div>${esc(this.texts.days(row.days))}</div>
        <div class="track">${row.segments.map((s) => {
          const width = ((s.to - s.from) / 1440) * 100;
          return `<div class="seg" style="left:${(s.from / 1440) * 100}%;width:${width}%">${width > 9 ? esc(this.texts.one.format(s.value)) : ""}</div>`;
        }).join("")}</div></div>`).join("")}
        <div class="scale"><div></div><div><span>0</span><span>6</span><span>12</span><span>18</span><span>24 ${esc(t.clock)}</span></div></div></div>`;
    }
    slots.forEach((item, index) => {
      html += this.edit === index ? this.editor(item) : `<button class="slot" data-act="edit" data-index="${index}">
        <span class="d">${esc(this.texts.days(item.days))}</span><span class="t">${esc(item.start)} – ${esc(item.end)}</span>
        <b>${esc(this.texts.temp(item.temperature))}</b>${icon("pencil")}</button>`;
    });
    if (slots.length < 24 && this.edit === null) {
      html += `<button class="add" data-act="slot-add">＋ ${esc(t.addTime)}</button>`;
    }
    html += `<div class="hint" style="padding-top:8px">${esc(t.otherwise.replace("{t}", this.texts.temp(d.home)))}</div>`;
    return html;
  }

  editor(item) {
    const t = this.texts.t;
    return `<div class="edit">
      <div class="pick" style="padding-top:11px">${DAYS.map((day, i) =>
        `<button class="chip ${item.days.includes(day) ? "sel" : ""}" data-act="day" data-day="${day}">${esc(t.days[i])}</button>`).join("")}</div>
      <div class="line"><div class="l">${esc(t.from)}</div><input type="time" data-scope="slot" data-field="start" value="${esc(item.start)}">
        <div>${esc(t.to)}</div><input type="time" data-scope="slot" data-field="end" value="${esc(item.end)}"></div>
      ${this.line(t.temperature, this.step("slot", "temperature", item.temperature, {}))}
      <div class="line"><button class="btn danger" data-act="slot-remove">${esc(t.remove)}</button><div class="l"></div>
        <button class="btn flat" data-act="slot-done">${esc(t.done)}</button></div></div>`;
  }

  contacts() {
    const t = this.texts.t;
    const chosen = this.draft.windows || [];
    const filter = this.filter.toLowerCase();
    const all = Object.keys(this.hass.states).filter((id) =>
      id.startsWith("binary_sensor.") && (chosen.includes(id)
        || CONTACTS.includes(this.hass.states[id].attributes.device_class)));
    const shown = [...new Set([...chosen, ...all])]
      .map((id) => ({ id, name: this.label(id) }))
      .filter((e) => !filter || e.name.toLowerCase().includes(filter) || e.id.includes(filter))
      .sort((a, b) => a.name.localeCompare(b.name));
    return `<div class="group">${this.head("window-closed-variant", "cool", t.chooseContact)}
      <div class="line"><input type="search" data-act="filter" placeholder="${esc(t.search)}" value="${esc(this.filter)}"></div>
      <div class="list">${shown.map((e) => `<button class="slot" data-act="contact" data-id="${esc(e.id)}">
        <span class="check ${chosen.includes(e.id) ? "on" : ""}">${chosen.includes(e.id) ? icon("check") : ""}</span>
        <span class="t">${esc(e.name)}</span></button>`).join("")}</div>
      <div class="line"><div class="l"></div><button class="btn flat" data-act="view" data-view="main">${esc(t.done)}</button></div></div>`;
  }

  /* One entity for a rule: the boost trigger or the device that brings comfort. */
  picker(view) {
    const t = this.texts.t;
    const device = view === "devices";
    const chosen = device ? this.draft.device : this.draft.boost;
    const domains = device ? DEVICES : SIGNALS;
    // What the installation switches itself is neither a trigger nor a device.
    const own = new Set([...this.data.rooms.flatMap((room) => room.valves || [room.valve]), ...this.data.pumps.map((pump) => pump.entity)]);
    const all = Object.keys(this.hass.states).filter((id) =>
      id === chosen || (domains.includes(id.split(".")[0]) && !own.has(id)));
    const shown = all.map((id) => ({ id, name: this.label(id) }))
      .sort((a, b) => (b.id === chosen) - (a.id === chosen) || a.name.localeCompare(b.name));
    const head = device ? this.head("power-plug", "heat", t.chooseDevice) : this.head("fire", "heat", t.chooseTrigger);
    return `<div class="group">${head}
      <div class="hint">${esc(device ? t.devicePick : t.triggerHint)}</div>
      <div class="line"><input type="search" data-act="filter" placeholder="${esc(t.search)}" value="${esc(this.filter)}"></div>
      <div class="list">${shown.map((e) => `<button class="slot" data-act="${device ? "device" : "trigger"}" data-id="${esc(e.id)}">
        <span class="check ${e.id === chosen ? "on" : ""}">${e.id === chosen ? icon("check") : ""}</span>
        <span class="t">${esc(e.name)}<small>${esc(e.id)}</small></span></button>`).join("")}</div>
      <div class="line"><div class="l"></div><button class="btn flat" data-act="view" data-view="main">${esc(t.done)}</button></div></div>`;
  }

  /* ---- the installation ---- */

  plant() {
    const t = this.texts.t;
    const data = this.data;
    const d = this.draft;
    if (this.view === "copy") return this.copyView();
    const problems = this.card._problems();
    let operation = this.head(d.active ? "check" : "eye-outline", d.active ? "ok" : "", t.operation);
    operation += this.line(t.activeControl, `<button class="tog ${d.active ? "on" : ""}" data-act="active"></button>`, t.observeOnly);
    if (d.active && !data.active) {
      operation += `<button class="slot" data-act="handover"><span class="check ${d.handover ? "on" : ""}">${d.handover ? icon("check") : ""}</span>
        <span class="t">${esc(t.handover)}</span></button>`;
    }
    operation += this.line(t.faults, problems
      ? `<button class="btn flat badline" data-act="repairs">${problems} ${esc(t.open)} ›</button>`
      : `<div class="okline">${esc(t.none)}</div>`);

    const night = d.setback;
    let setback = this.head("weather-night", "night", t.setback);
    setback += this.line(t.lowerBy, this.step("setback", "delta", night.delta, {
      step: 0.5, min: 0, max: 10, show: (v) => (v ? this.texts.temp(v) : t.noSetback),
    }));
    if (night.delta) {
      setback += `<div class="line"><div class="l">${esc(t.from)}</div>
        <input type="time" data-scope="setback" data-field="start" value="${esc(night.start)}">
        <div>${esc(t.to)}</div><input type="time" data-scope="setback" data-field="end" value="${esc(night.end)}"></div>`;
    }

    let pumps = "";
    for (const pump of data.pumps) {
      const now = this.card._pumpNow(pump);
      let html = this.head("pump", "heat", pump.name);
      const set = this.hass.states[pump.entity];
      const at = pump.kind === "pressure" && set && !Number.isNaN(Number(set.state))
        ? t.atPump.replace("{v}", this.texts.head(set.state)) : "";
      html += `<div class="line"><div class="l">${esc(t.now)}<small>${esc(t.valvesOpen.replace("{n}", now.open))}</small></div>
        <div style="text-align:right"><b style="font-weight:500">${esc(now.value)}</b>
        ${at ? `<small style="display:block;color:var(--hp-sub);font-size:12.5px">${esc(at)}</small>` : ""}</div></div>`;
      const p = d.pumps[pump.key];
      if (p) {
        const scope = `pump:${pump.key}`;
        const head = (v) => this.texts.head(v);
        html += this.line(t.headMin, this.step(scope, "head_min", p.head_min, { step: 0.1, min: 0.1, max: 50, show: head }));
        html += this.line(t.perValve, this.step(scope, "head_per_valve", p.head_per_valve, { step: 0.05, min: 0, max: 5, show: head }));
        html += this.line(t.headMax, this.step(scope, "head_max", p.head_max, { step: 0.1, min: 0.1, max: 50, show: head }));
        html += this.line(t.nightMax, this.step(scope, "night_head_max", p.night_head_max, { step: 0.1, min: 0.1, max: 50, show: head }));
        html += `<div class="line"><div class="l">${esc(t.night)}</div>
          <input type="time" data-scope="${esc(scope)}" data-field="night_start" value="${esc(p.night_start)}">
          <div>${esc(t.to)}</div><input type="time" data-scope="${esc(scope)}" data-field="night_end" value="${esc(p.night_end)}"></div>`;
        html += this.line(t.deadband, this.step(scope, "deadband", p.deadband, { step: 0.05, min: 0.1, max: 2, show: head }));
      }
      pumps += `<div class="group">${html}</div>`;
    }

    let all = this.head("home-outline", "", t.allRooms);
    all += this.line(t.resumeAll, `<button class="btn flat" data-act="resume-all">${esc(t.backToPlan)}</button>`, t.resumeAllHint);
    all += this.line(t.copyTimes, `<button class="btn flat" data-act="view" data-view="copy">${esc(t.copy)}</button>`, t.copyHint);
    return `<div class="group">${operation}</div><div class="group">${setback}</div>${pumps}
      <div class="group">${all}</div>
      <div class="group"><button class="link" data-act="setup">${esc(t.setup)}<span>›</span></button></div>`;
  }

  copyView() {
    const t = this.texts.t;
    const rooms = this.data.rooms.filter((r) => r.settings && !r.settings.reference && !r.settings.schedule)
      .sort((a, b) => a.name.localeCompare(b.name));
    const sources = rooms.filter((r) => (r.settings.slots || []).length);
    const from = this.copy.from;
    const targets = rooms.filter((r) => r.id !== from);
    let html = this.head("content-copy", "", t.copyTimes);
    html += `<div class="hint">${esc(t.copyFrom)}</div><div class="pick">${sources.map((r) =>
      `<button class="chip ${from === r.id ? "sel" : ""}" data-act="copy-from" data-id="${esc(r.id)}">${esc(r.name)}</button>`).join("") || "–"}</div>`;
    if (from) {
      html += `<div class="hint">${esc(t.copyTo)}</div><div class="list">${targets.map((r) =>
        `<button class="slot" data-act="copy-to" data-id="${esc(r.id)}">
          <span class="check ${this.copy.to.includes(r.id) ? "on" : ""}">${this.copy.to.includes(r.id) ? icon("check") : ""}</span>
          <span class="t">${esc(r.name)}</span></button>`).join("")}</div>
        <button class="add" data-act="copy-all">${esc(t.allOthers)}</button>`;
    }
    html += `<div class="line"><button class="btn flat" data-act="view" data-view="main">${esc(t.discard)}</button><div class="l"></div>
      <button class="btn main" data-act="copy-run" ${from && this.copy.to.length && !this.busy ? "" : "disabled"}>${esc(t.copy)}</button></div>`;
    return `<div class="group">${html}</div>`;
  }

  /* ---- events ---- */

  scope(name) {
    if (name === "rule") return this.draft;
    if (name === "setback") return this.draft.setback;
    if (name === "slot") return this.draft.slots[this.edit];
    if (name.startsWith("pump:")) return this.draft.pumps[name.slice(5)];
    return null;
  }

  toggle(list, id) {
    const next = (list || []).filter((item) => item !== id);
    if (next.length === (list || []).length) next.push(id);
    return next;
  }

  click(event) {
    const target = event.target.closest("[data-act]");
    if (!target) return;
    const act = target.dataset.act;
    if (act === "shade") {
      if (event.target === target && !this.dirty) this.close();
      return;
    }
    const d = this.draft;
    const data = target.dataset;
    this.message = null;
    if (act === "close") { this.close(); return; }
    if (act === "step") {
      const object = this.scope(data.scope);
      const fallback = {
        away: d.home - 3, delay: 30, boost_temp: Math.min(35, d.home + 2), boost_minutes: 60,
        device_temp: Math.min(35, d.home + 2),
        window_temp: 12, window_minutes: 1, override_minutes: 0,
      }[data.field];
      const step = Number(data.step);
      const digits = Math.abs(step) < 0.1 ? 2 : 1;
      const from = Number(object[data.field] ?? fallback ?? 0);
      const value = Math.min(Number(data.max), Math.max(Number(data.min), from + step));
      object[data.field] = Number(value.toFixed(digits));
      // No hold at all is the same as none entered.
      if (data.field === "override_minutes" && !object[data.field]) object[data.field] = null;
    } else if (act === "person") {
      d.people = this.toggle(d.people, data.id);
      if (d.people.length && d.away === null) { d.away = d.home - 3; d.delay = d.delay ?? 30; }
      if (!d.people.length) d.people = null;
    } else if (act === "contact") {
      d.windows = this.toggle(d.windows, data.id);
      if (d.windows.length && d.window_temp === null) { d.window_temp = 12; d.window_minutes = 1; }
      if (!d.windows.length) d.windows = null;
    } else if (act === "contacts") { this.view = "contacts"; this.filter = "";
    } else if (act === "trigger") {
      // One trigger per room; a tap on the chosen one takes it away.
      d.boost = data.id && data.id !== d.boost ? data.id : null;
      this.view = "main";
    } else if (act === "triggers" || act === "devices") { this.view = act; this.filter = "";
    } else if (act === "device") {
      // One device per room; the ✕ takes it away with all that belongs to it.
      d.device = data.id && data.id !== d.device ? data.id : null;
      if (!d.device) { d.device_temp = null; d.device_start = null; d.device_end = null; }
      else if (d.device_temp === null) d.device_temp = Math.min(35, d.home + 2);
      this.view = "main";
    } else if (act === "device-window") {
      const timed = Boolean(d.device_start || d.device_end);
      d.device_start = timed ? null : "20:00";
      d.device_end = timed ? null : "22:00";
    } else if (act === "view") { this.view = data.view;
    } else if (act === "edit") { this.finishSlot(); this.edit = Number(data.index);
    } else if (act === "slot-add") {
      d.slots = d.slots || [];
      d.slots.push({ days: DAYS.slice(0, 5), start: "06:00", end: "08:00", temperature: d.home });
      this.edit = d.slots.length - 1;
    } else if (act === "day") {
      const item = d.slots[this.edit];
      const days = this.toggle(item.days, data.day);
      item.days = DAYS.filter((day) => days.includes(day));
    } else if (act === "slot-remove") {
      d.slots.splice(this.edit, 1);
      if (!d.slots.length) d.slots = null;
      this.edit = null;
    } else if (act === "slot-done") { this.finishSlot();
    } else if (act === "boost") { this.boost(Number(data.minutes));
    } else if (act === "power") {
      const state = this.hass.states[this.room.climate];
      this.hass.callService("climate", state.state === "off" ? "turn_on" : "turn_off", { entity_id: this.room.climate })
        .catch(() => {});
    } else if (act === "active") { d.active = !d.active; d.handover = false;
    } else if (act === "handover") { d.handover = !d.handover;
    } else if (act === "repairs") { this.close(); fire("/config/repairs"); return;
    } else if (act === "setup") { this.close(); fire(SETTINGS_PATH); return;
    } else if (act === "resume-all") {
      this.hass.callService("heizkreispilot", "resume", {}).catch(() => {});
      this.message = { text: this.texts.t.saved, tone: "ok" };
    } else if (act === "copy-from") { this.copy = { from: data.id, to: [] };
    } else if (act === "copy-to") { this.copy.to = this.toggle(this.copy.to, data.id);
    } else if (act === "copy-all") {
      this.copy.to = this.data.rooms.filter((r) => r.settings && !r.settings.reference
        && !r.settings.schedule && r.id !== this.copy.from).map((r) => r.id);
    } else if (act === "copy-run") { this.runCopy(); return;
    } else if (act === "discard") { this.draft = clone(this.base); this.edit = null;
    } else if (act === "save") { this.save(); return; }
    this.render();
  }

  /* A slot without a day or with equal times cannot be stored: it is dropped. */
  finishSlot() {
    if (this.edit === null || !this.draft.slots) { this.edit = null; return; }
    const item = this.draft.slots[this.edit];
    if (item && (!item.days.length || item.start === item.end)) {
      this.message = {
        text: this.texts.t.errors[item.days.length ? "invalid_time" : "invalid_days"], tone: "err",
      };
      return;
    }
    this.edit = null;
  }

  change(event) {
    const target = event.target;
    if (target.type !== "time" || !target.value) return;
    const object = this.scope(target.dataset.scope);
    object[target.dataset.field] = target.value.slice(0, 5);
    this.message = null;
    this.render();
  }

  input(event) {
    const target = event.target;
    if (target.dataset.act !== "filter") return;
    this.filter = target.value;
    const chosen = this.view === "triggers" ? [this.draft.boost]
      : this.view === "devices" ? [this.draft.device] : this.draft.windows || [];
    const filter = this.filter.toLowerCase();
    for (const row of this.root.querySelectorAll(".list .slot")) {
      const text = `${row.textContent} ${row.dataset.id}`.toLowerCase();
      row.style.display = !filter || text.includes(filter) || chosen.includes(row.dataset.id) ? "" : "none";
    }
  }

  boost(count) {
    const room = this.room;
    const data = { entity_id: [room.climate] };
    if (count) data.minutes = count;
    this.card._optimistic[room.id] = { boost: count > 0, until: Date.now() + 6000 };
    this.hass.callService("heizkreispilot", count ? "boost" : "resume", data).catch(() => {});
    this.card._render();
  }

  error(err) {
    const t = this.texts.t;
    const code = (err && err.code) || "fallback";
    const text = (t.errors[code] || t.errors.fallback).replace("{d}", (err && err.message) || "");
    this.message = { text, tone: "err" };
  }

  async send(message) {
    this.busy = true;
    this.message = null;
    this.render();
    try {
      await this.hass.callWS({ type: "heizkreispilot/save", ...message });
      this.message = { text: this.texts.t.saved, tone: "ok" };
      return true;
    } catch (err) {
      this.error(err);
      return false;
    } finally {
      this.busy = false;
      this.render();
    }
  }

  async save() {
    this.finishSlot();
    if (this.edit !== null) { this.render(); return; }
    const d = this.draft;
    if (this.kind === "plant") {
      const message = {};
      if (!same(d.setback, this.base.setback)) message.setback = d.setback.delta ? d.setback : null;
      const pumps = {};
      for (const [key, values] of Object.entries(d.pumps)) {
        if (!same(values, this.base.pumps[key])) pumps[key] = values;
      }
      if (Object.keys(pumps).length) message.pumps = pumps;
      if (d.active !== this.base.active) { message.active = d.active; message.handover = d.handover; }
      if (await this.send(message)) { this.base = clone(d); this.render(); }
      return;
    }
    const patch = {};
    for (const field of RULE_FIELDS) {
      if (!same(d[field], this.base[field])) patch[field] = d[field];
    }
    if (!this.room.settings) patch.home = d.home;
    if (await this.send({ rooms: { [this.id]: patch } })) { this.base = clone(d); this.render(); }
  }

  async runCopy() {
    const source = this.data.rooms.find((r) => r.id === this.copy.from);
    const rooms = Object.fromEntries(this.copy.to.map((id) => [id, { slots: source.settings.slots }]));
    if (await this.send({ rooms })) {
      this.view = "main";
      this.copy = { from: null, to: [] };
      this.render();
    }
  }
}

/* Home Assistant replaces the element registry while it starts. A card defined
   before that is unknown afterwards ("Custom element doesn't exist"), so the
   card waits for HA's own root element. Dashboards add a card as soon as its
   element is defined. */
const TAG = "heizkreispilot-card";
Promise.race(["home-assistant", "hc-main"].map((root) => customElements.whenDefined(root))).then(() => {
  if (!window.customElements.get(TAG)) window.customElements.define(TAG, HeizkreispilotCard);
});
window.customCards = window.customCards || [];
if (!window.customCards.some((card) => card.type === TAG)) {
  window.customCards.push({
    type: TAG,
    name: "HeizkreisPilot",
    description: "Alle Räume, Boost, Zeiten, Fenster und die Anlage in einer Karte.",
    documentationURL: "https://github.com/joker1501/ha-heizkreispilot",
  });
}
