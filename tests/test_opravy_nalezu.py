"""Opravy nálezů z kontroly odolnosti: zápis dávky DNS dotazů, běžící DNS při chybě zjištění IP,
poctivé hlášky aktualizace a úklid po nepovedené instalaci."""
from pathlib import Path

from hlidac import dns_sensor
from hlidac.categorize import Categorizer
from hlidac.config import Config
from hlidac.db import Database
from hlidac.store import QueryEvent, Recorder

ROOT = Path(__file__).resolve().parent.parent


def _rec(tmp_path):
    db = Database(tmp_path / "hlidac.db")
    db.init()
    return db, Recorder(db, Config(home=tmp_path), Categorizer())


def test_vadna_udalost_nezahodi_davku(tmp_path, monkeypatch):
    db, rec = _rec(tmp_path)
    orig = rec._record

    def flaky(conn, device_id, ev):
        if ev.qname.startswith("spatna"):
            raise RuntimeError("vadná událost")
        return orig(conn, device_id, ev)
    monkeypatch.setattr(rec, "_record", flaky)
    batch = [QueryEvent(ts=1_780_000_000 + i, client_ip="192.168.1.50",
                        qname=("spatna%d.cz." if i % 10 == 0 else "dobra%d.cz.") % i,
                        qtype="A", rcode="NOERROR", latency_ms=5) for i in range(100)]
    rec.process(batch)
    with db.session() as conn:
        n = conn.execute("SELECT COUNT(*) FROM dns_queries").fetchone()[0]
    assert n == 90 and rec.processed == 90 and rec.failed == 10


def test_chyba_prvni_udalosti_noveho_zarizeni_nevadi_dalsim(tmp_path, monkeypatch):
    """Selže první dotaz nového zařízení: savepoint vrátí i založení zařízení - další dotazy
    téhož zařízení ho musí založit znovu, ne odkazovat na neexistující id."""
    db, rec = _rec(tmp_path)
    orig = rec._record
    calls = {"n": 0}

    def first_fails(conn, device_id, ev):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("první selže")
        return orig(conn, device_id, ev)
    monkeypatch.setattr(rec, "_record", first_fails)
    batch = [QueryEvent(ts=1_780_000_000, client_ip="192.168.1.77", qname=f"a{i}.cz.", qtype="A",
                        rcode="NOERROR", latency_ms=1) for i in range(3)]
    rec.process(batch)
    with db.session() as conn:
        assert conn.execute("SELECT COUNT(*) FROM dns_queries").fetchone()[0] == 2
        assert conn.execute("SELECT COUNT(*) FROM devices WHERE ip='192.168.1.77'").fetchone()[0] == 1


class _FakeSensor(dns_sensor.DNSSensor):
    def __init__(self):     # bez skutečných serverů
        self.servers = ["běží"]
        self.address = "192.168.1.100"
        self.closed = False
        self.error = None
        import threading
        self._lock = threading.Lock()
        self._stop = threading.Event()

    @property
    def running(self):
        return True

    def wanted_address(self):
        return None                         # zjištění IP krátce selhalo

    def _close(self):
        self.closed = True


def test_dns_se_nevypne_kdyz_ip_kratce_nejde_zjistit(monkeypatch):
    s = _FakeSensor()
    monkeypatch.setattr(dns_sensor, "address_present", lambda ip: True)
    s.check()
    assert not s.closed
    monkeypatch.setattr(dns_sensor, "address_present", lambda ip: False)
    s.check()
    assert s.closed                         # adresa z počítače opravdu zmizela


def test_address_present_bez_psutil_rad_ano(monkeypatch):
    import builtins
    real = builtins.__import__

    def fake(name, *a, **k):
        if name == "psutil":
            raise ImportError
        return real(name, *a, **k)
    monkeypatch.setattr(builtins, "__import__", fake)
    assert dns_sensor.address_present("10.0.0.1")
    assert not dns_sensor.address_present(None)


def test_update_hlasi_podle_skutecneho_stavu_sluzby():
    text = (ROOT / "scripts/linux/update.sh").read_text(encoding="utf-8")
    assert "systemctl is-active --quiet hlidac" in text and "NEBĚŽÍ" in text
    assert "Hlídač běží dál v předchozí verzi" in text
    # stav se přepisuje jen platným souborem, při rozbitém Pythonu záložně přes printf
    assert "printf '{\"state\"" in text


def test_install_uklidi_neprepnutou_verzi_a_nevaruje_pred_sebou():
    text = (ROOT / "scripts/linux/install.sh").read_text(encoding="utf-8")
    i = text.index("on_exit() {")
    body = text[i:text.index("\n}\n", i)]
    assert 'rm -rf "$NEW"' in body and '[ "$EVER_SWITCHED" = 0 ]' in body
    assert "SWITCHED=1; EVER_SWITCHED=1" in text
    # existující složka se nikdy nestane $NEW (on_exit by ji smazal)
    i_cand = text.index('[ -e "$CAND" ] && die')
    assert i_cand < text.index("NEW=$CAND") and "NEW=$RELEASES" not in text
    assert 'grep -q "pid=$HPID,"' in text


def test_zamcena_databaze_ukonci_davku_po_jednom_timeoutu(tmp_path, monkeypatch):
    import sqlite3
    import time
    import pytest
    db, rec = _rec(tmp_path)
    orig = db.connect

    def short():
        conn = orig()
        conn.execute("PRAGMA busy_timeout=200")
        return conn
    monkeypatch.setattr(db, "connect", short)
    locker = sqlite3.connect(db.path)
    locker.execute("BEGIN IMMEDIATE")
    try:
        batch = [QueryEvent(ts=1_780_000_000 + i, client_ip="192.168.1.50", qname=f"x{i}.cz.", qtype="A",
                            rcode="NOERROR", latency_ms=1) for i in range(50)]
        t0 = time.monotonic()
        with pytest.raises(sqlite3.OperationalError):
            rec.process(batch)
        assert time.monotonic() - t0 < 3
    finally:
        locker.rollback()
        locker.close()


def test_davka_je_jedna_transakce(tmp_path, monkeypatch):
    db, rec = _rec(tmp_path)
    orig = db.connect
    commits = []

    def traced():
        conn = orig()
        conn.set_trace_callback(lambda sql: commits.append(sql) if sql.strip().upper().startswith(("COMMIT", "BEGIN")) else None)
        return conn
    monkeypatch.setattr(db, "connect", traced)
    batch = [QueryEvent(ts=1_780_000_000 + i, client_ip="192.168.1.50", qname=f"y{i}.cz.", qtype="A",
                        rcode="NOERROR", latency_ms=1) for i in range(30)]
    rec.process(batch)
    assert [c.split()[0].upper() for c in commits] == ["BEGIN", "COMMIT"]


def test_update_stav_i_s_rozbitym_pythonem(tmp_path):
    import json
    import subprocess
    from test_aktualizace import _update_sandbox     # pytest má složku tests v sys.path
    copy, env, state, tmpdir = _update_sandbox(tmp_path, "#!/bin/sh\nexit 22\n")
    py = tmp_path / "venv" / "bin" / "python"
    py.unlink()
    py.write_text("#!/bin/sh\nexit 1\n")
    py.chmod(0o755)
    r = subprocess.run(["bash", str(copy)], env=env, capture_output=True, text=True, timeout=60)
    st = json.loads((state / "stav.json").read_text())
    assert r.returncode == 1 and st["state"] == "failed"
