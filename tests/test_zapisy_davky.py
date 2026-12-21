"""Zapisovací vlákno sbírá události do dávek, aby se na SD kartu nezapisovalo každou sekundu."""
import queue
import time

from hlidac import store


class _Rec:
    FLUSH_SECONDS = 15.0
    MAX_BATCH = store.Recorder.MAX_BATCH

    def __init__(self, items):
        import threading
        self._stop = threading.Event()
        self.queue = queue.Queue()
        for it in items:
            self.queue.put(it)


def test_udalosti_se_spoji_do_jedne_davky():
    r = _Rec(list(range(5)))
    r.FLUSH_SECONDS = 0.05
    batch = store.Recorder._next_batch(r)
    assert batch == [0, 1, 2, 3, 4]


def test_prazdna_fronta_vrati_prazdny_seznam():
    r = _Rec([])
    r.FLUSH_SECONDS = 0.01
    assert store.Recorder._next_batch(r) == []


def test_davka_se_ukonci_i_bez_cekani_na_celou_dobu():
    r = _Rec([1])
    r.FLUSH_SECONDS = 60.0
    r.MAX_BATCH = 1
    t = time.monotonic()
    assert store.Recorder._next_batch(r) == [1]
    assert time.monotonic() - t < 5


def test_pri_vypinani_se_davka_zapise_hned():
    r = _Rec([1, 2])
    r.FLUSH_SECONDS = 60.0
    r._stop.set()
    t = time.monotonic()
    assert store.Recorder._next_batch(r) == [1]       # nečeká 60 s, vrátí hned
    assert time.monotonic() - t < 2


def test_vychozi_interval_v_produkci_je_15_s():
    import importlib
    import hlidac.store as st
    src = (importlib.util.find_spec("hlidac.store").origin)
    assert "FLUSH_SECONDS = 15.0" in open(src, encoding="utf-8").read()
