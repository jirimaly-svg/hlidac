// Zpráva uzel -> přijímač přes LoRa a její podpis (HMAC-SHA256, zkrácený na 8 B).
// Bez závislostí na Arduinu, aby šla testovat na PC (pio test -e native).
#pragma once
#include <stdint.h>
#include <stddef.h>
#include <string.h>

namespace vv {

// Verze 2 přidává za hodnoty úlů stáří měření (4 B, v sekundách). Verze 1 (bez stáří) se přijme
// a stáří je 0, aby šla zpráva z dřívějšího firmwaru pořád přečíst.
static const uint8_t MAGIC0 = 'V', MAGIC1 = 'V', VERZE = 2, VERZE_BEZ_STARI = 1;
static const uint8_t MAX_ULU = 6;
static const size_t MAC_LEN = 8;
static const size_t HLAVICKA = 13;   // magic(2) verze(1) uzel(1) seq(4) bat_mv(2) teplota_x10(2) n(1)
static const size_t STARI_LEN = 4;  // stáří měření v sekundách (od verze 2), za hodnotami úlů
static const uint32_t MAX_STARI_S = 7 * 24 * 3600;   // déle čekající měření uzel zahodí (Hlídač by čas nepřijal)
static const size_t MAX_ZPRAVA = HLAVICKA + 4 * MAX_ULU + STARI_LEN + MAC_LEN;
static const int32_t CHYBA = INT32_MIN;   // úl nezměřen (HX711 neodpověděl)

struct Mereni {
  uint8_t uzel = 1;
  uint32_t seq = 0;
  uint16_t bat_mv = 0;
  int16_t teplota_x10 = 0;
  uint8_t n = 0;
  int32_t raw[MAX_ULU] = {0};
  uint32_t stari_s = 0;   // před kolika sekundami se měřilo (0 = právě teď)
};

// ------------------------------------------------------------------ SHA-256 (FIPS 180-4)
struct Sha256 {
  uint32_t h[8];
  uint8_t buf[64];
  uint64_t len = 0;
  size_t used = 0;

  static uint32_t ror(uint32_t x, int n) { return (x >> n) | (x << (32 - n)); }

  Sha256() {
    static const uint32_t init[8] = {0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
                                     0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19};
    memcpy(h, init, sizeof(h));
  }

  void blok(const uint8_t* p) {
    static const uint32_t k[64] = {
        0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
        0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
        0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
        0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
        0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
        0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
        0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
        0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2};
    uint32_t w[64];
    for (int i = 0; i < 16; i++)
      w[i] = (uint32_t)p[4 * i] << 24 | (uint32_t)p[4 * i + 1] << 16 | (uint32_t)p[4 * i + 2] << 8 | p[4 * i + 3];
    for (int i = 16; i < 64; i++) {
      uint32_t s0 = ror(w[i - 15], 7) ^ ror(w[i - 15], 18) ^ (w[i - 15] >> 3);
      uint32_t s1 = ror(w[i - 2], 17) ^ ror(w[i - 2], 19) ^ (w[i - 2] >> 10);
      w[i] = w[i - 16] + s0 + w[i - 7] + s1;
    }
    uint32_t a = h[0], b = h[1], c = h[2], d = h[3], e = h[4], f = h[5], g = h[6], hh = h[7];
    for (int i = 0; i < 64; i++) {
      uint32_t t1 = hh + (ror(e, 6) ^ ror(e, 11) ^ ror(e, 25)) + ((e & f) ^ (~e & g)) + k[i] + w[i];
      uint32_t t2 = (ror(a, 2) ^ ror(a, 13) ^ ror(a, 22)) + ((a & b) ^ (a & c) ^ (b & c));
      hh = g; g = f; f = e; e = d + t1; d = c; c = b; b = a; a = t1 + t2;
    }
    h[0] += a; h[1] += b; h[2] += c; h[3] += d; h[4] += e; h[5] += f; h[6] += g; h[7] += hh;
  }

  void update(const uint8_t* p, size_t n) {
    len += n;
    while (n) {
      size_t k = 64 - used < n ? 64 - used : n;
      memcpy(buf + used, p, k);
      used += k; p += k; n -= k;
      if (used == 64) { blok(buf); used = 0; }
    }
  }

