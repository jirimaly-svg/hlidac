"""Regresní testy k chybám nalezeným při QA (bez routeru a bez sítě)."""
import json
import types
from datetime import datetime

import pytest

from hlidac import lte, notify, sms
from hlidac.store import add_alert


@pytest.fixture()
def svc(tmp_path):
    (tmp_path / "hlidac.toml").write_text('[dns]\nport=53530\n', encoding="utf-8")
    from hlidac.__main__ import Services
    return Services(str(tmp_path))


def test_import_csv_infinite_numbers_do_not_crash(svc):
    """lte_total=1e400 shodilo import (OverflowError -> HTTP 500, nic se neuložilo)."""
    text = ("time,latency_ms,snr,lte_total,lte_rx_speed\n"
            "2026-11-02 10:00:00,40,1e400,1e400,inf\n"
            "2026-11-02 10:01:00,inf,10,2000000,1e400\n")
    added, skipped = lte.import_csv(svc.db, text)
    assert (added, skipped) == (2, 0)
    with svc.db.session() as conn:
        rows = conn.execute("SELECT snr, latency_ms, verdict FROM lte_measurements ORDER BY ts").fetchall()
    assert rows[0]["snr"] is None and rows[1]["latency_ms"] is None   # nekonečno = chybějící hodnota
    assert rows[1]["verdict"] == "VÝPADEK"


def test_reload_during_measure_does_not_lose_measurement(svc, monkeypatch):
    """reload() z webu (tlačítko Změřit) během čtení routeru shodilo měření AttributeError."""
    mon = svc.lte

    class FailingSignal(lte.RouterSignal):
        def read(self, **kw):
            mon.reload()                     # web vynuluje _signal uprostřed měření
            raise RuntimeError("router neodpovídá")

    monkeypatch.setattr(lte, "RouterSignal", FailingSignal)
    monkeypatch.setattr(lte, "ping", lambda host, count=10: (40.0, 0, 2.0))
    monkeypatch.setattr(lte, "dns_time", lambda host: 10)
    st = lte.LteSettings(True, "http://192.168.1.1", "heslo", 60, "1.1.1.1", 0, 10)
    res = mon.measure(st)
    assert "router: router neodpovídá" in res["error"]
    with svc.db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM lte_measurements").fetchone()[0] == 1


def test_partial_send_failure_does_not_resend(svc, monkeypatch):
    """Když odeslání 2. ze 3 upozornění selže, 1. se při dalším pokusu nesmí poslat znovu."""
    svc.db.set_setting("notify_channel", "ntfy")
    svc.db.set_setting("notify_ntfy_url", "https://ntfy.sh/hlidac-test123")
    svc.notifier.mark_current()
    with svc.db.session() as conn:
        for i in range(3):
            add_alert(conn, "new_device", "warn", f"Zařízení {i}")
    sent = []

    def flaky(url, data, headers, timeout=15):
        if len(sent) == 1 and not getattr(flaky, "failed", False):
            flaky.failed = True
            raise OSError("výpadek")
        sent.append(json.loads(data)["message"].split("\n")[0])

    monkeypatch.setattr(notify, "_post", flaky)
    svc.notifier.process()
    assert sent == ["Zařízení 0"]
    svc.notifier._retry_after = 0
    svc.notifier.process()
    assert sent == ["Zařízení 0", "Zařízení 1", "Zařízení 2"]   # nic dvakrát
    svc.notifier.process()
    assert len(sent) == 3


def _msg(i, text):
    return types.SimpleNamespace(sender="Vodafone", content=text, received_at=datetime(2026, 11, 20, 10, i),
                                 unread=True)


class _Fake:
    def __init__(self, msgs):
        self.msgs = msgs

    def get_sms(self):
        return self.msgs


def test_first_sms_after_empty_inbox_is_forwarded(svc):
    """Prázdná schránka při prvním načtení: první nová SMS se dřív jen shrnula a nepřeposlala."""
    with svc.db.session() as conn:
        assert sms.sync(conn, sms.read(_Fake([])), 1000) == 0
        assert sms.sync(conn, sms.read(_Fake([_msg(1, "Kód 123456")])), 1060) == 1
        a = conn.execute("SELECT title, detail FROM alerts WHERE type='sms'").fetchall()
    assert len(a) == 1 and json.loads(a[0]["detail"])["content"] == "Kód 123456"


def test_router_known_model_and_timeout(monkeypatch):
    """Známý model se použije hned (bez zkoušení všech klientů) a čte se s krátkým timeoutem."""
    import tplinkrouterc6u as t
    from hlidac.lte import RouterSignal

    seen = {}

    class Lte:
        rsrp, rsrq, snr, total_statistics, cur_rx_speed, cur_tx_speed = -92, -11, 54, 1, 2, 3

    class FakeKnownClient:
        def __init__(self, url, pw, timeout=30):
            seen["timeout"] = timeout

        def authorize(self):
            pass

        def logout(self):
            pass

        def get_lte_status(self):
            return Lte()

    monkeypatch.setattr(t, "FakeKnownClient", FakeKnownClient, raising=False)

    def boom(*a, **k):
        raise AssertionError("rozpoznávání modelu nemá běžet")

    monkeypatch.setattr(t.TplinkRouterProvider, "get_client", staticmethod(boom))
    sig = RouterSignal("http://192.168.1.1", "x", model="FakeKnownClient")
    out = sig.read()
    assert out["snr"] == 5.4
    assert seen["timeout"] == RouterSignal.TIMEOUT <= 15
    assert sig.model == "FakeKnownClient"


def test_router_model_forgotten_only_after_repeated_failures():
    from hlidac.lte import RouterSignal

    sig = RouterSignal("http://192.168.1.1", "x", model="TPLinkMR6400v7Client")
    sig._cls = object
    for _ in range(RouterSignal.RESET_AFTER - 1):
        sig.failed()
    assert sig._cls is object and sig.model == "TPLinkMR6400v7Client"
    sig.failed()
    assert sig._cls is None and sig.model is None
