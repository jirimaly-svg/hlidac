"""MR600: výměna klíčů ECIES funguje na křivkách P-224 (starší firmware) i P-256 (firmware z prosince 2026)."""
import json
from base64 import b64decode, b64encode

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


def _mr600(**kw):
    import tplinkrouterc6u as t
    return mr600_ecc.client_class("TPLinkMR600Client", t.TPLinkMR600Client)("https://192.168.1.1", "tajne-heslo", timeout=1, **kw)


def _router_decrypt_sign(sign_json, d):
    """Strana routeru: z dočasného klíče a svého soukromého klíče odvodí klíč relace a rozšifruje podpis."""
    sign = json.loads(sign_json)
    pub = bytes.fromhex(sign["webPublicKey"])
    eph = EccPoint(int.from_bytes(pub[:32], "big"), int.from_bytes(pub[32:], "big"), curve="p256")
    key = SHA256.new(int((eph * d).x).to_bytes(32, "big")).digest()[:16]
    cipher = AES.new(key, AES.MODE_GCM, nonce=b64decode(sign["iv"]))
    return cipher.decrypt_and_verify(b64decode(sign["ct"]), b64decode(sign["tag"])).decode()


def test_novy_firmware_klic_p256_prihlaseni_odpovida_javascriptu_routeru():
    from urllib.parse import parse_qs, unquote, urlparse
    d, x, y = _router_key("p256", 32)
    c = _mr600()
    seen = {}

    def fake_request(self_url, *a, **k):
        seen.setdefault("urls", []).append(self_url)
        if "getParm" in self_url or "/cgi/get" in self_url:
            return 200, json.dumps({"eccPubKey_X_HEX": x, "eccPubKey_Y_HEX": y, "userSetting": 1,
                                    "seq": "781656073", "ret": 0})
        return 200, '{"ret":0}'

    c._request = fake_request
    assert c.supports() is True and c._p256 is True
    c._ecc_pub_hex, c._seq = c._req_ecc_key()     # jako authorize()
    assert c._ecc_pub_hex == x + y and c._seq == 781656073
    c._req_login()
    url = seen["urls"][-1]
    q = parse_qs(urlparse(url).query)
    assert url.startswith("https://192.168.1.1/cgi/login?data=") and q["Action"] == ["1"] and q["LoginStatus"] == ["0"]
    # prohlížeč nechává „+“ v tagu a iv; podpis je JSON se čtyřmi poli v pořadí ct, webPublicKey, iv, tag
    sign_raw = url.split("&sign=")[1].split("&Action=")[0]
    sign = json.loads(unquote(sign_raw))
    assert list(sign) == ["ct", "webPublicKey", "iv", "tag"] and len(sign["webPublicKey"]) == 128
    plain = _router_decrypt_sign(unquote(sign_raw), d)
    data_b64 = unquote(url.split("data=")[1].split("&sign=")[0])
    iv = url.split("&iv=")[1]
    tag = url.split("&tag=")[1].split("&iv=")[0]
    assert plain == f"key={c._encryption.key_b64}&iv={iv}&s={781656073 + len(data_b64)}"
    # heslo: router ho rozšifruje klíčem relace z podpisu
    key = b64decode(plain.split("key=")[1].split("&")[0])
    login = AES.new(key, AES.MODE_GCM, nonce=b64decode(iv)).decrypt_and_verify(b64decode(data_b64), b64decode(tag))
    assert login.decode() == "admin\ntajne-heslo"
    assert "tajne-heslo" not in url


