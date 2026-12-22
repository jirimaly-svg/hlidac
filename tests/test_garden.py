"""Zahrada a včelín: pravidla z předpovědi, deník prací a denní upozornění (garden.py, garden_notify.py)."""
from datetime import datetime

import pytest

from hlidac import garden, garden_notify
from hlidac.db import Database

SAT = datetime(2027, 5, 8)          # sobota
FRI = datetime(2027, 5, 7)          # pátek


def ts_of(day: datetime, hour: int) -> int:
    """Konec hodiny začínající v daný čas (předpověď je značená koncem hodiny)."""
    return int(day.replace(hour=hour).timestamp()) + 3600


def hour(day, h, temp=18.0, wind=10.0, precip=0.0):
    return {"ts": ts_of(day, h), "temp_c": temp, "wind_kmh": wind, "precip_mm": precip}


def day_rows(day, good=range(9, 14), **bad):
    """Celý den: hodiny v `good` jsou v pořádku, ostatní špatné."""
    out = []
    for h in range(24):
        if h in good:
            out.append(hour(day, h))
        else:
            out.append(hour(day, h, temp=8.0, wind=30.0, precip=1.0))
    return out


@pytest.fixture
def db(tmp_path):
    d = Database(tmp_path / "h.db")
    d.init()
    return d


# ------------------------------------------------------------------ včely
def test_vikendove_okno_je_nalezeno():
    rows = day_rows(SAT, good=range(9, 14))
    now = ts_of(SAT, 0) - 86400
    okna = garden.bee_windows(rows, now)
    assert len(okna) == 1
    assert okna[0]["weekday"] == "sobota"
    assert (okna[0]["from_h"], okna[0]["to_h"]) == (9, 14)
    assert okna[0]["fresh"] is True


def test_pracovni_den_nedava_okno():
    rows = day_rows(FRI, good=range(9, 18))
    assert garden.bee_windows(rows, ts_of(FRI, 0) - 86400) == []


def test_jedna_dobra_hodina_nestaci():
    rows = day_rows(SAT, good=[11])
    assert garden.bee_windows(rows, ts_of(SAT, 0) - 86400) == []


def test_vitr_nad_prahem_okno_zrusi():
    rows = day_rows(SAT, good=[])
    for h in range(9, 14):
        rows.append(hour(SAT, h, wind=25.0))
    assert garden.bee_windows(rows, ts_of(SAT, 0) - 86400) == []


def test_chybejici_srazky_nejsou_potvrzene():
    rows = [dict(hour(SAT, h), precip_mm=None) for h in range(9, 14)]
    assert garden.bee_windows(rows, ts_of(SAT, 0) - 86400) == []


def test_okno_za_48_hodin_neni_spolehlive():
    rows = day_rows(SAT, good=range(9, 14))
    now = ts_of(SAT, 0) - 5 * 86400
    okna = garden.bee_windows(rows, now)
    assert okna and okna[0]["fresh"] is False


def test_minulost_se_nepocita():
    rows = day_rows(SAT, good=range(9, 14))
    assert garden.bee_windows(rows, ts_of(SAT, 20)) == []


# ------------------------------------------------------------------ výsevy
def _nights(day_temps):
    """Noční hodiny (0–5) s minimem daného dne."""
    rows = []
    for day, t in day_temps:
        for h in range(0, 6):
            rows.append({"ts": ts_of(day, h), "temp_c": t, "wind_kmh": 0, "precip_mm": 0})
    return rows


def test_rajcata_cekaji_na_ledove_svatého_datum():
    teple = datetime(2027, 5, 1)
    rows = _nights([(datetime(2027, 4, 30), 12.0), (teple, 12.0), (datetime(2027, 5, 14), 12.0),
                    (datetime(2027, 5, 16), 11.0)])
    hit = garden.sowing_ready(rows, "rajčata", datetime(2027, 4, 29))
    assert hit is not None
    assert hit["day"] == "2027-05-16"


def test_rajcata_se_nedoporuci_kdyz_noc_je_chladna():
    rows = _nights([(datetime(2027, 5, 16), 6.0), (datetime(2027, 5, 17), 7.0)])
    assert garden.sowing_ready(rows, "rajčata", datetime(2027, 5, 10)) is None


def test_neznama_plodina_vyhodi_chybu():
    with pytest.raises(KeyError):
        garden.sowing_ready([], "ananas", datetime(2027, 5, 1))


