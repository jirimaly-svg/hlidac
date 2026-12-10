"""Napájení na Raspberry Pi OS 13 (jádro 6.18): firmware/get_throttled chybí, vcgencmd služba nesmí
(PrivateDevices) - podpětí se čte z čidla rpi_volt v /sys/class/hwmon."""
import pytest

from hlidac import sysinfo


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(sysinfo, "_hwmon_seen_low", False)
    monkeypatch.setattr(sysinfo.shutil, "which", lambda name: None)


def _hwmon(tmp_path, alarm="0"):
    (tmp_path / "hwmon0").mkdir()
    (tmp_path / "hwmon0" / "name").write_text("cpu_thermal\n")
    (tmp_path / "hwmon1").mkdir()
    (tmp_path / "hwmon1" / "name").write_text("rpi_volt\n")
    if alarm is not None:
        (tmp_path / "hwmon1" / "in0_lcrit_alarm").write_text(alarm + "\n")
    return tmp_path


def test_hwmon_used_when_firmware_file_missing(tmp_path):
    hw = _hwmon(tmp_path)
    p = sysinfo.throttled(sysfs=tmp_path / "neni", hwmon=hw)
    assert p is not None and p["undervoltage_now"] is False and p["undervoltage_past"] is False


def test_undervoltage_is_remembered(tmp_path):
    hw = _hwmon(tmp_path, "1")
    assert sysinfo.throttled(sysfs=tmp_path / "neni", hwmon=hw)["undervoltage_now"] is True
    (hw / "hwmon1" / "in0_lcrit_alarm").write_text("0\n")
    p = sysinfo.throttled(sysfs=tmp_path / "neni", hwmon=hw)
    assert p["undervoltage_now"] is False and p["undervoltage_past"] is True
    assert "Od startu se objevilo podpětí" in " ".join(sysinfo.issues({"power": p, "backups": {"downloaded": 1e12}}, 1e12))


def test_no_sensor_no_power_info(tmp_path):
    (tmp_path / "hwmon0").mkdir()
    (tmp_path / "hwmon0" / "name").write_text("cpu_thermal\n")
    assert sysinfo.throttled(sysfs=tmp_path / "neni", hwmon=tmp_path) is None
    assert sysinfo.throttled(sysfs=tmp_path / "neni", hwmon=tmp_path / "chybi") is None


def test_sensor_without_alarm_file_is_skipped(tmp_path):
    hw = _hwmon(tmp_path, None)
    assert sysinfo.throttled(sysfs=tmp_path / "neni", hwmon=hw) is None


def test_firmware_file_still_preferred(tmp_path):
    fw = tmp_path / "get_throttled"
    fw.write_text("0x50000\n")
    p = sysinfo.throttled(sysfs=fw, hwmon=_hwmon(tmp_path, "0"))
    assert p["raw"] == "0x50000" and p["undervoltage_past"] is True
