// Uzel u úlů: probudí se, zváží úly (HX711), změří baterii a teplotu, pošle podepsanou zprávu LoRa
// a čeká chvíli na potvrzení (ACK) od přijímače. Bez potvrzení uloží měření do fronty v RTC paměti
// a při dalším probuzení ho pošle znovu (nejvýš FRONTA_NA_PROBUZENI starých na jedno probuzení).
// Fronta přežije hluboký spánek, ne odpojení baterie (po výpadku napájení uzlu se neodeslaná
// měření ztratí; přijímač ani Hlídač tomu nepřekáží). Wi-Fi jen při nastavení (tlačítko BOOT/PRG při zapnutí).
// Test dosahu (nastavení „Test dosahu = 1“): neváží, nespí, každých 10 s pošle zprávu a ukáže,
// jak silně ho slyší přijímač doma (Heltec na displeji, XIAO na sériové lince).
#include <Arduino.h>
#include <Preferences.h>
#include <driver/gpio.h>
#include <esp_sleep.h>
#include <esp_system.h>

#include "deska.h"
#include "displej.h"
#include "lora.h"
#include "portal.h"
#include "zprava.h"

using namespace vv;

static const uint32_t SEQ_SKOK = 64;        // po výpadku napájení pokračovat o tolik výš (ochrana proti přehrání)
static const int INSTALACE_ZPRAV = 20;      // po zapnutí 20 zpráv po 30 s = 10 minut na kalibraci a kontrolu
static const int VZORKU = 8;
static const uint32_t TEST_INTERVAL_MS = 10000;   // 10 s: ~0,5 % vysílací doby, hluboko pod 10 %
static const uint32_t ODPOVED_MS = 1500;          // jak dlouho po odeslání čekat na potvrzení přijímače
static const uint8_t FRONTA_NA_PROBUZENI = 6;     // kolik starých měření poslat při jednom probuzení

RTC_DATA_ATTR static uint32_t rtc_seq = 0;
RTC_DATA_ATTR static bool rtc_seq_ok = false;
RTC_DATA_ATTR static int rtc_instalace = 0;
RTC_DATA_ATTR static uint32_t rtc_cas_s = 0;      // čas uzlu v sekundách (přičítá se o délku spánku)
RTC_DATA_ATTR static Fronta fronta;               // nepotvrzená měření; bez výchozích hodnot (viz zprava.h)

static SX1262 radio = new Module(LORA_NSS, LORA_DIO1, LORA_RST, LORA_BUSY);
static Displej displej;
static bool test_rezim = false;
static String klic;                               // klíč ze nastavení (vysli, ceka_na_potvrzeni)

static const Pole POLE[] = {
    {"klic", "Klíč (stejný na uzlu i přijímači, aspoň 16 znaků)", true, 16, ""},
    {"uzel", "Číslo uzlu (1–9, při jednom uzlu nech 1)", false, 1, "1"},
    {"ulu", "Počet úlů (1–6)", false, 1, "2"},
    {"interval", "Měřit každých N minut (5–120)", false, 1, "30"},
    {"test", "Test dosahu: 1 = zapnout (každých 10 s, neváží, nespí), 0 = běžný provoz", false, 1, "0"},
};

static int cislo(const char* klic, int vychozi, int lo, int hi) {
  int v = nacti(klic, "").toInt();
  if (v == 0) v = vychozi;
  return v < lo ? lo : (v > hi ? hi : v);
}

// Pole „test“ může být 0, proto ne přes cislo() (tam 0 = výchozí).
static bool test_zapnut() { return nacti("test", "0").toInt() == 1; }

// Piny, které se drží přes hluboký spánek (po probuzení je nutné je uvolnit).
static const int DRZENE[] = {LORA_NSS, PIN_HX_SCK, FEM_NAPAJENI, FEM_CSD, LORA_TXEN, VEXT, PIN_BATERIE_ZAP};

static void drz(int pin) { if (pin >= 0) gpio_hold_en((gpio_num_t)pin); }

// ------------------------------------------------------------------ baterie
static uint16_t baterie_mv() {
  if (PIN_BATERIE_ZAP >= 0) { pinMode(PIN_BATERIE_ZAP, OUTPUT); digitalWrite(PIN_BATERIE_ZAP, HIGH); delay(5); }
  uint32_t mv = (uint32_t)(analogReadMilliVolts(PIN_BATERIE) * BATERIE_DELIC);
  if (PIN_BATERIE_ZAP >= 0) digitalWrite(PIN_BATERIE_ZAP, LOW);
  return (uint16_t)(mv > 65535 ? 65535 : mv);
}

