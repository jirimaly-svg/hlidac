"""MR600: výměna klíčů ECIES funguje na křivkách P-224 (starší firmware) i P-256 (firmware z prosince 2026)."""
import json

import pytest

pytest.importorskip("tplinkrouterc6u")
from Crypto.Cipher import AES  # noqa: E402
from Crypto.Hash import SHA256  # noqa: E402
from Crypto.PublicKey.ECC import EccPoint, _curves  # noqa: E402
from Crypto.Util.Padding import unpad  # noqa: E402

from hlidac import mr600_ecc  # noqa: E402


def _router_key(name, size):
    curve = _curves[name]
    d = 123456789123456789123456789 % int(curve.order)
    pub = curve.G * d
    return d, int(pub.x).to_bytes(size, "big").hex().upper(), int(pub.y).to_bytes(size, "big").hex().upper()


@pytest.mark.parametrize("name,size,prefix", [("p224", 28, "224"), ("p256", 32, "256")])
def test_klient_prijme_klic_routeru_a_zasifruje_tak_ze_ho_router_precte(name, size, prefix):
    import tplinkrouterc6u as t
    cls = mr600_ecc.client_class("TPLinkMR600Client", t.TPLinkMR600Client)
    d, x, y = _router_key(name, size)
    c = cls("https://192.168.1.1", "heslo-pro-test", timeout=1)
    c._request = lambda url, *a, **k: (200, json.dumps(
        {"eccPubKey_X_HEX": x, "eccPubKey_Y_HEX": y, "userSetting": 1, "seq": "781656073", "ret": 0}))
    pub_hex, seq = c._req_ecc_key()
    assert pub_hex == prefix + x + y and seq == 781656073 and c.supports() is True
    # strana routeru: z efemérního klíče a svého soukromého klíče odvodí stejný klíč a text rozšifruje
    sign = json.loads(c._encryption.get_signature(seq, True, "hash", pub_hex, "hm"))
    tag = bytes.fromhex(sign["tag"])
    eph = EccPoint(int.from_bytes(tag[:size], "big"), int.from_bytes(tag[size:], "big"), curve=name)
    shared = eph * d
    key = SHA256.new(int(shared.x).to_bytes(size, "big")).digest()[:16]
    plain = unpad(AES.new(key, AES.MODE_CBC, iv=bytes.fromhex(sign["iv"])).decrypt(bytes.fromhex(sign["ct"])), 16)
    assert plain.decode().startswith("key=") and "&h=hash&s=781656073" in plain.decode()


def test_neznama_delka_klice_se_odmitne_stejnou_chybou_jako_drive():
    import tplinkrouterc6u as t
    from tplinkrouterc6u.common.exception import ClientException
    c = mr600_ecc.client_class("TPLinkMR600Client", t.TPLinkMR600Client)("https://192.168.1.1", "x", timeout=1)
    c._request = lambda url, *a, **k: (200, json.dumps(
        {"eccPubKey_X_HEX": "AB" * 20, "eccPubKey_Y_HEX": "CD" * 20, "seq": "1", "ret": 0}))
    with pytest.raises(ClientException, match="Unknown error ecc_key"):
        c._req_ecc_key()


def test_ostatni_modely_a_chyba_sestaveni_vraci_tridu_z_knihovny(monkeypatch):
    class Lib:
        pass
    assert mr600_ecc.client_class("TPLinkMRClient", Lib) is Lib
    monkeypatch.setattr(mr600_ecc, "_cache", {})
    monkeypatch.setattr(mr600_ecc, "_build", lambda: (_ for _ in ()).throw(RuntimeError("x")))
    assert mr600_ecc.client_class("TPLinkMR600Client", Lib) is Lib


def test_p224_dava_stejny_vysledek_jako_knihovna(monkeypatch):
    """Naše vrstva na staré křivce musí být bajt po bajtu totéž co knihovna (stejná „náhoda“)."""
    import random

    import tplinkrouterc6u as t
    from Crypto import Random
    from tplinkrouterc6u.common.encryption import EncryptionWrapperMRECC
    d, x, y = _router_key("p224", 28)
    ours = mr600_ecc.client_class("TPLinkMR600Client", t.TPLinkMR600Client)("https://192.168.1.1", "x", timeout=1)
    out = []
    for wrapper in (EncryptionWrapperMRECC(), ours._encryption):
        rnd = random.Random(7)
        monkeypatch.setattr(Random, "get_random_bytes", lambda n: bytes(rnd.getrandbits(8) for _ in range(n)))
        out.append(wrapper._ecies_encrypt("key=1&iv=2&h=3&s=4", "224" + x + y))
    assert out[0] == out[1]


def test_bod_mimo_krivku_se_odmitne_pred_odeslanim_prihlaseni():
    import tplinkrouterc6u as t
    _, x, y = _router_key("p256", 32)
    bad_y = y[:-1] + ("0" if y[-1] != "0" else "1")
    c = mr600_ecc.client_class("TPLinkMR600Client", t.TPLinkMR600Client)("https://192.168.1.1", "x", timeout=1)
    with pytest.raises(ValueError):
        c._encryption.get_signature(1, True, "h", "256" + x + bad_y, "hm")


def test_find_client_zname_model_mr600_pouzije_novou_tridu_se_stejnym_jmenem():
    from hlidac import lte
    sig = lte.RouterSignal("http://192.168.1.1", "x", model="TPLinkMR600Client")
    cls = sig._find_client()
    assert cls.__name__ == "TPLinkMR600Client" and cls.__module__ == "hlidac.mr600_ecc"


def test_kod_71233_je_spatne_heslo_a_do_logu_nejde_data_ani_sign(caplog):
    from hlidac import lte
    exc = Exception("TP Link Router MR600 - Login failed. Error code: 71233")
    assert lte.is_auth_error(exc) and "heslo" in lte.router_error_text(exc)
    assert not lte.is_auth_error(Exception("Login failed. Error code: 712330"))
    text = "Max retries exceeded with url: /cgi/login?data=TAJNE1&sign=TAJNE2&Action=1"
    red = lte.redact(text)
    assert "TAJNE" not in red and "data=…" in red and "sign=…" in red and "Action=1" in red


def test_ulozeny_model_s_rsa_se_zapomene_kdyz_router_uz_vydava_ecc_klic():
    from hlidac import lte
    err = ('TP Link Router MR- TPLinkMRClient - Unknown error rsa_key! Response - '
           '{"eccPubKey_X_HEX":"AA","eccPubKey_Y_HEX":"BB","ret":0}')

    class Boom:
        def __init__(self, *a, **k):
            pass

        def authorize(self):
            raise Exception(err)

    sig = lte.RouterSignal("http://192.168.1.1", "x", model="TPLinkMRClient")
    sig._cls = Boom
    with pytest.raises(lte.RouterLoginError):
        sig.read()
    assert sig._cls is None and sig.model is None