# ------------------------------------------------------------------ připomínky
def test_zimni_pripominky_podle_mesice():
    unor = garden.reminders(datetime(2027, 2, 10))
    assert any("révy" in t for t in unor) and any("jabloní" in t for t in unor)
    assert garden.reminders(datetime(2027, 7, 1)) == []
    assert any("česnek" in t for t in garden.reminders(datetime(2027, 10, 5)))


# ------------------------------------------------------------------ deník
def test_zapis_do_deniku_a_vypis(db):
    garden.log_add(db, "prohlidka_ulu", "úl 2", "klid, matka v pořádku", ts=ts_of(SAT, 10))
    garden.log_add(db, "vysev", "rajčata", ts=ts_of(SAT, 11))
    zaznamy = garden.log_list(db)
    assert [z["kind"] for z in zaznamy] == ["vysev", "prohlidka_ulu"]
    assert zaznamy[1]["label"] == "prohlídka úlu"
    assert zaznamy[1]["subject"] == "úl 2"


def test_neznamy_druh_zaznamu_neprojde(db):
    with pytest.raises(ValueError):
        garden.log_add(db, "cokoli")


def test_deník_se_nemaze(db):
    """Migrace i zápisy jen přidávají: opakované init nesmaže záznamy."""
    garden.log_add(db, "sklizen", "rajčata", ts=ts_of(SAT, 10))
    db.init()
    assert len(garden.log_list(db)) == 1


# ------------------------------------------------------------------ upozornění
def _insert_forecast(db, rows):
    with db.session() as conn:
        for r in rows:
            conn.execute("INSERT INTO weather_forecast (ts, temp_c, humidity, precip_mm, snow_cm, code, "
                         "wind_kmh, gust_kmh, precip_prob, fetched) VALUES (?, ?, 50, ?, 0, 0, ?, 0, 0, 0)",
                         (r["ts"], r["temp_c"], r["precip_mm"], r["wind_kmh"]))


def test_text_upozorneni_ma_predpovedni_vyhradu(db):
    _insert_forecast(db, day_rows(SAT, good=range(9, 14)))
    now = ts_of(SAT, 0) - 86400
    msg = garden_notify.text(db, now)
    assert msg is not None
    nadpis, telo = msg
    assert "Včely" in telo
    assert "Jde o předpověď" in telo


def test_bez_predpovedi_neni_co_posilat(db):
    assert garden_notify.text(db, ts_of(SAT, 0)) is None


def _enable_ntfy(db):
    db.set_setting("garden_enabled", "1")
    db.set_setting("notify_channel", "ntfy")
    db.set_setting("notify_ntfy_url", "https://ntfy.example/hlidac")
    db.set_setting("notify_quiet", "0")


def test_denni_odeslani_jednou_a_jen_zapnute(db, monkeypatch):
    sent = []
    monkeypatch.setattr(garden_notify.notify, "send",
                        lambda st, title, msg, severity="warn": sent.append((title, msg, severity)))
    _insert_forecast(db, day_rows(SAT, good=range(9, 14)))
    now = datetime(2027, 5, 7, 9, 0).timestamp()

    assert garden_notify.daily(db, now) is False          # vypnuto
    _enable_ntfy(db)
    assert garden_notify.daily(db, datetime(2027, 5, 7, 7, 0).timestamp()) is False   # brzy ráno
    assert garden_notify.daily(db, now) is True
    assert garden_notify.daily(db, datetime(2027, 5, 7, 15, 0).timestamp()) is False  # dnes už bylo
    assert len(sent) == 1
    assert sent[0][2] == "info"


def test_bez_kanalu_se_nic_neposle(db, monkeypatch):
    monkeypatch.setattr(garden_notify.notify, "send", lambda *a, **k: pytest.fail("neměl by odejít"))
    db.set_setting("garden_enabled", "1")
    _insert_forecast(db, day_rows(SAT, good=range(9, 14)))
    assert garden_notify.daily(db, datetime(2027, 5, 7, 9, 0).timestamp()) is False


def test_v_nocnim_klidu_se_neposle_a_zitra_ano(db, monkeypatch):
    sent = []
    monkeypatch.setattr(garden_notify.notify, "send", lambda st, t, m, severity="warn": sent.append(t))
    _enable_ntfy(db)
    db.set_setting("notify_quiet", "1")
    db.set_setting("notify_quiet_from", "22:00")
    db.set_setting("notify_quiet_to", "07:00")
    _insert_forecast(db, day_rows(SAT, good=range(9, 14)))
    assert garden_notify.daily(db, datetime(2027, 5, 7, 23, 0).timestamp()) is False
    assert sent == []
