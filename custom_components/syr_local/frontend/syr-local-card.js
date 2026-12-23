/*
 * SYR Local card: one compact, read-only overview of a SYR water softener.
 *
 * Served and loaded by the SYR Local integration; no separate install needed.
 * Entities are found through the device and their translation keys, so renamed
 * entity IDs keep working.
 *
 *   type: custom:syr-local-card
 *   device: <device id>        # optional, defaults to the first SYR Local device
 *   name: Water softener       # optional
 *   salt_warning_weeks: 3      # optional
 *   show_graph: true           # optional, hourly water use for the last 24 h
 */

const DOMAIN = "syr_local";
const HOUR_MS = 60 * 60 * 1000;
const STATS_REFRESH_MS = 10 * 60 * 1000;
const STORAGE_PREFIX = "syr-local-card:v1:";
const EMPTY_STATES = new Set(["unknown", "unavailable", ""]);

const DEFAULTS = { salt_warning_weeks: 3, show_graph: true };

// Card texts per language; numbers, units and relative times come from Intl and HA.
const STRINGS = {
  en: {
    no_device: "No SYR Local device found. Set up the SYR Local integration first.",
    default_title: "SYR water softener",
    offline: "Offline",
    alarm: "Alarm",
    regenerating: "Regenerating",
    ready: "Ready",
    waiting: "Waiting",
    resin: "Resin",
    soft_water_left: "{value} soft water left",
    salt: "Salt",
    weeks_left: "≈ {value} weeks left",
    weeks_left_one: "≈ {value} week left",
    flow: "Flow",
    today: "Today",
    last_regeneration: "Last regen",
    pressure: "Pressure",
    regenerations: "{value} regenerations",
    regenerations_one: "{value} regeneration",
    total: "{value} total",
    graph_title: "Water per hour, last 24 h",
    editor_device: "Device (optional, defaults to the first SYR Local device)",
    editor_name: "Name (optional)",
    editor_salt_warning_weeks: "Warn when salt lasts this many weeks or less",
    editor_show_graph: "Show hourly water use (last 24 h)",
    weeks: "weeks",
  },
  de: {
    no_device: "Kein SYR-Local-Gerät gefunden. Richte zuerst die SYR-Local-Integration ein.",
    default_title: "SYR Enthärtungsanlage",
    offline: "Offline",
    alarm: "Alarm",
    regenerating: "Regeneration läuft",
    ready: "Bereit",
    waiting: "Wartet",
    resin: "Harz",
    soft_water_left: "noch {value} Weichwasser",
    salt: "Salz",
    weeks_left: "reicht ≈ {value} Wochen",
    weeks_left_one: "reicht ≈ {value} Woche",
    flow: "Durchfluss",
    today: "Heute",
    last_regeneration: "Letzte Regen.",
    pressure: "Druck",
    regenerations: "{value} Regenerationen",
    regenerations_one: "{value} Regeneration",
    total: "{value} gesamt",
    graph_title: "Wasser pro Stunde, letzte 24 h",
    editor_device: "Gerät (optional, sonst das erste SYR-Local-Gerät)",
    editor_name: "Name (optional)",
    editor_salt_warning_weeks: "Warnen, wenn das Salz höchstens so viele Wochen reicht",
    editor_show_graph: "Stündlichen Wasserverbrauch anzeigen (letzte 24 h)",
    weeks: "Wochen",
  },
};

function language(hass) {
  return hass?.locale?.language || hass?.language || "en";
}

function localize(hass, key, value) {
  const strings = STRINGS[language(hass).split("-")[0]] || STRINGS.en;
  const text = strings[key] ?? STRINGS.en[key] ?? key;
  return value === undefined ? text : text.replace("{value}", value);
}