def test_dalsi_pozadavky_maji_podpis_bez_klice_a_odpoved_se_rozsifruje():
    d, x, y = _router_key("p256", 32)
    c = _mr600()
    real_request = c._request
    c._request = lambda *a, **k: (200, json.dumps({"eccPubKey_X_HEX": x, "eccPubKey_Y_HEX": y, "seq": "100", "ret": 0}))
    c._ecc_pub_hex, c._seq = c._req_ecc_key()      # jako authorize(): vznikne relace s klíčem
    c._request = real_request
    sent = {}

    class R:
        status_code, text = 200, ""

    def post(url, data=None, headers=None, **k):
        sent["body"] = data
        key = c._encryption._key
        ct, tag = AES.new(key, AES.MODE_GCM, nonce=b"0123456789ab").encrypt_and_digest(b"[cgi]0\n$.ret=0;")
        R.text = b64encode(ct).decode() + b64encode(tag).decode() + b64encode(b"0123456789ab").decode()
        return R

    c.req = type("S", (), {"post": staticmethod(post)})
    code, text = c._request("https://192.168.1.1/cgi_gdpr", data_str="1&5\r\n[a]0,0\r\n", encrypt=True)
    assert code == 200 and text == "[cgi]0\n$.ret=0;"
    lines = sent["body"].split("\r\n")
    assert [ln.split("=", 1)[0] for ln in lines[:4]] == ["sign", "data", "tag", "iv"]
    sign = lines[0].split("=", 1)[1]
    assert _router_decrypt_sign(sign, d) == f"&s={100 + len(lines[1].split('=', 1)[1])}"


def test_starsi_firmware_p224_zustava_na_knihovne():
    import tplinkrouterc6u as t
    from tplinkrouterc6u.common.encryption import EncryptionWrapperMRECC
    _, x, y = _router_key("p224", 28)
    c = _mr600()
    c._request = lambda *a, **k: (200, json.dumps({"eccPubKey_X_HEX": x, "eccPubKey_Y_HEX": y, "seq": "7", "ret": 0}))
    pub, seq = c._req_ecc_key()
    assert pub == "224" + x + y and seq == 7 and c._p256 is False
    assert isinstance(c._encryption, EncryptionWrapperMRECC) and isinstance(c, t.TPLinkMR600Client)


def test_bod_mimo_krivku_se_odmitne_pred_odeslanim_prihlaseni():
    _, x, y = _router_key("p256", 32)
    bad_y = y[:-1] + ("0" if y[-1] != "0" else "1")
    c = _mr600()
    c._request = lambda *a, **k: (200, json.dumps({"eccPubKey_X_HEX": x, "eccPubKey_Y_HEX": bad_y, "seq": "1", "ret": 0}))
    c._ecc_pub_hex, c._seq = c._req_ecc_key()
    with pytest.raises(ValueError):
        c._req_login()


def test_neznama_delka_klice_se_odmitne_stejnou_chybou_jako_drive():
    from tplinkrouterc6u.common.exception import ClientException
    c = _mr600()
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


def test_login_se_neopakuje_pri_chybe_500():
    d, x, y = _router_key("p256", 32)
    c = _mr600()
    real = c._request
    c._request = lambda *a, **k: (200, json.dumps({"eccPubKey_X_HEX": x, "eccPubKey_Y_HEX": y, "seq": "1", "ret": 0}))
    c._ecc_pub_hex, c._seq = c._req_ecc_key()
    c._request = real
    n = []

    class R:
        status_code, text = 500, "<title>500 Internal Server Error</title>"

    c.req = type("S", (), {"post": staticmethod(lambda *a, **k: n.append(1) or R)})
    with pytest.raises(Exception):
        c._req_login()
    assert len(n) == 1 and "REQUEST_RETRIES" not in vars(c)


def test_bod_v_nekonecnu_a_stary_token():
    d, x, y = _router_key("p256", 32)
    c = _mr600()
    c.HEADERS = dict(c.HEADERS, TokenID="stary")
    c._request = lambda *a, **k: (200, json.dumps({"eccPubKey_X_HEX": "0" * 64, "eccPubKey_Y_HEX": "0" * 64,
                                                    "seq": "1", "ret": 0}))
    c._ecc_pub_hex, c._seq = c._req_ecc_key()
    assert "TokenID" not in c.HEADERS and c._token is None
    with pytest.raises(ValueError):
        c._req_login()


def test_nesifrovana_chyba_routeru_ma_v_hlasce_ret_ale_ne_text():
    from tplinkrouterc6u.common.exception import ClientException
    c = _mr600()
    c._request = lambda *a, **k: (200, json.dumps({"eccPubKey_X_HEX": "ab" * 32, "eccPubKey_Y_HEX": "cd" * 32,
                                                    "seq": "1", "ret": 0}))
    c._req_ecc_key()
    with pytest.raises(ClientException) as e:
        c._encryption.aes_decrypt('{"ret":71234,"mac":"AA:BB:CC:DD:EE:FF"}')
    assert "71234" in str(e.value) and "AA:BB" not in str(e.value)
