// Testy formátu zprávy a podpisu (běží na PC: pio test -e native).
#include <unity.h>
#include "zprava.h"
#include "telo.h"

using namespace vv;

static void hex(const uint8_t* p, size_t n, char* out) {
  static const char* d = "0123456789abcdef";
  for (size_t i = 0; i < n; i++) { out[2 * i] = d[p[i] >> 4]; out[2 * i + 1] = d[p[i] & 15]; }
  out[2 * n] = 0;
}

void test_sha256_prazdny_a_abc() {
  uint8_t o[32]; char s[65];
  { Sha256 h; h.final(o); hex(o, 32, s);
    TEST_ASSERT_EQUAL_STRING("e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855", s); }
  { Sha256 h; h.update((const uint8_t*)"abc", 3); h.final(o); hex(o, 32, s);
    TEST_ASSERT_EQUAL_STRING("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", s); }
  {  // přes hranici bloku (56 a víc bajtů)
    const char* t = "abcdbcdecdefdefgefghfghighijhijkijkljklmklmnlmnomnopnopq";
    Sha256 h; h.update((const uint8_t*)t, strlen(t)); h.final(o); hex(o, 32, s);
    TEST_ASSERT_EQUAL_STRING("248d6a61d20638b8e5c026930c3e6039a33ce45964ff2167f6ecedd419db06c1", s); }
}

void test_hmac_rfc4231() {
  uint8_t o[32]; char s[65];
  const char* msg = "what do ya want for nothing?";
  hmac_sha256((const uint8_t*)"Jefe", 4, (const uint8_t*)msg, strlen(msg), o); hex(o, 32, s);
  TEST_ASSERT_EQUAL_STRING("5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843", s);
  uint8_t key[131]; memset(key, 0xaa, sizeof(key));    // klíč delší než blok
  const char* m2 = "Test Using Larger Than Block-Size Key - Hash Key First";
  hmac_sha256(key, sizeof(key), (const uint8_t*)m2, strlen(m2), o); hex(o, 32, s);
  TEST_ASSERT_EQUAL_STRING("60e431591ee0b67f0d8a26aacbf5b77f8e0bc6213728c5140546040f0ee37f54", s);
}

static const char* KLIC = "tajny-klic-vcelin-2026";

void test_zabal_rozbal() {
  Mereni m; m.uzel = 1; m.seq = 1234; m.bat_mv = 4870; m.teplota_x10 = -125; m.n = 3;
  m.raw[0] = 8123456; m.raw[1] = -2000000; m.raw[2] = CHYBA;
  m.stari_s = 3600;
  uint8_t buf[MAX_ZPRAVA];
  size_t len = zabal(m, (const uint8_t*)KLIC, strlen(KLIC), buf);
  TEST_ASSERT_EQUAL(HLAVICKA + 12 + STARI_LEN + MAC_LEN, len);
  Mereni r;
  TEST_ASSERT_TRUE(rozbal(buf, len, (const uint8_t*)KLIC, strlen(KLIC), r));
  TEST_ASSERT_EQUAL(1234, r.seq); TEST_ASSERT_EQUAL(4870, r.bat_mv); TEST_ASSERT_EQUAL(-125, r.teplota_x10);
  TEST_ASSERT_EQUAL(3, r.n); TEST_ASSERT_EQUAL(8123456, r.raw[0]); TEST_ASSERT_EQUAL(-2000000, r.raw[1]);
  TEST_ASSERT_EQUAL(CHYBA, r.raw[2]);
  TEST_ASSERT_EQUAL(3600, r.stari_s);
}

// Zpráva verze 1 (firmware bez stáří): stejný HMAC, bez pole stáří. Přijme se se stářím 0.
void test_verze1_bez_stari() {
  uint8_t v1[HLAVICKA + 4 + MAC_LEN];
  v1[0] = 'V'; v1[1] = 'V'; v1[2] = VERZE_BEZ_STARI; v1[3] = 1;
  put32(v1 + 4, 77); put16(v1 + 8, 4800); put16(v1 + 10, (uint16_t)(int16_t)-50); v1[12] = 1;
  put32(v1 + HLAVICKA, 4242);
  uint8_t mac[32];
  hmac_sha256((const uint8_t*)KLIC, strlen(KLIC), v1, HLAVICKA + 4, mac);
  memcpy(v1 + HLAVICKA + 4, mac, MAC_LEN);
  Mereni r;
  TEST_ASSERT_TRUE(rozbal(v1, sizeof(v1), (const uint8_t*)KLIC, strlen(KLIC), r));
  TEST_ASSERT_EQUAL(77, r.seq); TEST_ASSERT_EQUAL(4242, r.raw[0]); TEST_ASSERT_EQUAL(-50, r.teplota_x10);
  TEST_ASSERT_EQUAL(0, r.stari_s);
  TEST_ASSERT_FALSE(rozbal(v1, sizeof(v1) - 1, (const uint8_t*)KLIC, strlen(KLIC), r));   // useknutá
}

