// Přijímač doma: poslouchá LoRa, ověří podpis a pořadí zprávy, odpoví uzlu, jak silně ho slyšel,
// a každý úl pošle jako čidlo do Hlídače (HTTP JSON na http://<Hlídač>:8092/cidla).
// Na Heltecu ukazuje na displeji sílu signálu a ztracené zprávy (displej svítí 5 minut po poslední
// zprávě nebo po stisku PRG). Napájení z USB nabíječky.
#include <Arduino.h>
#include <HTTPClient.h>
#include <WiFi.h>
#include <esp_system.h>

#include "deska.h"
#include "displej.h"
#include "lora.h"
#include "portal.h"
#include "zprava.h"

using namespace vv;

static SX1262 radio = new Module(LORA_NSS, LORA_DIO1, LORA_RST, LORA_BUSY);
static Displej displej;
static volatile bool prislo = false;
static uint32_t posledni_seq[10] = {0};
static bool videno[10] = {false};
static uint32_t prijato[10] = {0}, ztrat[10] = {0};
static String klic, hlidac, token;
static uint32_t posledni_tep = 0;
static const uint32_t TEP_MS = 10UL * 60 * 1000;    // „přijímač žije“ každých 10 minut
static const uint32_t SVITI_MS = 5UL * 60 * 1000;   // displej po poslední zprávě / stisku PRG
static int lora_stav = 0;

// poslední přijatá zpráva (pro displej)
static bool mam_zpravu = false;
static uint8_t z_uzel = 0;
static uint32_t z_seq = 0, z_cas = 0, sviti_od = 0, posledni_kresba = 0;
static float z_rssi = 0, z_snr = 0;
static uint16_t z_bat = 0;

static const Pole POLE[] = {
    {"wifi_ssid", "Wi-Fi síť (jméno)", false, 1, ""},
    {"wifi_heslo", "Heslo Wi-Fi", true, 0, ""},
    {"hlidac", "Adresa Hlídače a port čidel, např. 192.168.1.50:8092", false, 7, ""},
    {"klic", "Klíč (stejný jako na uzlu, aspoň 16 znaků)", true, 16, ""},
};

static void IRAM_ATTR preruseni() { prislo = true; }

static String novy_token() {
  static const char* hex = "0123456789abcdef";
  String t;
  for (int i = 0; i < 32; i++) t += hex[esp_random() & 15];
  return t;
}

// Vrací HTTP kód (200 = uloženo, 429 = omezení, záporné = chyba spojení).
static int posli(const char* cidlo, const String& hodnoty, float baterie_v, float rssi) {
  if (WiFi.status() != WL_CONNECTED) return -1;
  String body = String("{\"sensor\":\"") + cidlo + "\",\"token\":\"" + token + "\",\"values\":{" + hodnoty + "}";
  if (baterie_v > 0) body += ",\"battery_v\":" + String(baterie_v, 2);
  if (rssi != 0) body += ",\"rssi\":" + String(rssi, 0);
  body += "}";
  HTTPClient http;
  http.setTimeout(4000);
  if (!http.begin("http://" + hlidac + "/cidla")) return -1;
  http.addHeader("Content-Type", "application/json");
  int kod = http.POST(body);
  String odpoved = http.getString();
  http.end();
  Serial.printf("%s -> %d %s\n", cidlo, kod, odpoved.c_str());   // token se do logu nepíše
  return kod;
}

static void odpovez(const Mereni& m, float rssi, float snr) {
  Odpoved o;
  o.uzel = m.uzel;
  o.seq = m.seq;
  o.rssi_x10 = (int16_t)(rssi * 10);
  float s4 = snr * 4;
  o.snr_x4 = (int8_t)(s4 > 127 ? 127 : (s4 < -128 ? -128 : s4));
  uint8_t buf[ODPOVED_LEN];
  zabal_odpoved(o, (const uint8_t*)klic.c_str(), klic.length(), buf);
  delay(20);                                      // uzel mezitím přepne na příjem
  radio.transmit(buf, ODPOVED_LEN);
}

static void do_hlidace(const Mereni& m, float rssi, float snr) {
  float bat = m.bat_mv / 1000.0f;
  for (uint8_t i = 0; i < m.n; i++) {
    if (m.raw[i] == CHYBA) continue;              // úl nezměřen (nebo test dosahu): nic neposílat
    char jmeno[16];
    jmeno_cidla(m.uzel, i + 1, jmeno, sizeof(jmeno));
    String h = "\"raw\":" + String(m.raw[i]) + ",\"temp_c\":" + String(m.teplota_x10 / 10.0f, 1) +
               ",\"snr\":" + String(snr, 1);
    if (posli(jmeno, h, bat, rssi) == 429) {      // Hlídač zrovna omezuje zápisy: jednou zkusit znovu
      delay(1500);
      posli(jmeno, h, bat, rssi);
    }
    delay(300);                                   // nezahltit příjem (6 úlů = necelé 2 s)
  }
}

