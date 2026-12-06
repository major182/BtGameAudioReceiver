"""受信の状態の判断（core/model.py）の単体テスト。

観点は docs/03_test-spec.md の UT-MD-xx を参照。
"""

from __future__ import annotations

import pytest

from btgamereceiver.core.model import (
    PENDING_LIMIT_MS,
    DeviceStatus,
    OverallStatus,
    ReceiverModel,
)

DEV = "dev-1"


def started_model() -> ReceiverModel:
    model = ReceiverModel()
    model.set_running(True)
    return model


# --- 全体の状態（UT-MD-01） ---


def test_overall_is_stopped_when_not_running() -> None:
    assert ReceiverModel().overall is OverallStatus.STOPPED


def test_overall_is_waiting_when_no_device() -> None:
    assert started_model().overall is OverallStatus.WAITING


def test_overall_prefers_streaming_over_ready() -> None:
    model = started_model()
    model.on_device_added("a", "A", 0)
    model.on_enabled("a", 10)
    model.on_device_added("b", "B", 0)
    model.on_connection_state("b", opened=True)
    assert model.overall is OverallStatus.STREAMING


def test_overall_is_ready_when_enabled() -> None:
    model = started_model()
    model.on_device_added(DEV, "Switch", 0)
    model.on_enabled(DEV, 10)
    assert model.overall is OverallStatus.READY
    assert model.overall_text[0] == "接続待ち"


def test_stop_clears_devices() -> None:
    model = started_model()
    model.on_device_added(DEV, "Switch", 0)
    model.set_running(False)
    assert model.devices == {}


# --- 機器の追加（UT-MD-02） ---


def test_added_device_should_be_enabled() -> None:
    model = started_model()
    assert model.on_device_added(DEV, "Switch", 0) is True
    assert model.devices[DEV].status is DeviceStatus.ENABLING


@pytest.mark.parametrize(
    "status", [DeviceStatus.ENABLING, DeviceStatus.READY, DeviceStatus.STREAMING]
)
def test_added_twice_is_not_enabled_again(status: DeviceStatus) -> None:
    model = started_model()
    model.on_device_added(DEV, "Switch", 0)
    model.devices[DEV].status = status
    assert model.on_device_added(DEV, "Switch", 5) is False


@pytest.mark.parametrize("status", [DeviceStatus.FAILED, DeviceStatus.GONE])
def test_failed_or_gone_device_is_enabled_again(status: DeviceStatus) -> None:
    model = started_model()
    model.on_device_added(DEV, "Switch", 0)
    model.devices[DEV].status = status
    assert model.on_device_added(DEV, "Switch", 5) is True


def test_empty_name_gets_placeholder() -> None:
    model = started_model()
    model.on_device_added(DEV, "", 0)
    assert model.devices[DEV].name == "名前のない機器"


# --- 15 秒に間に合ったか（UT-MD-03：境界値） ---


@pytest.mark.parametrize(
    ("elapsed", "expected"),
    [(0, True), (PENDING_LIMIT_MS - 1, True), (PENDING_LIMIT_MS, False)],
)
def test_enabled_in_time_boundary(elapsed: float, expected: bool) -> None:
    model = started_model()
    model.on_device_added(DEV, "Switch", 1000)
    model.on_enabled(DEV, 1000 + elapsed)
    assert model.devices[DEV].enabled_in_time is expected


def test_enabled_in_time_is_none_before_enabled() -> None:
    model = started_model()
    model.on_device_added(DEV, "Switch", 0)
    assert model.devices[DEV].enable_elapsed_ms is None
    assert model.devices[DEV].enabled_in_time is None


def test_enabled_keeps_streaming() -> None:
    model = started_model()
    model.on_device_added(DEV, "Switch", 0)
    model.on_connection_state(DEV, opened=True)
    model.on_enabled(DEV, 20)
    assert model.devices[DEV].status is DeviceStatus.STREAMING


# --- 接続の結果（UT-MD-04） ---


@pytest.mark.parametrize(
    ("result", "status"),
    [
        ("SUCCESS", DeviceStatus.STREAMING),
        ("DENIED_BY_SYSTEM", DeviceStatus.FAILED),
        ("REQUEST_TIMED_OUT", DeviceStatus.READY),
        ("UNKNOWN_FAILURE", DeviceStatus.READY),
    ],
)
def test_open_result(result: str, status: DeviceStatus) -> None:
    model = started_model()
    model.on_device_added(DEV, "Switch", 0)
    model.on_enabled(DEV, 10)
    model.on_open_result(DEV, result)
    assert model.devices[DEV].status is status


def test_unknown_open_result_message() -> None:
    model = started_model()
    model.on_device_added(DEV, "Switch", 0)
    model.on_open_result(DEV, "NEW_VALUE")
    assert "NEW_VALUE" in model.devices[DEV].message


# --- 接続の状態の変化（UT-MD-05：状態遷移） ---


def test_closed_after_streaming_goes_back_to_ready() -> None:
    model = started_model()
    model.on_device_added(DEV, "Switch", 0)
    model.on_connection_state(DEV, opened=True)
    model.on_connection_state(DEV, opened=False)
    assert model.devices[DEV].status is DeviceStatus.READY


def test_closed_when_not_streaming_keeps_status() -> None:
    model = started_model()
    model.on_device_added(DEV, "Switch", 0)
    model.on_connection_state(DEV, opened=False)
    assert model.devices[DEV].status is DeviceStatus.ENABLING


def test_error_marks_failed() -> None:
    model = started_model()
    model.on_device_added(DEV, "Switch", 0)
    model.on_error(DEV, "失敗")
    assert model.devices[DEV].status is DeviceStatus.FAILED
    assert model.devices[DEV].status_label == "失敗"


def test_removed_device_is_hidden() -> None:
    model = started_model()
    model.on_device_added(DEV, "Switch", 0)
    model.on_device_removed(DEV)
    assert model.visible_devices() == []


def test_visible_devices_streaming_first() -> None:
    model = started_model()
    model.on_device_added("a", "A", 0)
    model.on_device_added("b", "B", 5)
    model.on_connection_state("b", opened=True)
    assert [d.device_id for d in model.visible_devices()] == ["b", "a"]


# --- 知らない機器の出来事は無視する（UT-MD-06：異常系） ---


def test_events_for_unknown_device_are_ignored() -> None:
    model = started_model()
    model.on_enabled("x", 0)
    model.on_open_result("x", "SUCCESS")
    model.on_connection_state("x", opened=True)
    model.on_error("x", "e")
    model.on_device_removed("x")
    assert model.devices == {}


# --- 変化の通知（UT-MD-07） ---


def test_listener_is_called_on_change() -> None:
    model = ReceiverModel()
    calls: list[int] = []
    model.subscribe(lambda: calls.append(1))
    model.set_running(True)
    model.on_device_added(DEV, "Switch", 0)
    assert len(calls) == 2