  void final(uint8_t out[32]) {
    uint64_t bits = len * 8;
    uint8_t pad = 0x80;
    update(&pad, 1);
    uint8_t z = 0;
    while (used != 56) update(&z, 1);
    uint8_t l[8];
    for (int i = 0; i < 8; i++) l[i] = (uint8_t)(bits >> (56 - 8 * i));
    update(l, 8);
    for (int i = 0; i < 8; i++) {
      out[4 * i] = h[i] >> 24; out[4 * i + 1] = h[i] >> 16; out[4 * i + 2] = h[i] >> 8; out[4 * i + 3] = h[i];
    }
  }
};

inline void hmac_sha256(const uint8_t* key, size_t klen, const uint8_t* msg, size_t mlen, uint8_t out[32]) {
  uint8_t k[64] = {0};
  if (klen > 64) { Sha256 s; s.update(key, klen); s.final(k); } else memcpy(k, key, klen);
  uint8_t ipad[64], opad[64];
  for (int i = 0; i < 64; i++) { ipad[i] = k[i] ^ 0x36; opad[i] = k[i] ^ 0x5c; }
  uint8_t inner[32];
  Sha256 a; a.update(ipad, 64); a.update(msg, mlen); a.final(inner);
  Sha256 b; b.update(opad, 64); b.update(inner, 32); b.final(out);
}

// ------------------------------------------------------------------ zpráva
inline void put16(uint8_t* p, uint16_t v) { p[0] = v; p[1] = v >> 8; }
inline void put32(uint8_t* p, uint32_t v) { for (int i = 0; i < 4; i++) p[i] = v >> (8 * i); }
inline uint16_t get16(const uint8_t* p) { return p[0] | (uint16_t)p[1] << 8; }
inline uint32_t get32(const uint8_t* p) {
  return p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

// Zabalí měření a podepíše. Vrací délku zprávy (0 = chyba).
inline size_t zabal(const Mereni& m, const uint8_t* klic, size_t klen, uint8_t* out) {
  if (m.n == 0 || m.n > MAX_ULU) return 0;
  out[0] = MAGIC0; out[1] = MAGIC1; out[2] = VERZE; out[3] = m.uzel;
  put32(out + 4, m.seq); put16(out + 8, m.bat_mv); put16(out + 10, (uint16_t)m.teplota_x10); out[12] = m.n;
  for (uint8_t i = 0; i < m.n; i++) put32(out + HLAVICKA + 4 * i, (uint32_t)m.raw[i]);
  size_t len = HLAVICKA + 4 * m.n;
  put32(out + len, m.stari_s);
  len += STARI_LEN;
  uint8_t mac[32];
  hmac_sha256(klic, klen, out, len, mac);
  memcpy(out + len, mac, MAC_LEN);
  return len + MAC_LEN;
}

// Ověří podpis a rozbalí. false = cizí, poškozená nebo podvržená zpráva.
// Verze 1 (bez stáří) se přijme se stářím 0; verze 2 má stáří za hodnotami úlů.
inline bool rozbal(const uint8_t* p, size_t len, const uint8_t* klic, size_t klen, Mereni& m) {
  if (len < HLAVICKA + MAC_LEN || p[0] != MAGIC0 || p[1] != MAGIC1) return false;
  const uint8_t verze = p[2];
  if (verze != VERZE_BEZ_STARI && verze != VERZE) return false;
  const size_t stari_len = verze == VERZE_BEZ_STARI ? 0 : STARI_LEN;
  uint8_t n = p[12];
  if (n == 0 || n > MAX_ULU || len != HLAVICKA + 4 * (size_t)n + stari_len + MAC_LEN) return false;
  uint8_t mac[32];
  hmac_sha256(klic, klen, p, len - MAC_LEN, mac);
  uint8_t diff = 0;                                   // porovnání v konstantním čase
  for (size_t i = 0; i < MAC_LEN; i++) diff |= mac[i] ^ p[len - MAC_LEN + i];
  if (diff) return false;
  m.uzel = p[3]; m.seq = get32(p + 4); m.bat_mv = get16(p + 8); m.teplota_x10 = (int16_t)get16(p + 10); m.n = n;
  for (uint8_t i = 0; i < n; i++) m.raw[i] = (int32_t)get32(p + HLAVICKA + 4 * i);
  m.stari_s = stari_len ? get32(p + HLAVICKA + 4 * n) : 0;
  return true;
}

// ------------------------------------------------------------------ odpověď přijímač -> uzel
// Přijímač po každé platné zprávě odpoví, jak silně ji slyšel. Uzel v testu dosahu to ukáže
// na displeji (v běžném provozu uzel hned usne a odpověď neposlouchá). Jiný magic ('V','O')
// než u měření, aby odpověď nešla vydávat za měření a naopak.
static const uint8_t MAGIC_ODP = 'O';
static const size_t ODPOVED_LEN = 11 + MAC_LEN;   // magic(2) verze(1) uzel(1) seq(4) rssi_x10(2) snr_x4(1)

struct Odpoved {
  uint8_t uzel = 1;
  uint32_t seq = 0;       // pořadové číslo zprávy, na kterou se odpovídá
  int16_t rssi_x10 = 0;   // jak silně přijímač slyšel uzel (dBm × 10)
  int8_t snr_x4 = 0;      // odstup signálu od šumu (dB × 4)
};

inline size_t zabal_odpoved(const Odpoved& o, const uint8_t* klic, size_t klen, uint8_t* out) {
  out[0] = MAGIC0; out[1] = MAGIC_ODP; out[2] = VERZE; out[3] = o.uzel;
  put32(out + 4, o.seq); put16(out + 8, (uint16_t)o.rssi_x10); out[10] = (uint8_t)o.snr_x4;
  uint8_t mac[32];
  hmac_sha256(klic, klen, out, 11, mac);
  memcpy(out + 11, mac, MAC_LEN);
  return ODPOVED_LEN;
}

inline bool rozbal_odpoved(const uint8_t* p, size_t len, const uint8_t* klic, size_t klen, Odpoved& o) {
  if (len != ODPOVED_LEN || p[0] != MAGIC0 || p[1] != MAGIC_ODP || p[2] != VERZE) return false;
  uint8_t mac[32];
  hmac_sha256(klic, klen, p, 11, mac);
  uint8_t diff = 0;
  for (size_t i = 0; i < MAC_LEN; i++) diff |= mac[i] ^ p[11 + i];
  if (diff) return false;
  o.uzel = p[3]; o.seq = get32(p + 4); o.rssi_x10 = (int16_t)get16(p + 8); o.snr_x4 = (int8_t)p[10];
  return true;
}

// Ztracené zprávy mezi dvěma přijatými (mezera v pořadových číslech). Velký skok = uzel se
// restartoval (pořadí poskočí o 64), ten se za ztrátu nepočítá.
inline uint32_t ztraceno(uint32_t seq, uint32_t posledni, bool prvni) {
  if (prvni || seq <= posledni) return 0;
  uint32_t mezera = seq - posledni - 1;
  return mezera > 40 ? 0 : mezera;
}

// Okno přijatých pořadových čísel jednoho uzlu (64 míst). Uzel po výpadku příjmu posílá staré
// měření z fronty, takže přijímač nesmí zahodit každé číslo menší než poslední přijaté. Proto:
// nová čísla v okně projdou (i doplněná z fronty), duplicita (přehrání nebo opakovaný přenos po
// ztracené odpovědi) a číslo mimo okno projdou ne.
struct Okno {
  uint32_t nejvyssi = 0;
  uint64_t videno = 0;      // bit k = pořadové číslo (nejvyssi - k) už přijato
  bool prazdne = true;
};

// true = zprávu přeposlat do Hlídače (je nová). Potvrdit ji uzlu se smí i tak, aby přestal opakovat.
inline bool nova(Okno& o, uint32_t seq) {
  if (o.prazdne) { o.prazdne = false; o.nejvyssi = seq; o.videno = 1; return true; }
  if (seq > o.nejvyssi) {
    uint32_t posun = seq - o.nejvyssi;
    o.videno = posun >= 64 ? 0 : o.videno << posun;
    o.videno |= 1;
    o.nejvyssi = seq;
    return true;
  }
  uint32_t vzdal = o.nejvyssi - seq;
  if (vzdal >= 64) return false;
  uint64_t bit = (uint64_t)1 << vzdal;
  if (o.videno & bit) return false;
  o.videno |= bit;
  return true;
}

// ------------------------------------------------------------------ fronta nepotvrzených měření (uzel)
// Záznam ve frontě v RTC paměti. Struktury nemají výchozí hodnoty (NSDMI): globální RTC objekt
// by se při každém probuzení konstruoval znovu a fronta by se vymazala.
struct Zaznam {
  uint32_t seq;
  uint32_t cas_s;        // čas měření v sekundách od prvního startu uzlu (RTC čítač uzlu)
  uint16_t bat_mv;
  int16_t teplota_x10;
  uint8_t uzel;
  uint8_t n;
  int32_t raw[MAX_ULU];
};

// Kruhová fronta: při plné frontě se zahodí nejstarší. Vždy se posílá a maže od nejstaršího.
static const uint8_t FRONTA_MAX = 48;
struct Fronta {
  Zaznam z[FRONTA_MAX];
  uint8_t n;     // počet čekajících
  uint8_t zac;   // index nejstaršího

  void vynuluj() { n = 0; zac = 0; }
  void pridej(const Zaznam& x) {
    if (n == FRONTA_MAX) { zac = (zac + 1) % FRONTA_MAX; n--; }
    z[(zac + n) % FRONTA_MAX] = x;
    n++;
  }
  Zaznam& nejstarsi() { return z[zac]; }   // volat jen při n > 0
  void zahod_nejstarsi() { zac = (zac + 1) % FRONTA_MAX; n--; }
};

// Jméno čidla v Hlídači: uzel 1 -> "ul-1" … "ul-6", další uzly "ul2-1" …
inline void jmeno_cidla(uint8_t uzel, uint8_t ul, char* out, size_t n) {
  char buf[16];
  if (uzel <= 1) { buf[0] = 'u'; buf[1] = 'l'; buf[2] = '-'; buf[3] = '0' + ul; buf[4] = 0; }
  else { buf[0] = 'u'; buf[1] = 'l'; buf[2] = '0' + (uzel % 10); buf[3] = '-'; buf[4] = '0' + ul; buf[5] = 0; }
  strncpy(out, buf, n); out[n - 1] = 0;
}

}  // namespace vv