// ------------------------------------------------------------------ HX711 (všechny naráz, společné SCK)
static bool hx_cekej(int n, bool* ok, uint32_t timeout_ms) {
  uint32_t start = millis();
  while (millis() - start < timeout_ms) {
    bool vse = true;
    for (int i = 0; i < n; i++) if (ok[i] && digitalRead(PIN_HX_DOUT[i]) == HIGH) vse = false;
    if (vse) return true;
    delay(2);
  }
  for (int i = 0; i < n; i++) if (digitalRead(PIN_HX_DOUT[i]) == HIGH) ok[i] = false;   // nehotový = vadný
  return false;
}

static void hx_cti(int n, int32_t* out) {
  uint32_t v[MAX_ULU] = {0};
  portMUX_TYPE mux = portMUX_INITIALIZER_UNLOCKED;
  portENTER_CRITICAL(&mux);                       // SCK v 1 déle než 60 µs = HX711 se vypne
  for (int b = 0; b < 24; b++) {
    digitalWrite(PIN_HX_SCK, HIGH);
    delayMicroseconds(1);
    digitalWrite(PIN_HX_SCK, LOW);
    delayMicroseconds(1);
    for (int i = 0; i < n; i++) v[i] = (v[i] << 1) | (uint32_t)digitalRead(PIN_HX_DOUT[i]);
  }
  digitalWrite(PIN_HX_SCK, HIGH);                 // 25. pulz: příště kanál A, zesílení 128
  delayMicroseconds(1);
  digitalWrite(PIN_HX_SCK, LOW);
  portEXIT_CRITICAL(&mux);
  for (int i = 0; i < n; i++) out[i] = (int32_t)(v[i] << 8) >> 8;    // znaménko z 24 bitů
}

static int32_t median(int32_t* a, int n) {
  for (int i = 1; i < n; i++) for (int j = i; j > 0 && a[j] < a[j - 1]; j--) { int32_t t = a[j]; a[j] = a[j - 1]; a[j - 1] = t; }
  return n % 2 ? a[n / 2] : (int32_t)(((int64_t)a[n / 2 - 1] + a[n / 2]) / 2);
}

static void zvaz(int n, int32_t* raw) {
  bool ok[MAX_ULU];
  for (int i = 0; i < n; i++) { pinMode(PIN_HX_DOUT[i], INPUT_PULLUP); ok[i] = true; }
  pinMode(PIN_HX_SCK, OUTPUT);
  digitalWrite(PIN_HX_SCK, LOW);                  // zapnout HX711
  int32_t vzorky[MAX_ULU][VZORKU];
  uint32_t start = millis();
  int k = 0;
  while (k < VZORKU) {
    hx_cekej(n, ok, 300);
    int32_t r[MAX_ULU];
    hx_cti(n, r);
    if (millis() - start < 450) continue;         // po zapnutí se výstup ustaluje ~400 ms (10 SPS)
    for (int i = 0; i < n; i++) vzorky[i][k] = r[i];
    k++;
    if (millis() - start > 4000) break;           // pojistka, ať uzel nevybije baterii
  }
  digitalWrite(PIN_HX_SCK, HIGH);                 // vypnout HX711 (< 1 µA)
  for (int i = 0; i < n; i++) raw[i] = (ok[i] && k == VZORKU) ? median(vzorky[i], VZORKU) : CHYBA;
}

// ------------------------------------------------------------------ pořadové číslo zprávy
static uint32_t dalsi_seq() {
  Preferences p;
  if (!rtc_seq_ok) {                              // studený start: pokračovat nad posledním uloženým
    p.begin("vv", false);
    rtc_seq = p.getUInt("seq", 0) + SEQ_SKOK;
    p.putUInt("seq", rtc_seq);
    p.end();
    rtc_seq_ok = true;
  }
  rtc_seq++;
  if (rtc_seq % SEQ_SKOK == 0) { p.begin("vv", false); p.putUInt("seq", rtc_seq); p.end(); }
  return rtc_seq;
}

static void spat(uint32_t sekund) {
  radio.sleep();
  SPI.end();
  pinMode(LORA_NSS, OUTPUT);                      // bez tohohle bere LoRa modul ve spánku ~2 mA místo µA
  digitalWrite(LORA_NSS, HIGH);
  fem_vyp();                                      // zesilovač (Heltec) vypnout
  displej.odpojit();                              // napájení displeje (Heltec Vext) vypnout
  if (PIN_BATERIE_ZAP >= 0) { pinMode(PIN_BATERIE_ZAP, OUTPUT); digitalWrite(PIN_BATERIE_ZAP, LOW); }
  pinMode(PIN_HX_SCK, OUTPUT);
  digitalWrite(PIN_HX_SCK, HIGH);                 // HX711 zůstanou vypnuté
  rtc_cas_s += sekund;                            // čas uzlu jde dál o délku spánku
  for (int pin : DRZENE) drz(pin);
  gpio_deep_sleep_hold_en();
  esp_sleep_enable_timer_wakeup((uint64_t)sekund * 1000000ULL);
  esp_deep_sleep_start();
}

