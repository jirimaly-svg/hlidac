"""Přihlášení k routerům TP-Link MR600 s novým firmwarem (prosinec 2026): ECDH P-256 + AES-GCM.

Knihovna tplinkrouterc6u umí u MR600 jen starší výměnu klíčů (ECIES na křivce P-224, AES-CBC, souřadnice
klíče 56 znaků). Nový firmware vydává klíč na křivce P-256 (64 znaků) a celé šifrování přihlášení a požadavků
je jiné (podle JavaScriptu routeru, `tpEncrypt.js` a `forge-noble-encrypt.min.js`):

- data: AES-128-GCM, náhodný klíč relace a náhodný 12bajtový IV u každého požadavku, výstup base64 (data, tag, iv),
- podpis: JSON {ct, webPublicKey, iv, tag}: ECDH s dočasným klíčem na P-256, klíč = SHA-256(x společného bodu)[:16],
  AES-GCM nad textem `key=<base64 klíče>&iv=<base64 iv>&s=<seq>` (při přihlášení) nebo `&s=<seq>` (jinak),
  `seq` = seq z routeru + délka base64 dat; žádné HMAC a žádný otisk hesla,
- přihlášení: POST /cgi/login?data=…&sign=…&Action=1&LoginStatus=0&tag=…&iv=… (text „admin\\nheslo“),
- odpověď: base64 dat + base64 tagu (24 znaků) + base64 iv (16 znaků).

Starší firmware (P-224) dál obsluhuje beze změny knihovna. Co se po přihlášení posílá jinak, než knihovna předpokládá,
se tu dá jen odhadnout; chyby jdou do logu. Když se vrstva nepodaří sestavit, použije se třída z knihovny beze změny
(`client_class`). Nic se nepřihlašuje samo: přihlášení řídí `lte.RouterSignal` (omezený počet pokusů, pauzy)."""
from __future__ import annotations

import logging
import re

log = logging.getLogger(__name__)

P224_HEX, P256_HEX = 56, 64  # délka jedné souřadnice klíče routeru v hex znacích

_cache: dict = {}   # jméno -> (třída z knihovny, naše třída)


