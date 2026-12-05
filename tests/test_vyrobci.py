"""Databáze výrobců (OUI): aktualizace z IEEE / Wiresharku a doplnění výrobce u zařízení."""
import pytest
from fastapi.testclient import TestClient

from hlidac import oui
from hlidac.__main__ import Services
from hlidac.netutil import vendor_for_mac
from hlidac.web import app as webapp

HISENSE = "74:d0:82:f6:fc:ce"   # registrováno 11/2025 - přibalený netaddr ho nezná


def _ieee_csv(extra_rows: int = oui.MIN_ENTRIES) -> str:
    rows = ["Registry,Assignment,Organization Name,Organization Address",
            'MA-L,74D082,"HISENSE VISUAL TECHNOLOGY CO.,LTD","Qianwangang Road 218 Qingdao CN"']
    rows += [f"MA-L,{i:06X},Firma {i},Adresa" for i in range(0x100000, 0x100000 + extra_rows)]
    return "\n".join(rows) + "\n"


MAM_CSV = ("Registry,Assignment,Organization Name,Organization Address\n"
           "MA-M,74D0827,Mala Firma s.r.o.,Brno\n")


def _fetcher(responses):
    def fetch(url, timeout=120):
        r = responses.get(url)
        if isinstance(r, Exception) or r is None:
            raise r or OSError("není")
        return r
    return fetch


@pytest.fixture(autouse=True)
def _reset_oui():
    yield
    oui.set_home("/neexistuje-hlidac-test")


@pytest.fixture
def svc(tmp_path):
    return Services(str(tmp_path))


def test_bez_databaze_zustava_netaddr(tmp_path):
    oui.set_home(tmp_path)
    assert oui.lookup(HISENSE) is None
    assert vendor_for_mac("00:1a:11:aa:bb:cc") == "Google, Inc."
    assert vendor_for_mac("7a:11:22:33:44:55").startswith("Soukromá")


def test_parse_ieee_a_nejdelsi_shoda(tmp_path):
    oui.set_home(tmp_path)
    table = oui.parse_ieee_csv(_ieee_csv(5))
    table.update(oui.parse_ieee_csv(MAM_CSV))
    oui.save(table)
    assert oui.lookup(HISENSE) == "HISENSE VISUAL TECHNOLOGY CO.,LTD"
    assert oui.lookup("74:d0:82:7a:00:01") == "Mala Firma s.r.o."      # 28bitový blok vyhrává
    oui.set_home(tmp_path)                                              # znovu načtení ze souboru
    assert vendor_for_mac(HISENSE) == "HISENSE VISUAL TECHNOLOGY CO.,LTD"


def test_parse_wireshark_manuf():
    text = ("# komentář\n"
            "74:D0:82\tHisenseVisua\tHISENSE VISUAL TECHNOLOGY CO.,LTD\n"
            "00:55:DA:A0:00:00/28\tMalaFirma\tMala Firma\n"
            "00:1A:11\tGoogle\n"
            "nesmysl\n")
    t = oui.parse_wireshark_manuf(text)
    assert t["74D082"] == "HISENSE VISUAL TECHNOLOGY CO.,LTD"
    assert t["0055DAA"] == "Mala Firma"
    assert t["001A11"] == "Google"


def test_zalozni_zdroj_wireshark():
    manuf = "74:D0:82\tH\tHisense\n" + "".join(f"{i >> 16:02X}:{(i >> 8) & 255:02X}:{i & 255:02X}\tF\tFirma\n"
                                            for i in range(0x100000, 0x100000 + oui.MIN_ENTRIES))
    table, source = oui.download(_fetcher({oui.IEEE_URLS[0]: OSError("418"), oui.WIRESHARK_URL: manuf}))
    assert source == "Wireshark" and table["74D082"] == "Hisense"


def test_rozbita_stranka_nic_neprepise(tmp_path):
    oui.set_home(tmp_path)
    oui.save({"74D082": "Hisense"})
    with pytest.raises(RuntimeError):
        oui.download(_fetcher({oui.IEEE_URLS[0]: "<html>chyba</html>", oui.WIRESHARK_URL: "<html></html>"}))
    assert oui.lookup(HISENSE) == "Hisense"


def test_aktualizace_doplni_vyrobce_u_zarizeni(svc):
    from hlidac.store import upsert_device
    with svc.db.session() as conn:
        dev = upsert_device(conn, "192.168.1.101", HISENSE, 1000, alert_new=False)
        assert conn.execute("SELECT vendor FROM devices WHERE id=?", (dev,)).fetchone()[0] is None
    msg = oui.update(svc.db, _fetcher({oui.IEEE_URLS[0]: _ieee_csv(), oui.IEEE_URLS[1]: MAM_CSV}))
    assert "doplněn u 1 zařízení" in msg
    with svc.db.session() as conn:
        v = conn.execute("SELECT vendor FROM devices WHERE id=?", (dev,)).fetchone()[0]
    assert v == "HISENSE VISUAL TECHNOLOGY CO.,LTD"
    assert oui.info()["entries"] > oui.MIN_ENTRIES


def test_tlacitko_v_nastaveni(svc, monkeypatch):
    monkeypatch.setattr(oui, "_fetch", _fetcher({oui.IEEE_URLS[0]: _ieee_csv()}))
    c = TestClient(webapp.create_app(svc))
    c.post("/setup", data={"password": "tajneheslo", "password2": "tajneheslo"})
    assert "Databáze výrobců zařízení" in c.get("/settings").text
    r = c.post("/settings/oui/update", follow_redirects=False)
    assert r.status_code == 303
    import time
    for _ in range(50):
        page = c.get("/settings").text
        if "Databáze výrobců aktualizována" in page:
            break
        time.sleep(0.1)
    assert "Databáze výrobců aktualizována" in page
    assert page.count("Databáze výrobců aktualizována") == 2      # nahoře i přímo v panelu
    assert r.headers["location"] == "/settings"
