// Uzel u úlů: probudí se, zváží úly (HX711), změří baterii a teplotu, pošle jednu podepsanou
// zprávu LoRa a usne. Deska Heltec WiFi LoRa 32 V4.3, napájení jeden článek Li-ion 18650 do konektoru
// baterie na desce. Wi-Fi jen při nastavení (tlačítko PRG při zapnutí).
#include <Arduino.h>
#include <Preferences.h>
#include <driver/gpio.h>
#include <esp_sleep.h>

#include "lora.h"
#include "portal.h"
#include "zprava.h"

using namespace vv;

// Zapojení na Heltec V4.3 (piny, které deska nepoužívá pro LoRa, zesilovač, displej, USB a GNSS):
static const int PIN_BATERIE = 1;                         // dělič 100k/390k na desce (VBAT_Read)
static const int PIN_BATERIE_ZAP = 37;                    // ADC_Ctrl: log. 1 = dělič připojen
static const float BATERIE_DELIC = 4.9f;                  // (100 + 390) / 100
static const int PIN_HX_SCK = 48;                         // hodiny všech HX711 (společné)
static const int PIN_HX_DOUT[MAX_ULU] = {4, 6, 47, 3, 39, 40};   // data úlů 1–6

static const uint32_t SEQ_SKOK = 64;        // po výpadku napájení pokračovat o tolik výš (ochrana proti přehrání)
static const int INSTALACE_ZPRAV = 20;      // po zapnutí 20 zpráv po 30 s = 10 minut na kalibraci a kontrolu
static const int VZORKU = 8;

RTC_DATA_ATTR static uint32_t rtc_seq = 0;
RTC_DATA_ATTR static bool rtc_seq_ok = false;
RTC_DATA_ATTR static int rtc_instalace = 0;

static SX1262 radio = new Module(LORA_NSS, LORA_DIO1, LORA_RST, LORA_BUSY);

static const Pole POLE[] = {
    {"klic", "Klíč (stejný na uzlu i přijímači, aspoň 16 znaků)", true, 16, ""},
    {"uzel", "Číslo uzlu (1–9, při jednom uzlu nech 1)", false, 1, "1"},
    {"ulu", "Počet úlů (1–6)", false, 1, "2"},
    {"interval", "Měřit každých N minut (5–120)", false, 1, "30"},
};

static int cislo(const char* klic, int vychozi, int lo, int hi) {
  int v = nacti(klic, "").toInt();
  if (v == 0) v = vychozi;
  return v < lo ? lo : (v > hi ? hi : v);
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

static uint16_t baterie_mv() {
  pinMode(PIN_BATERIE_ZAP, OUTPUT);
  digitalWrite(PIN_BATERIE_ZAP, HIGH);
  delay(5);
  uint32_t mv = 0;
  for (int i = 0; i < 8; i++) mv += analogReadMilliVolts(PIN_BATERIE);
  digitalWrite(PIN_BATERIE_ZAP, LOW);             // dělič odpojit, ať nevybíjí baterii
  return (uint16_t)(mv / 8.0f * BATERIE_DELIC);
}

static void spat(uint32_t sekund) {
  radio.sleep();
  SPI.end();
  pin_drz(LORA_NSS, HIGH);                        // bez tohohle bere LoRa čip ve spánku mA místo µA
  pin_drz(PIN_HX_SCK, HIGH);                      // HX711 zůstanou vypnuté
  pin_drz(PIN_BATERIE_ZAP, LOW);
  deska_vypni();                                  // zesilovač a Vext (displej) vypnout
  gpio_deep_sleep_hold_en();
  esp_sleep_enable_timer_wakeup((uint64_t)sekund * 1000000ULL);
  esp_deep_sleep_start();
}

void setup() {
  pin_uvolni(LORA_NSS);
  pin_uvolni(PIN_HX_SCK);
  pin_uvolni(PIN_BATERIE_ZAP);
  bool studeny = esp_sleep_get_wakeup_cause() == ESP_SLEEP_WAKEUP_UNDEFINED;
  if (studeny) {
    Serial.begin(115200);
    if (drzi_boot() || nacti("klic").length() < 16)
      portal("VceliVaha-uzel", "Včelí váha – uzel u úlů", POLE, sizeof(POLE) / sizeof(POLE[0]));
    rtc_instalace = INSTALACE_ZPRAV;
  }
  String klic = nacti("klic");
  int ulu = cislo("ulu", 2, 1, MAX_ULU);
  int interval_min = cislo("interval", 30, 5, 120);

  Mereni m;
  m.uzel = (uint8_t)cislo("uzel", 1, 1, 9);
  m.n = (uint8_t)ulu;
  zvaz(ulu, m.raw);
  m.bat_mv = baterie_mv();
  m.teplota_x10 = (int16_t)(temperatureRead() * 10);
  m.seq = dalsi_seq();

  uint8_t buf[MAX_ZPRAVA];
  size_t len = zabal(m, (const uint8_t*)klic.c_str(), klic.length(), buf);
  if (len && lora_start(radio) == RADIOLIB_ERR_NONE) {
    int st = radio.transmit(buf, len);
    if (studeny) Serial.printf("odesláno seq=%u úlů=%d stav=%d bat=%u mV\n", m.seq, ulu, st, m.bat_mv);
  }
  uint32_t pauza = (uint32_t)interval_min * 60;
  if (rtc_instalace > 0) { rtc_instalace--; pauza = 30; }
  spat(pauza);
}

void loop() {}
