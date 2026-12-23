# Changelog

## 0.2.2

- Integration: register `custom:syr-local-card` as a Lovelace dashboard
  resource instead of an early page script to prevent intermittent
  "Configuration error" cards, and remove the resource with the last config
  entry (YAML-managed resources keep the page script fallback).
- Integration: tolerate two consecutive failed add-on polls (about 60 s,
  unavailable on the third) and keep recent readings across add-on restarts
  until the softener answers again, bounded by the 5-minute offline limit.
- Add-on: stop empty getter values from erasing prior valid readings (only
  `status` and `alarm` clear on empty strings).
- Dashboard card: remember the last known readings per device in browser
  storage and display them dimmed under the Offline badge while entities are
  unavailable, without showing stale alarms, status notes, or regeneration
  animations.

## 0.2.1

- Add-on: reset cached device state when a new serial takes over, align
  `last_read` with actual semantic readings (including alarm clears), fix
  discovery retries and serial superseding, stop persisting unused `ca.key`,
  and clean up request log handlers on shutdown.
- Integration: fix diagnostics crash while in `SETUP_RETRY`, keep device
  registry metadata (`sw_version`, `mac`) updated after add-on restarts, and
  probe Supervisor discovery targets before updating configured addresses.
- Dashboard card: respect user-selected volume units (`L`, `m³`, `gal`), fix
  device status detection and Alarm pill click target, align hourly statistics
  in UTC across DST transitions, hide empty graphs, fix narrow 6-column layout,
  add keyboard access, and show active status messages in a dedicated banner.

## 0.2.0

- Integration: new `custom:syr-local-card` dashboard card, served and loaded by
  the integration itself. One compact overview with status, resin, salt, flow,
  today's water use, last regeneration, an hourly 24 h graph and counters;
  visual editor in the card picker.
- German translation for the integration (entity names, setup, errors), the
  card and the add-on options.
- Add-on: no functional change; version bumped to stay in step with the
  integration.

## 0.1.0

- First release: read-only local stand-in for syrconnect.de (LEXplus10S),
  state API v1, Supervisor discovery for the SYR Local integration.
