"""Přihlášení k routerům TP-Link MR600 s novým firmwarem (křivka P-256).

Knihovna tplinkrouterc6u umí u MR600 jen výměnu klíčů ECIES přes křivku NIST P-224 (souřadnice klíče
56 znaků). Nový firmware (prosinec 2026) vydává klíč na křivce P-256 (64 znaků) a knihovna ho odmítne:
„Unknown error ecc_key!“. Tady je tenká vrstva nad knihovnou, která rozliší křivku podle délky souřadnice
a jinak nic nemění. Když se vrstva nepodaří sestavit, použije se třída z knihovny beze změny (`client_class`).
Nic se nepřihlašuje samo: přihlášení řídí `lte.RouterSignal` stejně jako dřív (omezený počet pokusů)."""
from __future__ import annotations

import logging

log = logging.getLogger(__name__)

# délka jedné souřadnice v hex znacích -> (křivka, bajtů na souřadnici, předpona ve výměně klíčů)
CURVES = {56: ("p224", 28, "224"), 64: ("p256", 32, "256")}

_cache: dict = {}   # jméno -> (třída z knihovny, naše třída)


def _build():
    from Crypto import Random
    from Crypto.Cipher import AES
    from Crypto.Hash import SHA256
    from Crypto.PublicKey.ECC import EccPoint, _curves
    from Crypto.Util.Padding import pad
    from json import loads as json_loads
    import tplinkrouterc6u as t
    from tplinkrouterc6u.common.encryption import EncryptionWrapperMRECC
    from tplinkrouterc6u.common.exception import ClientException

    class Wrapper(EncryptionWrapperMRECC):
        def _ecies_encrypt(self, plaintext: str, ecc_pub_hex: str) -> dict:
            n = (len(ecc_pub_hex) - 3) // 2
            name, size, prefix = CURVES[n]
            assert ecc_pub_hex[:3] == prefix
            x = int(ecc_pub_hex[3:3 + n], 16)
            y = int(ecc_pub_hex[3 + n:3 + 2 * n], 16)
            router_pub = EccPoint(x, y, curve=name)
            curve = _curves[name]
            order = int(curve.order)
            e = int.from_bytes(Random.get_random_bytes(32), "big") % (order - 1) + 1
            ephemeral = curve.G * e
            tag_hex = (int(ephemeral.x).to_bytes(size, "big") + int(ephemeral.y).to_bytes(size, "big")).hex()
            shared = router_pub * e
            kem_key = SHA256.new(int(shared.x).to_bytes(size, "big")).digest()[:16]
            iv = Random.get_random_bytes(16)
            ct = AES.new(kem_key, AES.MODE_CBC, iv=iv).encrypt(pad(plaintext.encode("utf-8"), 16))
            return {"iv": iv.hex(), "ct": ct.hex(), "tag": tag_hex}

    class MR600(t.TPLinkMR600Client):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._encryption = Wrapper()

        def _req_ecc_key(self):
            response = ""
            try:
                code, response = self._request(self._get_url(self._url_rsa_key))
                assert code == 200
                parsed = json_loads(response)
                assert parsed.get("ret") == self.HTTP_RET_OK
                x_hex, y_hex, seq = parsed["eccPubKey_X_HEX"], parsed["eccPubKey_Y_HEX"], parsed["seq"]
                assert len(x_hex) == len(y_hex) and len(x_hex) in CURVES
                assert str(seq).isnumeric()
            except Exception as exc:
                error = (self.ROUTER_NAME + "- {} - Unknown error ecc_key! Error - {}; Response - {}"
                         .format(self.__class__.__name__, exc, response))
                if self._logger:
                    self._logger.debug(error)
                raise ClientException(error)
            return CURVES[len(x_hex)][2] + x_hex + y_hex, int(seq)

    MR600.__name__ = "TPLinkMR600Client"  # model se ukládá podle jména třídy
    return MR600


def client_class(name: str, lib_class):
    """Pro MR600 vrátí třídu s podporou P-256, pro ostatní modely třídu z knihovny. Při jakékoli chybě
    sestavení vrací původní třídu: Hlídač se chová jako dřív."""
    if name != "TPLinkMR600Client":
        return lib_class
    try:
        if name not in _cache or _cache[name][0] is not lib_class:
            _cache[name] = (lib_class, _build())
        return _cache[name][1]
    except Exception as exc:
        log.warning("Podpora křivky P-256 pro MR600 není k dispozici (%s), použije se knihovna", exc)
        return lib_class
