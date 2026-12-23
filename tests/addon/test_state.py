import json
from datetime import UTC, datetime, timedelta

import pytest

from server.mapping import Identity
from server.state import DeviceState, state_document

from .fixtures import FULL_VALUES

T0 = datetime(2026, 10, 25, 14, 0, tzinfo=UTC)


def test_document_before_device_contact():
    state = DeviceState(T0)
    document = state_document(state.snapshot(), T0, UTC)
    assert document == {
        "schema_version": 1,
        "generated_at": "2026-10-25T14:00:00+00:00",
        "device": {
            "serial": None,
            "manufacturer": "SYR",
            "model": None,
            "firmware": None,
            "type": None,
            "mac": None,
            "ip": None,
        },
        "values": {},
        "meta": {
            "started_at": "2026-10-25T14:00:00+00:00",
            "last_seen": None,
            "last_read": None,
            "request_count": 0,
        },
    }


def test_record_identity_then_readings():
    state = DeviceState(T0)
    basic = {key: FULL_VALUES[key] for key in ("getSRN", "getVER", "getFIR", "getTYP", "getCNA")}
    changed = state.record(basic, "192.168.178.130", T0 + timedelta(seconds=1))
    assert changed == Identity(serial="204033438", model="LEXplus10S")
    assert state.record(basic, "192.168.178.130", T0 + timedelta(seconds=12)) is None

    snapshot = state.snapshot()
    assert snapshot.last_read is None
    assert snapshot.request_count == 2

    state.record(FULL_VALUES, "192.168.178.130", T0 + timedelta(seconds=23))
    document = state_document(state.snapshot(), T0 + timedelta(seconds=30), UTC)
    assert document["device"]["serial"] == "204033438"
    assert document["values"]["total_water_l"] == 583939
    assert document["meta"] == {
        "started_at": "2026-10-25T14:00:00+00:00",
        "last_seen": "2026-10-25T14:00:23+00:00",
        "last_read": "2026-10-25T14:00:23+00:00",
        "request_count": 3,
    }
    # JSON-serialisable without custom encoders.
    json.dumps(document)


def test_empty_request_counts_as_seen():
    state = DeviceState(T0, Identity(serial="204033438", model="LEXplus10S"))
    assert state.record({}, "192.168.178.130", T0) is None
    assert state.snapshot().last_seen == T0


def test_empty_reading_does_not_count_as_read():
    state = DeviceState(T0)
    state.record({"getSS1": ""}, "192.168.178.130", T0)
    assert state.snapshot().last_seen == T0
    assert state.snapshot().last_read is None


def test_cleared_alarm_is_reported_as_null():
    state = DeviceState(T0)
    state.record({"getALM": "A1"}, "10.0.0.2", T0)
    state.record({"getALM": ""}, "10.0.0.2", T0)
    assert state_document(state.snapshot(), T0, UTC)["values"] == {"alarm": None}


@pytest.mark.parametrize("empty", ["", "  "])
def test_empty_reading_keeps_the_previous_value(empty):
    state = DeviceState(T0)
    state.record({**FULL_VALUES, "getALM": "A1", "getSTA": "Salz"}, "10.0.0.2", T0)
    before = state_document(state.snapshot(), T0, UTC)
    state.record(dict.fromkeys(FULL_VALUES, empty), "10.0.0.2", T0)
    after = state_document(state.snapshot(), T0, UTC)
    assert after["device"] == before["device"]
    assert after["values"] == {**before["values"], "status": None, "alarm": None}


def test_clearing_an_alarm_counts_as_read():
    state = DeviceState(T0, Identity(serial="204033438"))
    state.record({"getALM": "A1"}, "10.0.0.2", T0)
    later = T0 + timedelta(seconds=60)
    state.record({"getALM": ""}, "10.0.0.2", later)
    assert state.snapshot().last_read == later


@pytest.mark.parametrize("values", [{"getSS1": "abc"}, {"getPRS": "255"}, {"getLAR": "0"}])
def test_unusable_reading_does_not_count_as_read(values):
    state = DeviceState(T0, Identity(serial="204033438"))
    state.record({"getSS1": "5"}, "10.0.0.2", T0)
    later = T0 + timedelta(seconds=60)
    state.record(values, "10.0.0.2", later)
    assert state.snapshot().last_seen == later
    assert state.snapshot().last_read == T0


def test_replaced_device_starts_from_a_clean_state():
    state = DeviceState(T0, Identity(serial="204033438", model="LEXplus10S"))
    state.record(FULL_VALUES, "192.168.178.130", T0)
    later = T0 + timedelta(seconds=60)
    assert state.record({"getSRN": "999"}, "192.168.178.131", later) == Identity(serial="999")

    document = state_document(state.snapshot(), later, UTC)
    assert document["device"] == {
        "serial": "999",
        "manufacturer": "SYR",
        "model": None,
        "firmware": None,
        "type": None,
        "mac": None,
        "ip": "192.168.178.131",
    }
    assert document["values"] == {}
    assert document["meta"]["last_seen"] == "2026-10-25T14:01:00+00:00"
    assert document["meta"]["last_read"] is None


def test_replaced_device_keeps_values_sent_with_the_new_serial():
    state = DeviceState(T0, Identity(serial="204033438", model="LEXplus10S"))
    state.record(FULL_VALUES, "192.168.178.130", T0)
    later = T0 + timedelta(seconds=60)
    changed = state.record(
        {"getSRN": "999", "getCNA": "LEXplus10", "getSS1": "7"}, "192.168.178.130", later
    )
    assert changed == Identity(serial="999", model="LEXplus10")
    assert state_document(state.snapshot(), later, UTC)["values"] == {"salt_weeks": 7}
    assert state.snapshot().last_read == later


def test_invalid_serial_keeps_the_known_device():
    known = Identity(serial="204033438", model="LEXplus10S")
    state = DeviceState(T0, known)
    state.record(FULL_VALUES, "192.168.178.130", T0)
    assert state.record({"getSRN": "../../x"}, "192.168.178.130", T0) is None
    document = state_document(state.snapshot(), T0, UTC)
    assert document["device"]["serial"] == "204033438"
    assert document["values"]["salt_weeks"] == 5