def _build():
    import json
    import os
    from base64 import b64decode, b64encode
    from hashlib import sha256
    from time import sleep
    from urllib.parse import quote

    from Crypto.Cipher import AES
    from Crypto.PublicKey.ECC import EccPoint, _curves
    import tplinkrouterc6u as t
    from requests import Response
    from tplinkrouterc6u.common.encryption import EncryptionWrapperMRECC
    from tplinkrouterc6u.common.exception import ClientException

    class Wrapper:
        """Šifrování jedné relace: klíč relace a podpisy podle JavaScriptu routeru."""

        def __init__(self) -> None:
            self._key = os.urandom(16)
            self.key_b64 = b64encode(self._key).decode()

        def encrypt(self, raw: str) -> tuple[str, str, str]:
            iv = os.urandom(12)
            ct, tag = AES.new(self._key, AES.MODE_GCM, nonce=iv).encrypt_and_digest(raw.encode("utf-8"))
            return b64encode(ct).decode(), b64encode(tag).decode(), b64encode(iv).decode()

        def aes_decrypt(self, text: str) -> str:
            text = text.strip()
            try:
                if len(text) <= 40:
                    raise ValueError("příliš krátká")
                ct, tag, iv = text[:-40], b64decode(text[-40:-16]), b64decode(text[-16:])
                plain = AES.new(self._key, AES.MODE_GCM, nonce=iv).decrypt_and_verify(b64decode(ct), tag)
                return plain.decode("utf-8")
            except Exception as exc:
                m = re.search(r'"ret"\s*:\s*"?(\d+)', text)   # nešifrovaná chyba routeru; celý text se nelogují
                raise ClientException("odpověď routeru nejde dešifrovat ({}; délka {}{})".format(
                    exc.__class__.__name__, len(text), f"; ret {m.group(1)}" if m else "")) from None

        def sign(self, iv_b64: str, seq: int, is_login: bool, router_pub_hex: str) -> str:
            plain = f"key={self.key_b64}&iv={iv_b64}&s={seq}" if is_login else f"&s={seq}"
            return self._ecies(plain, router_pub_hex)

        @staticmethod
        def _ecies(plaintext: str, router_pub_hex: str) -> str:
            n = len(router_pub_hex) // 2
            x, y = int(router_pub_hex[:n], 16), int(router_pub_hex[n:], 16)
            router_pub = EccPoint(x, y, curve="p256")   # bod mimo křivku vyhodí ValueError ještě před odesláním
            if router_pub.is_point_at_infinity():
                raise ValueError("klíč routeru není platný bod křivky")
            curve = _curves["p256"]
            e = int.from_bytes(os.urandom(32), "big") % (int(curve.order) - 1) + 1
            eph = curve.G * e
            shared = router_pub * e
            key = sha256(int(shared.x).to_bytes(32, "big")).digest()[:16]
            iv = os.urandom(12)
            ct, tag = AES.new(key, AES.MODE_GCM, nonce=iv).encrypt_and_digest(plaintext.encode("utf-8"))
            web_pub = int(eph.x).to_bytes(32, "big").hex() + int(eph.y).to_bytes(32, "big").hex()
            return json.dumps({"ct": b64encode(ct).decode(), "webPublicKey": web_pub,
                               "iv": b64encode(iv).decode(), "tag": b64encode(tag).decode()},
                              separators=(",", ":"))

    class MR600(t.TPLinkMR600Client):
        _p256 = False

        def _req_ecc_key(self):
            response = ""
            try:
                code, response = self._request(self._get_url(self._url_rsa_key))
                assert code == 200
                parsed = json.loads(response)
                assert parsed.get("ret") == self.HTTP_RET_OK
                x_hex, y_hex, seq = parsed["eccPubKey_X_HEX"], parsed["eccPubKey_Y_HEX"], parsed["seq"]
                assert len(x_hex) == len(y_hex) and len(x_hex) in (P224_HEX, P256_HEX)
                assert str(seq).isnumeric()
            except Exception as exc:
                error = (self.ROUTER_NAME + "- {} - Unknown error ecc_key! Error - {}; Response - {}"
                         .format(self.__class__.__name__, exc, response))
                if self._logger:
                    self._logger.debug(error)
                raise ClientException(error)
            if len(x_hex) == P256_HEX:
                self._p256 = True
                self._token = None
                self.HEADERS = {k: v for k, v in self.HEADERS.items() if k != "TokenID"}
                self._encryption = Wrapper()
                return x_hex + y_hex, int(seq)
            self._p256 = False
            if not isinstance(self._encryption, EncryptionWrapperMRECC):
                self._encryption = EncryptionWrapperMRECC()
            return "224" + x_hex + y_hex, int(seq)

        def _req_login(self) -> None:
            if not self._p256:
                return super()._req_login()
            data, tag, iv = self._encryption.encrypt(self.username + "\n" + self.password)
            seq = int(self._seq) + len(data)
            sign = self._encryption.sign(iv, seq, True, self._ecc_pub_hex)
            # stejně jako prohlížeč: data zakódovaná, podpis (JSON) jen s uvozovkami, tag a iv bez úprav
            url = "{}/cgi/login?data={}&sign={}&Action=1&LoginStatus=0&tag={}&iv={}".format(
                self.host, quote(data, safe="~()*!.'"), sign.replace('"', "%22"), tag, iv)
            self.REQUEST_RETRIES = 1   # login se při chybě 500/406 nesmí opakovat: router počítá chybné pokusy
            try:
                code, response = self._request(url)
            finally:
                del self.REQUEST_RETRIES
            assert code == 200
            ret = self._parse_ret_val(response)
            if ret != self.HTTP_RET_OK:
                raise ClientException(self.ROUTER_NAME + " - Login failed. Error code: {}".format(ret))

        def _req_token(self):
            try:
                return super()._req_token()
            except AssertionError:
                if not self._p256:
                    raise
                raise ClientException("přihlášení přijato, ale token se nepodařilo načíst") from None

        def _request(self, url, method="POST", data_str=None, encrypt=False, is_login=False):
            if not self._p256 or not encrypt:
                return super()._request(url, method, data_str, encrypt, is_login)
            headers = self.HEADERS
            headers["Referer"] = f"{self.host}/"
            if self._token is not None:
                headers["TokenID"] = self._token
            data, tag, iv = self._encryption.encrypt(data_str)
            sign = self._encryption.sign(iv, int(self._seq) + len(data), is_login, self._ecc_pub_hex)
            body = "sign={}\r\ndata={}\r\ntag={}\r\niv={}\r\n".format(sign, data, tag, iv)
            retry, r = 0, Response()
            while retry < self.REQUEST_RETRIES:
                r = self.req.post(url, data=body, headers=headers, timeout=self.timeout, verify=self._verify_ssl)
                if (r.status_code not in [500, 406] and "<title>500 Internal Server Error</title>" not in r.text
                        and "<title>406 Not Acceptable</title>" not in r.text):
                    break
                sleep(0.1)
                retry += 1
            if r.status_code == 200 and r.text != "":
                return r.status_code, self._encryption.aes_decrypt(r.text)
            return r.status_code, r.text

    MR600.__name__ = "TPLinkMR600Client"  # model se ukládá podle jména třídy
    return MR600


def client_class(name: str, lib_class):
    """Pro MR600 vrátí třídu s podporou nového firmwaru, pro ostatní modely třídu z knihovny. Při jakékoli chybě
    sestavení vrací původní třídu: Hlídač se chová jako dřív."""
    if name != "TPLinkMR600Client":
        return lib_class
    try:
        if name not in _cache or _cache[name][0] is not lib_class:
            _cache[name] = (lib_class, _build())
        return _cache[name][1]
    except Exception as exc:
        log.warning("Podpora nového firmwaru MR600 není k dispozici (%s), použije se knihovna", exc)
        return lib_class