// Fronta v RTC paměti: kruh 48, při plné frontě pryč nejstarší, potvrzené se mažou od nejstaršího.
void test_fronta() {
  Fronta f;
  f.vynuluj();
  Zaznam z;
  memset(&z, 0, sizeof(z));
  z.n = 1;
  for (uint32_t i = 0; i < 50; i++) { z.seq = i; z.cas_s = i * 1800; f.pridej(z); }
  TEST_ASSERT_EQUAL(FRONTA_MAX, f.n);
  TEST_ASSERT_EQUAL(2, f.nejstarsi().seq);                 // 0 a 1 zahozeny
  f.zahod_nejstarsi();
  TEST_ASSERT_EQUAL(3, f.nejstarsi().seq);
  TEST_ASSERT_EQUAL(FRONTA_MAX - 1, f.n);
  f.pridej(z);                                             // zase plná (48)
  TEST_ASSERT_EQUAL(FRONTA_MAX, f.n);
  TEST_ASSERT_EQUAL(3, f.nejstarsi().seq);
  f.pridej(z);                                             // další přeteče: pryč 3
  TEST_ASSERT_EQUAL(4, f.nejstarsi().seq);
}

// Okno pořadových čísel: duplicita a přehrání neprojdou, doplněná stará zpráva z fronty ano.
void test_okno_prijeti() {
  Okno o;
  TEST_ASSERT_TRUE(nova(o, 5));
  TEST_ASSERT_FALSE(nova(o, 5));                           // duplicita (ACK se ztratil)
  TEST_ASSERT_TRUE(nova(o, 4));                            // doplněná z fronty
  TEST_ASSERT_FALSE(nova(o, 4));
  TEST_ASSERT_TRUE(nova(o, 100));
  TEST_ASSERT_FALSE(nova(o, 30));                          // mimo okno (70 zpět)
  TEST_ASSERT_TRUE(nova(o, 40));                           // 60 zpět, ještě v okně
  TEST_ASSERT_FALSE(nova(o, 40));
  TEST_ASSERT_FALSE(nova(o, 100));
}

void test_podvrzena_zprava_neprojde() {
  Mereni m; m.n = 2; m.raw[0] = 100; m.raw[1] = 200; m.seq = 7;
  uint8_t buf[MAX_ZPRAVA];
  size_t len = zabal(m, (const uint8_t*)KLIC, strlen(KLIC), buf);
  Mereni r;
  TEST_ASSERT_FALSE(rozbal(buf, len, (const uint8_t*)"jiny-klic-utocnika", 18, r));   // cizí klíč
  buf[HLAVICKA] ^= 1;                                                                  // změněná hodnota
  TEST_ASSERT_FALSE(rozbal(buf, len, (const uint8_t*)KLIC, strlen(KLIC), r));
  buf[HLAVICKA] ^= 1;
  TEST_ASSERT_TRUE(rozbal(buf, len, (const uint8_t*)KLIC, strlen(KLIC), r));
  TEST_ASSERT_FALSE(rozbal(buf, len - 1, (const uint8_t*)KLIC, strlen(KLIC), r));     // useknutá
  buf[12] = 7;                                                                         // víc úlů než smí
  TEST_ASSERT_FALSE(rozbal(buf, len, (const uint8_t*)KLIC, strlen(KLIC), r));
  Mereni prazdne;
  TEST_ASSERT_EQUAL(0, zabal(prazdne, (const uint8_t*)KLIC, strlen(KLIC), buf));
}

void test_jmena() {
  char s[16];
  jmeno_cidla(1, 3, s, sizeof(s)); TEST_ASSERT_EQUAL_STRING("ul-3", s);
  jmeno_cidla(2, 1, s, sizeof(s)); TEST_ASSERT_EQUAL_STRING("ul2-1", s);
}