function esc(value) {
  return String(value ?? "").replace(
    /[&<>"']/g,
    (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c],
  );
}

/** Attributes that make an element open an entity's dialog; none without an entity. */
function action(entityId) {
  return entityId ? `data-entity="${esc(entityId)}" role="button" tabindex="0"` : "";
}

/** Map translation keys to entity IDs for one SYR Local device. */
function findEntities(hass, deviceId) {
  const own = Object.values(hass.entities || {}).filter((e) => e.platform === DOMAIN);
  const device = deviceId || own.find((e) => e.device_id)?.device_id;
  const entities = {};
  for (const entry of own) {
    if (entry.device_id === device && entry.translation_key) {
      entities[entry.translation_key] = entry.entity_id;
    }
  }
  return { device, entities };
}

function relativeTime(date, language) {
  const seconds = (date.getTime() - Date.now()) / 1000;
  const units = [
    ["day", 86400],
    ["hour", 3600],
    ["minute", 60],
  ];
  const format = new Intl.RelativeTimeFormat(language, { numeric: "auto" });
  for (const [unit, size] of units) {
    if (Math.abs(seconds) >= size) return format.format(Math.round(seconds / size), unit);
  }
  return format.format(0, "minute");
}

/** Last known readings of a device, so a page opened while it is offline can show them. */
function loadLastKnown(device) {
  if (!device) return {};
  try {
    const parsed = JSON.parse(localStorage.getItem(STORAGE_PREFIX + device));
    return parsed && typeof parsed === "object" && !Array.isArray(parsed) ? { ...parsed } : {};
  } catch (_err) {
    return {};
  }
}

function saveLastKnown(device, readings) {
  if (!device) return;
  try {
    localStorage.setItem(STORAGE_PREFIX + device, JSON.stringify(readings));
  } catch (_err) {
    // Storage blocked or full: the readings still last until the page is closed.
  }
}

function toMillis(value) {
  return typeof value === "number" ? value : Date.parse(value);
}

class SyrLocalCard extends HTMLElement {
  constructor() {
    super();
    this.attachShadow({ mode: "open" });
    this.shadowRoot.addEventListener("click", (ev) => this._activate(ev));
    this.shadowRoot.addEventListener("keydown", (ev) => {
      if (ev.key === "Enter" || ev.key === " ") this._activate(ev);
    });
    this._stats = null;
    this._statsFor = null;
    this._statsReq = 0;
    this._renderKey = null;
    this._lastKnown = {};
  }

  static getStubConfig() {
    return {};
  }

  static getConfigElement() {
    return document.createElement("syr-local-card-editor");
  }

  setConfig(config) {
    if (!config || typeof config !== "object") throw new Error("Invalid configuration");
    this._config = { ...DEFAULTS, ...config };
    this._renderKey = null;
    this._stats = null;
    this._statsFor = null;
    this._statsReq++;
    this._update();
  }

  set hass(hass) {
    this._hass = hass;
    this._update();
  }

  getCardSize() {
    return this._config?.show_graph ? 5 : 4;
  }

  getGridOptions() {
    return { columns: 12, min_columns: 6 };
  }

  connectedCallback() {
    this._timer = setInterval(() => this._loadStats(), STATS_REFRESH_MS);
  }

  disconnectedCallback() {
    clearInterval(this._timer);
  }

  _update() {
    if (!this._hass || !this._config) return;
    const { device, entities } = findEntities(this._hass, this._config.device);
    if (device !== this._device) this._lastKnown = loadLastKnown(device);
    this._device = device;
    this._entities = entities;
    this._rememberReadings();

    const total = entities.total_water_l ?? null;
    if (this._statsFor !== total) {
      this._statsFor = total;
      this._stats = null;
      this._loadStats();
    }

    // Only rebuild the DOM when something visible changed (hass updates often).
    const key = JSON.stringify([
      this._config,
      this._language(),
      this._title(),
      Object.values(entities).map((id) => {
        const stateObj = this._hass.states[id];
        return [id, stateObj?.state, stateObj?.attributes?.unit_of_measurement];
      }),
      this._lastKnown,
      this._stats,
      Math.floor(Date.now() / 60000),
      this._hass.themes?.darkMode,
    ]);
    if (key === this._renderKey) return;
    this._renderKey = key;

    // Rendering replaces the DOM, so hand keyboard focus to the matching new element.
    const focused = this.shadowRoot.activeElement;
    this._render();
    if (focused) {
      [...this.shadowRoot.querySelectorAll("[data-entity]")]
        .find(
          (el) =>
            el.dataset.entity === focused.dataset.entity && el.classList[0] === focused.classList[0],
        )
        ?.focus({ preventScroll: true });
    }
  }

  /** Today's water use always; the hourly series only when the graph is shown. */
  async _loadStats() {
    const req = ++this._statsReq;
    const id = this._entities?.total_water_l;
    if (!this._hass || !id) return;
    // Recorder hours are UTC hours; local time arithmetic would slip across DST changes.
    const startMs = Math.floor(Date.now() / HOUR_MS) * HOUR_MS - 23 * HOUR_MS;
    const unit = this._hass.config?.unit_system?.volume === "gal" ? "gal" : "L";
    let stats;
    try {
      const [today, hourly] = await Promise.all([
        this._hass.callWS({
          type: "recorder/statistic_during_period",
          statistic_id: id,
          calendar: { period: "day" },
          types: ["change"],
          units: { volume: unit },
        }),
        this._config.show_graph
          ? this._hass.callWS({
              type: "recorder/statistics_during_period",
              start_time: new Date(startMs).toISOString(),
              period: "hour",
              statistic_ids: [id],
              types: ["change"],
              units: { volume: unit },
            })
          : null,
      ]);
      const rows = hourly?.[id] || [];
      let hours = null;
      if (rows.length) {
        const byHour = new Map(rows.map((row) => [toMillis(row.start), row.change]));
        hours = Array.from({ length: 24 }, (_, i) => {
          const at = startMs + i * HOUR_MS;
          return { at, volume: Math.max(0, byHour.get(at) ?? 0) };
        });
      }
      stats = { hours, today: today?.change ?? null, unit };
    } catch (_err) {
      // Recorder unavailable or no statistics yet: show "—" and hide the graph quietly.
      stats = null;
    }
    if (req !== this._statsReq) return;
    this._stats = stats;
    this._renderKey = null;
    this._update();
  }

  _state(key) {
    const id = this._entities[key];
    return id ? this._hass.states[id] : undefined;
  }

  /** Keep valid readings, forget cleared ones, and leave the rest while unavailable. */
  _rememberReadings() {
    const readings = { ...this._lastKnown };
    for (const key of Object.keys(this._entities)) {
      const stateObj = this._state(key);
      if (stateObj?.state === "unknown") {
        delete readings[key];
      } else if (stateObj && !EMPTY_STATES.has(stateObj.state)) {
        readings[key] = {
          state: stateObj.state,
          formatted: this._formatState(stateObj),
          unit: stateObj.attributes?.unit_of_measurement ?? null,
        };
      }
    }
    if (JSON.stringify(readings) === JSON.stringify(this._lastKnown)) return;
    this._lastKnown = readings;
    saveLastKnown(this._device, readings);
  }

  _isStale(key) {
    return this._state(key)?.state === "unavailable" && Boolean(this._lastKnown[key]);
  }

  /** The current reading, or the last known one while the entity is unavailable. */
  _reading(key) {
    const state = this._state(key)?.state;
    if (state === undefined || state === "unknown" || state === "") return undefined;
    return this._lastKnown[key];
  }

  _number(key) {
    const value = parseFloat(this._reading(key)?.state);
    return Number.isFinite(value) ? value : null;
  }

  _format(key) {
    return this._reading(key)?.formatted ?? "—";
  }

  _formatState(stateObj) {
    return this._hass.formatEntityState
      ? this._hass.formatEntityState(stateObj)
      : `${stateObj.state} ${stateObj.attributes.unit_of_measurement ?? ""}`.trim();
  }

  _formatNumber(value, digits = 0) {
    return new Intl.NumberFormat(this._language(), { maximumFractionDigits: digits }).format(value);
  }

  _language() {
    return language(this._hass);
  }

  _t(key, value) {
    return localize(this._hass, key, value);
  }

  /** Translate with a count, using the singular text when it displays as 1. */
  _tCount(key, count) {
    const rounded = Math.round(count);
    return this._t(rounded === 1 ? `${key}_one` : key, this._formatNumber(rounded));
  }

  _activate(ev) {
    const target = ev.target.closest("[data-entity]");
    if (!target) return;
    ev.preventDefault();
    this._moreInfo(target.dataset.entity);
  }

  _moreInfo(entityId) {
    this.dispatchEvent(
      new CustomEvent("hass-more-info", { detail: { entityId }, bubbles: true, composed: true }),
    );
  }

  _title() {
    if (this._config.name) return this._config.name;
    const device = this._hass.devices?.[this._device];
    return device?.name_by_user || device?.name || this._t("default_title");
  }

  _status() {
    const e = this._entities;
    const states = Object.values(e)
      .map((id) => this._hass.states[id]?.state)
      .filter((state) => state !== undefined);
    const regen = this._state("regeneration_running")?.state;
    const alarm = this._state("alarm");
    const entity = e.regeneration_running;
    if (
      !states.length ||
      (states.some((state) => state === "unavailable") && states.every((state) => EMPTY_STATES.has(state)))
    ) {
      return { label: this._t("offline"), tone: "off", icon: "mdi:lan-disconnect", entity };
    }
    if (alarm && !EMPTY_STATES.has(alarm.state)) {
      return { label: this._t("alarm"), tone: "error", icon: "mdi:alert", entity: e.alarm };
    }
    if (regen === "on") {
      return { label: this._t("regenerating"), tone: "info", icon: "mdi:autorenew", spin: true, entity };
    }
    // Without a regeneration entity, any reported value shows that the device is up.
    if (regen === "off" || (!regen && states.some((state) => !EMPTY_STATES.has(state)))) {
      return { label: this._t("ready"), tone: "ok", icon: "mdi:check-circle", entity: entity ?? e.status };
    }
    return { label: this._t("waiting"), tone: "off", icon: "mdi:clock-outline", entity };
  }

  _render() {
    if (!this._device || !Object.keys(this._entities).length) {
      this.shadowRoot.innerHTML = `${STYLE}<ha-card><div class="empty">
        ${esc(this._t("no_device"))}</div></ha-card>`;
      return;
    }
    const e = this._entities;
    const status = this._status();
    const regenerating = this._state("regeneration_running")?.state === "on";
    const alarm = this._state("alarm");
    const alarmText = alarm && !EMPTY_STATES.has(alarm.state) ? alarm.state : null;
    const note = this._state("status");
    const noteText =
      note && !EMPTY_STATES.has(note.state) && note.state !== alarmText ? note.state : null;

    const resin = this._number("resin_percent");
    const weeks = this._number("salt_weeks");
    const warn = this._config.salt_warning_weeks;
    const saltTone = weeks === null ? "" : weeks <= 1 ? "error" : weeks <= warn ? "warning" : "";

    const lastRegen = this._reading("last_regeneration");
    const lastRegenDate = lastRegen ? new Date(lastRegen.state) : null;
    const lastRegenText =
      lastRegenDate && !isNaN(lastRegenDate) ? relativeTime(lastRegenDate, this._language()) : "—";

    const total = this._number("total_water_l");
    const totalText =
      total !== null && this._reading("total_water_l").unit === "L"
        ? `${this._formatNumber(total / 1000, 1)} m³`
        : this._format("total_water_l");
    const count = this._number("regeneration_count");
    const today = this._stats?.today;
    const stale = (key) => (this._isStale(key) ? "stale" : "");

    const stats = [
      { key: "flow_lph", label: this._t("flow"), value: this._format("flow_lph"), dim: stale("flow_lph") },
      {
        key: "total_water_l",
        label: this._t("today"),
        value: today === null || today === undefined ? "—" : `${this._formatNumber(today)} ${this._stats.unit}`,
      },
      {
        key: "last_regeneration",
        label: this._t("last_regeneration"),
        value: lastRegenText,
        dim: stale("last_regeneration"),
      },
    ];
    if (this._number("pressure_bar") !== null) {
      stats.push({
        key: "pressure_bar",
        label: this._t("pressure"),
        value: this._format("pressure_bar"),
        dim: stale("pressure_bar"),
      });
    }

    const footer = [];
    if (count !== null) {
      footer.push(
        `<span class="count ${stale("regeneration_count")}" ${action(e.regeneration_count)}>
          ${esc(this._tCount("regenerations", count))}</span>`,
      );
    }
    if (total !== null) {
      footer.push(
        `<span class="total ${stale("total_water_l")}" ${action(e.total_water_l)}>
          ${esc(this._t("total", totalText))}</span>`,
      );
    }

    this.shadowRoot.innerHTML = `${STYLE}
      <ha-card>
        <div class="header">
          <div class="badge"><ha-icon icon="mdi:water-opacity"></ha-icon></div>
          <div class="title">${esc(this._title())}</div>
          <div class="pill ${status.tone}" ${action(status.entity)}>
            <ha-icon class="${status.spin ? "spin" : ""}" icon="${status.icon}"></ha-icon>
            ${esc(status.label)}
          </div>
        </div>

        ${
          alarmText
            ? `<div class="alarm" ${action(e.alarm)}>
                 <ha-icon icon="mdi:alert"></ha-icon>${esc(alarmText)}</div>`
            : ""
        }
        ${
          noteText
            ? `<div class="status-note" ${action(e.status)}>
                 <ha-icon icon="mdi:information-outline"></ha-icon>${esc(noteText)}</div>`
            : ""
        }

        <div class="tiles">
          <div class="tile" ${action(e.resin_percent)}>
            <div class="label"><ha-icon icon="mdi:cylinder"></ha-icon>${esc(this._t("resin"))}</div>
            <div class="value ${stale("resin_percent")}">${esc(this._format("resin_percent"))}</div>
            <div class="bar ${regenerating ? "busy" : stale("resin_percent")}">
              <div style="width:${resin === null ? 0 : Math.min(100, Math.max(0, resin))}%"></div>
            </div>
            <div class="sub ${stale("remaining_capacity_l")}" ${action(e.remaining_capacity_l)}>
              ${
                this._number("remaining_capacity_l") === null
                  ? "—"
                  : esc(this._t("soft_water_left", this._format("remaining_capacity_l")))
              }</div>
          </div>
          <div class="tile ${saltTone}" ${action(e.salt_kg)}>
            <div class="label"><ha-icon icon="mdi:shaker-outline"></ha-icon>${esc(this._t("salt"))}</div>
            <div class="value ${stale("salt_kg")}">${esc(this._format("salt_kg"))}</div>
            <div class="sub ${stale("salt_weeks")}" ${action(e.salt_weeks)}>
              ${weeks === null ? "—" : esc(this._tCount("weeks_left", weeks))}</div>
          </div>
        </div>

        <div class="stats">
          ${stats
            .map(
              (s) => `<div class="stat" ${action(e[s.key])}>
                <div class="label">${esc(s.label)}</div>
                <div class="value ${s.dim ?? ""}">${esc(s.value)}</div></div>`,
            )
            .join("")}
        </div>

        ${this._config.show_graph && this._stats?.hours ? this._graph() : ""}

        ${footer.length ? `<div class="footer">${footer.join("")}</div>` : ""}
      </ha-card>`;
  }

  _graph() {
    const { hours, unit } = this._stats;
    const max = Math.max(...hours.map((h) => h.volume), 1);
    const sum = hours.reduce((acc, h) => acc + h.volume, 0);
    const timeFormat = new Intl.DateTimeFormat(this._language(), { hour: "2-digit", minute: "2-digit" });
    const bars = hours
      .map((h) => {
        const tooltip = `${timeFormat.format(h.at)} · ${this._formatNumber(h.volume)} ${unit}`;
        return h.volume > 0
          ? `<div style="height:${((h.volume / max) * 100).toFixed(1)}%" title="${esc(tooltip)}"></div>`
          : `<div class="zero" title="${esc(tooltip)}"></div>`;
      })
      .join("");
    return `<div class="graph" ${action(this._entities.total_water_l)}>
        <div class="graph-head"><span>${esc(this._t("graph_title"))}</span>
          <span class="sum">${esc(this._formatNumber(sum))} ${unit}</span></div>
        <div class="bars" aria-hidden="true">${bars}</div>
      </div>`;
  }
}

const STYLE = `<style>
  :host {
    --syr-accent: var(--info-color, #039be5);
    --syr-ok: var(--success-color, #43a047);
    --syr-warning: var(--warning-color, #ffa600);
    --syr-error: var(--error-color, #db4437);
    --syr-tile-background: rgba(127, 127, 127, 0.08);
    --syr-hover: rgba(127, 127, 127, 0.14);
  }
  ha-card {
    padding: 16px; display: flex; flex-direction: column; gap: 12px; container-type: inline-size;
  }
  [data-entity] { cursor: pointer; border-radius: 4px; }
  [data-entity]:focus-visible { outline: 2px solid var(--syr-accent); outline-offset: 2px; }
  ha-icon { --mdc-icon-size: 18px; }
  .empty { color: var(--secondary-text-color); }
  .stale { opacity: 0.62; }

  .header { display: flex; align-items: center; gap: 12px; }
  .badge {
    width: 36px; height: 36px; border-radius: 50%; display: grid; place-items: center; flex-shrink: 0;
    color: var(--syr-accent); background: color-mix(in srgb, var(--syr-accent) 18%, transparent);
  }
  .badge ha-icon { --mdc-icon-size: 22px; }
  .title {
    flex: 1; min-width: 0; font-size: 16px; font-weight: 500; color: var(--primary-text-color);
    white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .pill {
    display: flex; align-items: center; gap: 4px; padding: 4px 10px; border-radius: 999px; flex-shrink: 0;
    font-size: 12px; font-weight: 500; --tone: var(--secondary-text-color);
    color: var(--tone); background: color-mix(in srgb, var(--tone) 15%, transparent);
  }
  .pill.ok { --tone: var(--syr-ok); }
  .pill.info { --tone: var(--syr-accent); }
  .pill.error { --tone: var(--syr-error); }
  .pill ha-icon { --mdc-icon-size: 16px; }
  .spin { animation: spin 2s linear infinite; }
  @keyframes spin { to { transform: rotate(360deg); } }

  .alarm, .status-note {
    display: flex; align-items: center; gap: 8px; padding: 8px 12px; border-radius: 8px;
  }
  .alarm {
    color: var(--syr-error); background: color-mix(in srgb, var(--syr-error) 12%, transparent);
    font-weight: 500;
  }
  .status-note {
    font-size: 13px; color: var(--primary-text-color);
    background: color-mix(in srgb, var(--syr-accent) 10%, transparent);
  }
  .status-note ha-icon { color: var(--syr-accent); }

  .tiles { display: grid; grid-template-columns: 1fr 1fr; gap: 8px; }
  .tile {
    padding: 10px 12px; border-radius: 12px; background: var(--syr-tile-background);
    display: flex; flex-direction: column; gap: 4px; min-width: 0;
  }
  .tile.warning { background: color-mix(in srgb, var(--syr-warning) 16%, transparent); }
  .tile.error { background: color-mix(in srgb, var(--syr-error) 16%, transparent); }
  .tile .value { font-size: 22px; font-weight: 500; color: var(--primary-text-color); }
  .label {
    display: flex; align-items: center; gap: 4px; font-size: 12px;
    color: var(--secondary-text-color);
  }
  .label ha-icon { --mdc-icon-size: 16px; }
  .sub { font-size: 12px; color: var(--secondary-text-color); }
  .bar { height: 6px; border-radius: 3px; background: var(--divider-color); overflow: hidden; }
  .bar > div { height: 100%; border-radius: 3px; background: var(--syr-accent); transition: width .6s; }
  .bar.busy > div {
    background-image: linear-gradient(45deg, rgba(255,255,255,.3) 25%, transparent 25%,
      transparent 50%, rgba(255,255,255,.3) 50%, rgba(255,255,255,.3) 75%, transparent 75%);
    background-size: 12px 12px; animation: stripes 1s linear infinite;
  }
  @keyframes stripes { to { background-position: 12px 0; } }

  .stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(64px, 1fr)); gap: 8px 10px; }
  .stat { min-width: 0; }
  .stat .label, .stat .value {
    display: block; white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
  }
  .stat .value { font-size: 14px; font-weight: 500; color: var(--primary-text-color); }

  .graph-head {
    display: flex; justify-content: space-between; gap: 8px; font-size: 12px;
    color: var(--secondary-text-color); margin-bottom: 4px;
  }
  .graph-head .sum { white-space: nowrap; flex-shrink: 0; }
  .bars { height: 36px; display: flex; align-items: flex-end; gap: 2px; }
  .bars > div {
    flex: 1; min-width: 0; min-height: 2px; border-radius: 2px 2px 0 0; background: var(--syr-accent);
  }
  .bars > .zero { min-height: 1px; background: var(--divider-color); }

  .footer { font-size: 12px; color: var(--secondary-text-color); display: flex; flex-wrap: wrap; gap: 4px 14px; }

  @media (hover: hover) {
    :is(.pill, .alarm, .status-note, .tile)[data-entity]:hover {
      box-shadow: inset 0 0 0 100vmax var(--syr-hover);
    }
    .tile[data-entity]:has(.sub[data-entity]:hover) { box-shadow: none; }
    .sub[data-entity]:hover { color: var(--primary-text-color); text-decoration: underline; }
    :is(.stat, .graph, .footer span)[data-entity]:hover {
      background: var(--syr-hover); box-shadow: 0 0 0 4px var(--syr-hover);
    }
    .bars > div:hover { filter: brightness(1.25); }
  }

  @container (max-width: 280px) {
    .header { flex-wrap: wrap; row-gap: 8px; }
    .title { flex-basis: 90px; }
    .tiles { grid-template-columns: 1fr; }
    .stats { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  }
</style>`;

class SyrLocalCardEditor extends HTMLElement {
  setConfig(config) {
    this._config = config;
    this._render();
  }

  set hass(hass) {
    this._hass = hass;
    this._render();
  }

  _render() {
    if (!this._hass || !this._config) return;
    if (!this._form) {
      this._form = document.createElement("ha-form");
      this._form.computeLabel = (schema) => localize(this._hass, `editor_${schema.name}`);
      this._form.addEventListener("value-changed", (ev) => {
        // Cleared fields arrive empty; leave them out so they do not end up in the YAML.
        const config = Object.fromEntries(
          Object.entries(ev.detail.value).filter(([, value]) => value != null && value !== ""),
        );
        this.dispatchEvent(
          new CustomEvent("config-changed", { detail: { config }, bubbles: true, composed: true }),
        );
      });
      this.appendChild(this._form);
    }
    if (this._schemaLanguage !== language(this._hass)) {
      this._schemaLanguage = language(this._hass);
      this._form.schema = this._schema();
    }
    this._form.hass = this._hass;
    this._form.data = { ...DEFAULTS, ...this._config };
  }

  _schema() {
    return [
      { name: "device", selector: { device: { filter: { integration: DOMAIN } } } },
      { name: "name", selector: { text: {} } },
      {
        name: "salt_warning_weeks",
        selector: {
          number: { min: 1, max: 20, mode: "box", unit_of_measurement: localize(this._hass, "weeks") },
        },
      },
      { name: "show_graph", selector: { boolean: {} } },
    ];
  }
}

if (!customElements.get("syr-local-card")) {
  customElements.define("syr-local-card", SyrLocalCard);
  customElements.define("syr-local-card-editor", SyrLocalCardEditor);
  window.customCards = window.customCards || [];
  window.customCards.push({
    type: "syr-local-card",
    name: "SYR Local",
    description: "Compact read-only overview of a SYR water softener.",
    preview: true,
    documentationURL: "https://github.com/valentinpurrucker/syr-local",
  });
}
