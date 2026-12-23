// Run with: node --test tests/card/syr-local-card.test.mjs
import assert from "node:assert/strict";
import { beforeEach, test } from "node:test";

const elements = new Map();
globalThis.window = globalThis;
globalThis.customElements = {
  get: (name) => elements.get(name),
  define: (name, element) => elements.set(name, element),
};
globalThis.HTMLElement = class {
  attachShadow() {
    this.shadowRoot = {
      innerHTML: "",
      activeElement: null,
      addEventListener() {},
      querySelectorAll: () => [],
    };
  }
};

await import("../../custom_components/syr_local/frontend/syr-local-card.js");
const Card = elements.get("syr-local-card");

const ONLINE = {
  salt_weeks: ["5", "w"],
  salt_kg: ["8.0", "kg"],
  flow_lph: ["120", "L/h"],
  remaining_capacity_l: ["1215", "L"],
  total_water_l: ["583939", "L"],
  regeneration_running: ["off"],
  resin_percent: ["60", "%"],
  pressure_bar: ["4.8", "bar"],
  last_regeneration: [new Date(Date.now() - 3 * 86400000).toISOString()],
  regeneration_count: ["391"],
  status: ["unknown"],
  alarm: ["unknown"],
};
const OFFLINE = Object.fromEntries(Object.keys(ONLINE).map((key) => [key, ["unavailable"]]));
const UNKNOWN = Object.fromEntries(Object.keys(ONLINE).map((key) => [key, ["unknown"]]));

function makeHass(devices) {
  const hass = {
    language: "en",
    entities: {},
    states: {},
    formatEntityState: ({ state, attributes }) =>
      [state, attributes.unit_of_measurement].filter(Boolean).join(" "),
    callWS: () => Promise.reject(new Error("no recorder")),
  };
  for (const [device, readings] of Object.entries(devices)) {
    for (const [key, [state, unit]] of Object.entries(readings)) {
      const id = `sensor.${device}_${key}`;
      hass.entities[id] = {
        entity_id: id,
        device_id: device,
        platform: "syr_local",
        translation_key: key,
      };
      hass.states[id] = {
        state,
        attributes: unit && state !== "unavailable" ? { unit_of_measurement: unit } : {},
      };
    }
  }
  return hass;
}

function makeCard(readings, device = "a") {
  const card = new Card();
  card.setConfig({ device });
  card.hass = makeHass({ [device]: readings });
  return card;
}

const markup = (card) => card.shadowRoot.innerHTML.split("<ha-card>")[1];

/** Every text on the card, mapped to whether it is dimmed. */
function texts(card) {
  const leaves = markup(card).matchAll(/<(?:div|span)([^>]*)>([^<]*)<\/(?:div|span)>/g);
  return Object.fromEntries(
    [...leaves]
      .filter(([, , text]) => text.trim())
      .map(([, attrs, text]) => [text.trim(), /class="[^"]*\bstale\b/.test(attrs)]),
  );
}