// ------------------------------------------------------------------ odeslání a potvrzení
static int vysli(const Mereni& m) {
  uint8_t buf[MAX_ZPRAVA];
  size_t len = zabal(m, (const uint8_t*)klic.c_str(), klic.length(), buf);
  if (!len) return RADIOLIB_ERR_UNKNOWN;
  if (PIN_LED >= 0) digitalWrite(PIN_LED, HIGH);
  int st = radio.transmit(buf, len);
  if (PIN_LED >= 0) digitalWrite(PIN_LED, LOW);
  return st;
}

// Po odvysílání poslouchá ODPOVED_MS na potvrzení (ACK) se stejným uzlem a pořadovým číslem.
// Vrací true = přijímač zprávu přijal. Síla signálu se vrátí jen tomu, kdo ji chce (test dosahu).
static bool ceka_na_potvrzeni(const Mereni& m, Odpoved* o = nullptr, float* rssi = nullptr, float* snr = nullptr) {
  if (radio.startReceive() != RADIOLIB_ERR_NONE) return false;
  uint32_t start = millis();
  while (millis() - start < ODPOVED_MS) {
    if (digitalRead(LORA_DIO1) == HIGH) {
      uint8_t ob[MAX_ZPRAVA];
      size_t ol = radio.getPacketLength();
      int rs = (ol > 0 && ol <= sizeof(ob)) ? radio.readData(ob, ol) : RADIOLIB_ERR_PACKET_TOO_LONG;
      Odpoved r;
      if (rs == RADIOLIB_ERR_NONE && rozbal_odpoved(ob, ol, (const uint8_t*)klic.c_str(), klic.length(), r) &&
          r.uzel == m.uzel && r.seq == m.seq) {
        if (o) *o = r;
        if (rssi) *rssi = radio.getRSSI();
        if (snr) *snr = radio.getSNR();
        radio.standby();
        return true;
      }
      radio.startReceive();                         // cizí nebo poškozená zpráva: poslouchat dál
    }
    delay(2);
  }
  radio.standby();
  return false;
}

static Mereni na_mereni(const Zaznam& z, uint32_t ted_s) {
  Mereni m;
  m.uzel = z.uzel;
  m.seq = z.seq;
  m.bat_mv = z.bat_mv;
  m.teplota_x10 = z.teplota_x10;
  m.n = z.n;
  for (uint8_t i = 0; i < MAX_ULU; i++) m.raw[i] = z.raw[i];
  m.stari_s = ted_s - z.cas_s;
  return m;
}

static void zaznamenej(const Mereni& m, uint32_t ted_s) {
  Zaznam z;
  z.seq = m.seq;
  z.cas_s = ted_s;
  z.bat_mv = m.bat_mv;
  z.teplota_x10 = m.teplota_x10;
  z.uzel = m.uzel;
  z.n = m.n;
  for (uint8_t i = 0; i < MAX_ULU; i++) z.raw[i] = m.raw[i];
  fronta.pridej(z);
}

// Po potvrzeném novém měření pošle nejvýš FRONTA_NA_PROBUZENI nejstarších čekajících. Při prvním
// chybějícím potvrzení přestane: přijímač asi neběží a čekání na každé dalsí by jen vybíjelo baterii.
static void posli_frontu(uint32_t ted_s) {
  for (uint8_t k = 0; k < FRONTA_NA_PROBUZENI && fronta.n > 0; k++) {
    Mereni m = na_mereni(fronta.nejstarsi(), ted_s);
    if (m.stari_s > MAX_STARI_S) { fronta.zahod_nejstarsi(); continue; }
    if (vysli(m) != RADIOLIB_ERR_NONE || !ceka_na_potvrzeni(m)) return;
    fronta.zahod_nejstarsi();
  }
}

// ------------------------------------------------------------------ test dosahu
static int ulu = 2;
static uint8_t cislo_uzlu = 1;
static uint32_t odeslano = 0, potvrzeno = 0, posledni_test = 0;
static bool radio_ok = false;

