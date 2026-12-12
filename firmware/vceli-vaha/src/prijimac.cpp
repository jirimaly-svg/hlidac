// Přijímač doma: poslouchá LoRa, ověří podpis a pořadí zprávy a každý úl pošle jako čidlo
// do Hlídače (HTTP JSON na http://<Hlídač>:8092/cidla). Deska Heltec WiFi LoRa 32 V4.3,
// napájení z USB nabíječky.
#include <Arduino.h>
#include <HTTPClient.h>
#include <WiFi.h>
#include <esp_system.h>

#include "lora.h"
#include "portal.h"
#include "zprava.h"

using namespace vv;

static SX1262 radio = new Module(LORA_NSS, LORA_DIO1, LORA_RST, LORA_BUSY);
static volatile bool prislo = false;
static uint32_t posledni_seq[10] = {0};
static bool videno[10] = {false};
static String klic, hlidac, token;
static uint32_t posledni_tep = 0;
static const uint32_t TEP_MS = 10UL * 60 * 1000;   // „přijímač žije“ každých 10 minut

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

static void zpracuj(const uint8_t* buf, size_t len, float rssi, float snr) {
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
  posledni_seq[u] = m.seq;
  videno[u] = true;
  float bat = m.bat_mv / 1000.0f;
  for (uint8_t i = 0; i < m.n; i++) {
    if (m.raw[i] == CHYBA) continue;              // úl nezměřen: Hlídač pak ohlásí „čidlo nehlásí“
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

  int st = lora_start(radio);
  Serial.printf("LoRa: %d\n", st);
  radio.setPacketReceivedAction(preruseni);
  radio.startReceive();
}

void loop() {
  if (prislo) {
    prislo = false;
    uint8_t buf[MAX_ZPRAVA + 8];
    size_t len = radio.getPacketLength();
    int st = (len > 0 && len <= sizeof(buf)) ? radio.readData(buf, len) : RADIOLIB_ERR_PACKET_TOO_LONG;
    float rssi = radio.getRSSI(), snr = radio.getSNR();
    radio.startReceive();
    if (st == RADIOLIB_ERR_NONE) zpracuj(buf, len, rssi, snr);
  }
  if (millis() - posledni_tep > TEP_MS || posledni_tep == 0) {
    if (WiFi.status() == WL_CONNECTED) {
      posledni_tep = millis();
      posli("vaha-prijimac", "\"uptime_h\":" + String(millis() / 3600000.0f, 1) + ",\"wifi_dbm\":" + String(WiFi.RSSI()), 0, 0);
    }
  }
  delay(5);
}