const pill = (card) => markup(card).match(/<div class="pill[^]*?<\/ha-icon>\s*([^<]*?)\s*<\/div>/)[1];

const READINGS = [
  "60 %",
  "1215 L soft water left",
  "8.0 kg",
  "≈ 5 weeks left",
  "120 L/h",
  "3 days ago",
  "4.8 bar",
  "391 regenerations",
  "583.9 m³ total",
];

function assertReadings(card, { stale }) {
  const shown = texts(card);
  for (const text of READINGS) assert.equal(shown[text], stale, text);
}

function assertNoReadings(card) {
  const shown = texts(card);
  for (const text of READINGS) assert.ok(!(text in shown), text);
}

function memoryStorage() {
  const items = new Map();
  return {
    getItem: (key) => items.get(key) ?? null,
    setItem: (key, value) => items.set(key, String(value)),
  };
}

function useStorage(storage) {
  Object.defineProperty(globalThis, "localStorage", { configurable: true, ...storage });
}

beforeEach(() => useStorage({ value: memoryStorage() }));

test("online readings are shown undimmed", () => {
  const card = makeCard(ONLINE);
  assert.equal(pill(card), "Ready");
  assertReadings(card, { stale: false });
});

test("offline shows the last known readings dimmed, and recovery replaces them", () => {
  const card = makeCard(ONLINE);
  card.hass = makeHass({ a: OFFLINE });
  assert.equal(pill(card), "Offline");
  assertReadings(card, { stale: true });
  assert.match(markup(card), /class="bar\s+stale"[^]*?width:60%/);

  card.hass = makeHass({ a: { ...ONLINE, salt_kg: ["7.5", "kg"] } });
  assert.equal(pill(card), "Ready");
  const shown = texts(card);
  assert.equal(shown["7.5 kg"], false);
  assert.ok(!("8.0 kg" in shown));
  assert.ok(!Object.values(shown).includes(true));
});

test("going offline during a regeneration stops every animation", () => {
  const card = makeCard({ ...ONLINE, regeneration_running: ["on"] });
  assert.equal(pill(card), "Regenerating");
  assert.match(markup(card), /class="bar busy/);
  assert.match(markup(card), /class="spin"/);

  card.hass = makeHass({ a: OFFLINE });
  assert.equal(pill(card), "Offline");
  assert.doesNotMatch(markup(card), /class="bar busy/);
  assert.doesNotMatch(markup(card), /class="spin"/);
});

test("alarm and status banners are never shown while offline", () => {
  const card = makeCard({ ...ONLINE, alarm: ["A1"], status: ["Refill salt"] });
  assert.equal(pill(card), "Alarm");
  assert.match(markup(card), /A1/);
  assert.match(markup(card), /Refill salt/);

  card.hass = makeHass({ a: OFFLINE });
  assert.equal(pill(card), "Offline");
  assert.doesNotMatch(markup(card), /A1|Refill salt/);

  card.hass = makeHass({ a: ONLINE });
  card.hass = makeHass({ a: OFFLINE });
  assert.doesNotMatch(markup(card), /A1|Refill salt/);
});

test("unknown clears a reading for good", () => {
  const card = makeCard(ONLINE);
  card.hass = makeHass({ a: UNKNOWN });
  assertNoReadings(card);
  card.hass = makeHass({ a: OFFLINE });
  assert.equal(pill(card), "Offline");
  assertNoReadings(card);
  assertNoReadings(makeCard(OFFLINE));
});

test("a page opened while offline shows the stored readings", () => {
  makeCard(ONLINE);
  const card = makeCard(OFFLINE);
  assert.equal(pill(card), "Offline");
  assertReadings(card, { stale: true });
});

test("readings never move to another device", () => {
  const card = makeCard(ONLINE);
  const offline = makeHass({ a: OFFLINE, b: OFFLINE });
  card.hass = offline;

  card.setConfig({ device: "b" });
  assert.equal(pill(card), "Offline");
  assertNoReadings(card);
  assertNoReadings(makeCard(OFFLINE, "b"));

  card.setConfig({ device: "a" });
  assertReadings(card, { stale: true });
});

test("missing or corrupt storage does not break the card", () => {
  const throws = () => {
    throw new Error("denied");
  };
  for (const storage of [
    { get: throws },
    { value: { getItem: throws, setItem: throws } },
    { value: undefined },
    ...["{", "null", "7", '"x"', '{"salt_kg":null}'].map((text) => ({
      value: { ...memoryStorage(), getItem: () => text },
    })),
  ]) {
    useStorage(storage);
    const card = makeCard(OFFLINE);
    assert.equal(pill(card), "Offline");
    card.hass = makeHass({ a: ONLINE });
    assertReadings(card, { stale: false });
    card.hass = makeHass({ a: OFFLINE });
    assertReadings(card, { stale: true });
  }
});