static void test_krok() {
  Mereni m;
  m.uzel = cislo_uzlu;
  m.n = (uint8_t)ulu;
  for (int i = 0; i < ulu; i++) m.raw[i] = CHYBA;   // neváží: přijímač nic nepošle do Hlídače
  m.bat_mv = baterie_mv();
  m.teplota_x10 = (int16_t)(temperatureRead() * 10);
  m.seq = dalsi_seq();

  String r[6];
  r[0] = "TEST DOSAHU  uzel " + String(cislo_uzlu);
  if (!radio_ok) {
    r[1] = "Chyba radia LoRa!";
    r[2] = "Je nasazena antena?";
    r[3] = "Zkus vypnout a zapnout.";
    displej.ukaz(r, 4);
    return;
  }

  int st = vysli(m);
  odeslano++;

  // čekat na odpověď přijímače
  Odpoved o;
  float rssi_zde = 0, snr_zde = 0;
  bool mam = st == RADIOLIB_ERR_NONE && ceka_na_potvrzeni(m, &o, &rssi_zde, &snr_zde);
  if (mam) potvrzeno++;

  r[1] = "Odeslano #" + String(m.seq) + (st == RADIOLIB_ERR_NONE ? "" : " CHYBA " + String(st));
  if (mam) {
    r[2] = "Dum: " + String(o.rssi_x10 / 10.0f, 0) + " dBm SNR " + String(o.snr_x4 / 4.0f, 1);
    r[3] = "Uzel: " + String(rssi_zde, 0) + " dBm SNR " + String(snr_zde, 1);
  } else {
    r[2] = "Dum: bez odpovedi";
    r[3] = "(klic? prijimac?)";
  }
  r[4] = "Uspesnost " + String(potvrzeno) + "/" + String(odeslano) + " " +
         String(odeslano ? (100 * potvrzeno + odeslano / 2) / odeslano : 0) + " %";
  r[5] = "Baterie " + String(m.bat_mv / 1000.0f, 2) + " V";
  displej.ukaz(r, 6);
}

static void ukaz_heslo(const char* sit, const char* heslo) {
  displej.zap();
  String r[4] = {"NASTAVENI", String("Wi-Fi: ") + sit, String("Heslo: ") + heslo, "http://192.168.4.1"};
  displej.ukaz(r, 4);
}

void setup() {
  for (int pin : DRZENE) if (pin >= 0) gpio_hold_dis((gpio_num_t)pin);
  if (esp_reset_reason() == ESP_RST_POWERON) { fronta.vynuluj(); rtc_cas_s = 0; }   // paměť po zapnutí není jistá
  bool studeny = esp_sleep_get_wakeup_cause() == ESP_SLEEP_WAKEUP_UNDEFINED;
  if (studeny) {
    Serial.begin(115200);
    if (drzi_boot() || nacti("klic").length() < 16)
      portal("VceliVaha-uzel", "Včelí váha – uzel u úlů", POLE, sizeof(POLE) / sizeof(POLE[0]), ukaz_heslo);
    rtc_instalace = INSTALACE_ZPRAV;
  }
  klic = nacti("klic");
  ulu = cislo("ulu", 2, 1, MAX_ULU);
  cislo_uzlu = (uint8_t)cislo("uzel", 1, 1, 9);
  int interval_min = cislo("interval", 30, 5, 120);

  if (studeny && test_zapnut()) {                 // test dosahu: běží v loop(), nespí
    test_rezim = true;
    if (PIN_LED >= 0) { pinMode(PIN_LED, OUTPUT); digitalWrite(PIN_LED, LOW); }
    displej.zap();
    String r[4] = {"TEST DOSAHU", String("Deska ") + DESKA, "Spoustim radio...", ""};
    displej.ukaz(r, 3);
    int st = lora_start(radio);
    radio_ok = st == RADIOLIB_ERR_NONE;
    Serial.printf("test dosahu, LoRa: %d\n", st);
    return;
  }

  Mereni m;
  m.uzel = cislo_uzlu;
  m.n = (uint8_t)ulu;
  zvaz(ulu, m.raw);
  m.bat_mv = baterie_mv();
  m.teplota_x10 = (int16_t)(temperatureRead() * 10);
  m.seq = dalsi_seq();

  // nejdřív nové měření; když se nepotvrdí, jde do fronty a pošle se při dalším probuzení
  const uint32_t ted = rtc_cas_s;
  bool dosla = false;
  if (lora_start(radio) == RADIOLIB_ERR_NONE) {
    int st = vysli(m);
    dosla = st == RADIOLIB_ERR_NONE && ceka_na_potvrzeni(m);
    if (studeny) Serial.printf("odesláno seq=%u úlů=%d stav=%d potvrzeno=%d bat=%u mV\n", m.seq, ulu, st, dosla, m.bat_mv);
  }
  if (dosla) posli_frontu(ted);
  else zaznamenej(m, ted);
  uint32_t pauza = (uint32_t)interval_min * 60;
  if (rtc_instalace > 0) { rtc_instalace--; pauza = 30; }
  spat(pauza);
}

void loop() {
  if (!test_rezim) return;
  if (posledni_test == 0 || millis() - posledni_test >= TEST_INTERVAL_MS) {
    posledni_test = millis();
    test_krok();
  }
  delay(20);
}