static void kresli() {
  if (!displej.zapnuty()) return;
  String r[6];
  r[0] = String("PRIJIMAC  WiFi ") + (WiFi.status() == WL_CONNECTED ? "ok" : "--");
  if (lora_stav != RADIOLIB_ERR_NONE) {
    r[1] = "Chyba radia LoRa: " + String(lora_stav);
    displej.ukaz(r, 2);
    return;
  }
  if (!mam_zpravu) {
    r[1] = "Cekam na uzel...";
    r[2] = WiFi.status() == WL_CONNECTED ? WiFi.localIP().toString() : String("Wi-Fi se pripojuje");
    displej.ukaz(r, 3);
    return;
  }
  uint8_t u = z_uzel % 10;
  uint32_t pred = (millis() - z_cas) / 1000;
  r[1] = "Uzel " + String(z_uzel) + "  #" + String(z_seq) + "  pred " +
         (pred < 120 ? String(pred) + " s" : String(pred / 60) + " min");
  r[2] = "Signal " + String(z_rssi, 0) + " dBm";
  r[3] = "SNR " + String(z_snr, 1) + " dB";
  r[4] = "Ztraceno " + String(ztrat[u]) + " z " + String(prijato[u] + ztrat[u]);
  r[5] = "Baterie uzlu " + String(z_bat / 1000.0f, 2) + " V";
  displej.ukaz(r, 6);
}

static void rozsvit() {
  sviti_od = millis();
  displej.zap();
  kresli();
}

static void prijmi(const uint8_t* buf, size_t len, float rssi, float snr) {
  Mereni m;
  if (!rozbal(buf, len, (const uint8_t*)klic.c_str(), klic.length(), m)) {
    Serial.println("cizí nebo poškozená zpráva - zahozena");
    return;
  }
  uint8_t u = m.uzel % 10;
  if (!nova(m.seq, posledni_seq[u], !videno[u])) {
    Serial.printf("stará zpráva seq=%u (poslední %u) - zahozena\n", m.seq, posledni_seq[u]);
    return;
  }
  odpovez(m, rssi, snr);                          // hned, než se začne posílat do Hlídače
  ztrat[u] += ztraceno(m.seq, posledni_seq[u], !videno[u]);
  prijato[u]++;
  posledni_seq[u] = m.seq;
  videno[u] = true;
  mam_zpravu = true;
  z_uzel = m.uzel; z_seq = m.seq; z_cas = millis(); z_rssi = rssi; z_snr = snr; z_bat = m.bat_mv;
  Serial.printf("uzel %u seq=%u rssi=%.0f snr=%.1f ztraceno=%u\n", m.uzel, m.seq, rssi, snr, ztrat[u]);
  rozsvit();
  do_hlidace(m, rssi, snr);
}

void setup() {
  Serial.begin(115200);
  delay(500);
  if (drzi_boot() || nacti("wifi_ssid").isEmpty() || nacti("klic").length() < 16 || nacti("hlidac").length() < 7)
    portal("VceliVaha-prijimac", "Včelí váha – přijímač", POLE, sizeof(POLE) / sizeof(POLE[0]));
  klic = nacti("klic");
  hlidac = nacti("hlidac");
  token = nacti("token");
  if (token.length() < 32) { token = novy_token(); uloz("token", token); }   // jen v zařízení, nikde jinde

  WiFi.mode(WIFI_STA);
  WiFi.setAutoReconnect(true);
  WiFi.begin(nacti("wifi_ssid").c_str(), nacti("wifi_heslo").c_str());

  lora_stav = lora_start(radio);
  Serial.printf("LoRa (%s): %d\n", DESKA, lora_stav);
  radio.setPacketReceivedAction(preruseni);
  radio.startReceive();
  pinMode(PIN_TLACITKO, INPUT_PULLUP);
  rozsvit();
}

void loop() {
  if (prislo) {
    prislo = false;
    uint8_t buf[MAX_ZPRAVA + 8];
    size_t len = radio.getPacketLength();
    int st = (len > 0 && len <= sizeof(buf)) ? radio.readData(buf, len) : RADIOLIB_ERR_PACKET_TOO_LONG;
    float rssi = radio.getRSSI(), snr = radio.getSNR();
    if (st == RADIOLIB_ERR_NONE) prijmi(buf, len, rssi, snr);
    prislo = false;                               // vlastní odeslaná odpověď přerušení nespouští zprávu
    radio.startReceive();
  }
  if (millis() - posledni_tep > TEP_MS || posledni_tep == 0) {
    if (WiFi.status() == WL_CONNECTED) {
      posledni_tep = millis();
      posli("vaha-prijimac", "\"uptime_h\":" + String(millis() / 3600000.0f, 1) + ",\"wifi_dbm\":" + String(WiFi.RSSI()), 0, 0);
    }
  }
  if (MA_DISPLEJ) {
    if (digitalRead(PIN_TLACITKO) == LOW) rozsvit();
    if (displej.zapnuty() && millis() - sviti_od > SVITI_MS) displej.vyp();
    if (displej.zapnuty() && millis() - posledni_kresba > 1000) { posledni_kresba = millis(); kresli(); }
  }
  delay(5);
}
