/* What the dashboard card shows for a room, checked without a browser:
   node tests/card_display.js */
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const file = path.join(__dirname, "..", "custom_components", "heizkreispilot", "frontend", "heizkreispilot-card.js");
const sandbox = {
  HTMLElement: class {},
  customElements: { whenDefined: () => new Promise(() => {}), get: () => undefined, define: () => {} },
  Intl, Date, JSON, Math, Number, String, Object, Array, Set, Promise, setTimeout, console,
};
sandbox.window = sandbox;
const card = vm.runInNewContext(
  `${fs.readFileSync(file, "utf8")}\n;({ roomState, Texts, deviceOn, TEXT, RULE_FIELDS })`, sandbox, { filename: file },
);

const beamer = "input_boolean.szenebeamer";
const living = {
  name: "Wohnzimmer", target: "climate.wohnzimmer", home: 22,
  device: beamer, device_temp: 24, device_start: "20:00", device_end: "22:00",
};
const room = (settings) => ({
  id: "room_w", climate: "climate.wohnzimmer", phase: "sensor.phase", target: "sensor.target",
  decision: null, settings,
});

/* The room on a Monday at the given time with the device and phase as told. */
function shown(settings, clock, phase, device = "on", language = "de") {
  const hass = {
    locale: { language }, config: { time_zone: "Europe/Vienna" },
    states: {
      "climate.wohnzimmer": { state: "heat", attributes: { temperature: 24, current_temperature: 23.1, hvac_action: "idle" } },
      "sensor.phase": { state: phase, attributes: {} },
      "sensor.target": { state: "24", attributes: {} },
    },
  };
  if (settings.device) hass.states[settings.device] = { state: device, attributes: { friendly_name: "Szene Beamer" } };
  const texts = new card.Texts(hass);
  texts.now = () => ({ day: 0, minute: Number(clock.slice(0, 2)) * 60 + Number(clock.slice(3)) });
  return card.roomState(hass, texts, room(settings));
}

// Every field of the device rule can be edited in the card.
for (const field of ["device", "device_temp", "device_start", "device_end"]) {
  assert.ok(card.RULE_FIELDS.includes(field), field);
}
assert.deepEqual(Object.keys(card.TEXT.de).sort(), Object.keys(card.TEXT.en).sort());
assert.deepEqual(Object.keys(card.TEXT.de.errors).sort(), Object.keys(card.TEXT.en.errors).sort());

// An existing profile: the projector scene brings 24 °C from 20:00 to 22:00.
let tile = shown(living, "21:00", "device");
assert.equal(tile.line, "Gerätekomfort: Szene Beamer bis 22:00 · warm genug");
assert.equal(tile.next, "22:00 → 22,0");
assert.equal(shown(living, "21:00", "device", "on", "en").line, "Device comfort: Szene Beamer until 22:00 · warm enough");

// Switched on before its time: comfort starts with the window.
tile = shown(living, "19:30", "home");
assert.equal(tile.line, "Zuhause · warm genug");
assert.equal(tile.next, "20:00 → 24,0");

// Off, or nobody home: only the times of the room count.
const timed = { ...living, slots: [{ days: ["mon"], start: "21:00", end: "23:00", temperature: 23 }] };
assert.equal(shown(living, "21:00", "home", "off").next, null);
assert.equal(shown(timed, "20:30", "home", "off").next, "21:00 → 23,0");
assert.equal(shown(timed, "20:30", "away").next, "21:00 → 23,0");

// When the device window ends, the time window of the room goes on.
assert.equal(shown(timed, "21:30", "device").next, "22:00 → 23,0");
assert.equal(shown(timed, "22:30", "schedule").next, "23:00 → 22,0");

// Without a time window comfort lasts as long as the device runs.
const always = { ...living, device_start: undefined, device_end: undefined };
tile = shown(always, "15:00", "device");
assert.equal(tile.line, "Gerätekomfort: Szene Beamer · warm genug");
assert.equal(tile.next, null);
assert.equal(shown({ ...timed, device_start: undefined, device_end: undefined }, "20:30", "device").next, null);

// A window past midnight ends on the next day.
const late = { ...living, device_start: "22:00", device_end: "02:00" };
assert.equal(shown(late, "23:00", "device").next, "Di 02:00 → 22,0");
assert.equal(shown(late, "01:00", "device").next, "02:00 → 22,0");

// A player is on unless it is off; everything else has to be on.
const player = { ...always, device: "media_player.tv" };
assert.equal(shown(player, "15:00", "device", "playing").line, "Gerätekomfort: Szene Beamer · warm genug");
for (const [id, state, on] of [
  ["media_player.tv", "playing", true], ["media_player.tv", "idle", true], ["media_player.tv", "on", true],
  ["media_player.tv", "off", false], ["media_player.tv", "standby", false], ["media_player.tv", "unavailable", false],
  ["switch.tv", "on", true], ["switch.tv", "off", false], ["light.tv", "unavailable", false],
]) assert.equal(card.deviceOn(id, { state }), on, `${id} ${state}`);
assert.equal(card.deviceOn("switch.tv", undefined), false);

console.log("card display ok");