void test_odpoved() {
  Odpoved o; o.uzel = 2; o.seq = 98765; o.rssi_x10 = -1043; o.snr_x4 = -26;
  uint8_t buf[ODPOVED_LEN];
  TEST_ASSERT_EQUAL(ODPOVED_LEN, zabal_odpoved(o, (const uint8_t*)KLIC, strlen(KLIC), buf));
  Odpoved r;
  TEST_ASSERT_TRUE(rozbal_odpoved(buf, ODPOVED_LEN, (const uint8_t*)KLIC, strlen(KLIC), r));
  TEST_ASSERT_EQUAL(2, r.uzel); TEST_ASSERT_EQUAL(98765, r.seq);
  TEST_ASSERT_EQUAL(-1043, r.rssi_x10); TEST_ASSERT_EQUAL(-26, r.snr_x4);
  TEST_ASSERT_FALSE(rozbal_odpoved(buf, ODPOVED_LEN, (const uint8_t*)"jiny-klic-utocnika", 18, r));
  buf[8] ^= 1;
  TEST_ASSERT_FALSE(rozbal_odpoved(buf, ODPOVED_LEN, (const uint8_t*)KLIC, strlen(KLIC), r));
  buf[8] ^= 1;
  // odpověď nejde vydávat za měření a měření za odpověď
  Mereni m;
  TEST_ASSERT_FALSE(rozbal(buf, ODPOVED_LEN, (const uint8_t*)KLIC, strlen(KLIC), m));
  m.n = 1; m.raw[0] = CHYBA; m.seq = 1;
  uint8_t zp[MAX_ZPRAVA];
  size_t len = zabal(m, (const uint8_t*)KLIC, strlen(KLIC), zp);
  TEST_ASSERT_FALSE(rozbal_odpoved(zp, len, (const uint8_t*)KLIC, strlen(KLIC), r));
}

void test_ztraceno() {
  TEST_ASSERT_EQUAL(0, ztraceno(10, 0, true));
  TEST_ASSERT_EQUAL(0, ztraceno(11, 10, false));
  TEST_ASSERT_EQUAL(3, ztraceno(14, 10, false));
  TEST_ASSERT_EQUAL(0, ztraceno(10 + 64, 10, false));   // restart uzlu
  TEST_ASSERT_EQUAL(0, ztraceno(9, 10, false));
}

void test_lora_dbm() {
  char b[32];
  pole_lora_dbm(-97.4f, b, sizeof(b)); TEST_ASSERT_EQUAL_STRING("\"lora_dbm\":-97", b);
  pole_lora_dbm(-97.5f, b, sizeof(b)); TEST_ASSERT_EQUAL_STRING("\"lora_dbm\":-98", b);
  pole_lora_dbm(-110.0f, b, sizeof(b)); TEST_ASSERT_EQUAL_STRING("\"lora_dbm\":-110", b);
  TEST_ASSERT_EQUAL(0, pole_lora_dbm(0, b, sizeof(b))); TEST_ASSERT_EQUAL_STRING("", b);
  char m[8]; TEST_ASSERT_EQUAL(0, pole_lora_dbm(-97, m, sizeof(m)));   // krátký buffer: nic neusekne
}

void test_je_test_dosahu() {
  int32_t a[3] = {CHYBA, CHYBA, CHYBA}, b[3] = {CHYBA, 5, CHYBA};
  TEST_ASSERT_TRUE(je_test_dosahu(a, 3, CHYBA));
  TEST_ASSERT_FALSE(je_test_dosahu(b, 3, CHYBA));
  TEST_ASSERT_FALSE(je_test_dosahu(a, 0, CHYBA));
}

// Okno obnovené z NVS po restartu přijímače: nic do uloženého čísla neprojde (ochrana proti přehrání).
void test_okno_obnovene_po_restartu() {
  Okno o;
  o.nejvyssi = 100; o.videno = ~(uint64_t)0; o.prazdne = false;
  TEST_ASSERT_FALSE(nova(o, 100));
  TEST_ASSERT_FALSE(nova(o, 50));
  TEST_ASSERT_TRUE(nova(o, 101));
  TEST_ASSERT_FALSE(nova(o, 101));
}

int main() {
  UNITY_BEGIN();
  RUN_TEST(test_odpoved);
  RUN_TEST(test_ztraceno);
  RUN_TEST(test_sha256_prazdny_a_abc);
  RUN_TEST(test_hmac_rfc4231);
  RUN_TEST(test_zabal_rozbal);
  RUN_TEST(test_verze1_bez_stari);
  RUN_TEST(test_podvrzena_zprava_neprojde);
  RUN_TEST(test_okno_prijeti);
  RUN_TEST(test_okno_obnovene_po_restartu);
  RUN_TEST(test_fronta);
  RUN_TEST(test_jmena);
  RUN_TEST(test_lora_dbm);
  RUN_TEST(test_je_test_dosahu);
  return UNITY_END();
}
