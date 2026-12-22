// Přijímač doma: poslouchá LoRa, ověří podpis, hned potvrdí zprávu uzlu (ACK s jejím číslem a silou
// signálu) a každý úl pošle jako čidlo do Hlídače (HTTP JSON na http://<Hlídač>:8092/cidla).
// HTTP jde po jednom úlu mezi příjmy, aby dlouhý dotaz nezablokoval příjem a ACK. Zpráva z fronty
// uzlu (stará měření, která přišla později) se doplní a u čidla se uloží čas měření (age_s).
// Potvrzená zpráva, kterou uzel znovu pošle (ACK se ztratil), se jen potvrdí, do Hlídače se nepošle znovu.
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
#include "telo.h"
#include "zprava.h"

using namespace vv;

static SX1262 radio = new Module(LORA_NSS, LORA_DIO1, LORA_RST, LORA_BUSY);
static Displej displej;
static volatile bool prislo = false;
static Okno okno[10];
static uint32_t posledni_ack[10];
static const uint32_t ACK_OPAKOVANA_MS = 2000;

// Nejvyšší přijaté číslo zprávy každého uzlu se drží i po restartu (NVS). Uzel čísla nikdy nevrací
// (pokračuje nad uloženým), takže zpráva s číslem pod uloženým je stará nebo přehraná.
static void uloz_okno(uint8_t u) {
  Preferences p; p.begin("vvokno", false);
  p.putUInt((String("o") + u).c_str(), okno[u].nejvyssi);
  p.end();
}

static void nacti_okna() {
  Preferences p; p.begin("vvokno", false);
  if (nacti("okno_reset") == "1") { p.clear(); uloz("okno_reset", ""); }
  for (uint8_t u = 0; u < 10; u++) {
    String k = String("o") + u;
    if (!p.isKey(k.c_str())) continue;
    okno[u].nejvyssi = p.getUInt(k.c_str(), 0);
    okno[u].videno = ~(uint64_t)0;        // vše do uloženého čísla bereme jako přijaté
    okno[u].prazdne = false;
  }
  p.end();
}
static uint32_t prijato[10] = {0}, ztrat[10] = {0};

// Přijaté zprávy čekají na odeslání do Hlídače (po jednom úlu v hlavní smyčce, mezi příjmy).
struct Cekajici {
  Mereni m;
  float rssi, snr;
};
static const uint8_t CEKAJICI_MAX = 16;
static Cekajici cekajici[CEKAJICI_MAX];
static uint8_t cekajici_n = 0, cekajici_ul = 0;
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
  // lora_dbm = totéž co rssi, ale jako metrika čidla (mapa dosahu LoRa v Hlídači); celkem max. 6 metrik z 16.
  char lora[32];
  pole_lora_dbm(rssi, lora, sizeof(lora));
  String hv = hodnoty;
  if (lora[0]) hv += (hv.length() ? "," : "") + String(lora);
  String body = String("{\"sensor\":\"") + cidlo + "\",\"token\":\"" + token + "\",\"values\":{" + hv + "}";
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

// Pošle jeden úl přijaté zprávy jako čidlo. age_s = před kolika sekundami se měřilo (0 = právě teď).
static void posli_ul(const Cekajici& c, uint8_t i) {
  const Mereni& m = c.m;
  char jmeno[16];
  jmeno_cidla(m.uzel, i + 1, jmeno, sizeof(jmeno));
  String h = "\"raw\":" + String(m.raw[i]) + ",\"temp_c\":" + String(m.teplota_x10 / 10.0f, 1) +
             ",\"snr\":" + String(c.snr, 1) + ",\"age_s\":" + String(m.stari_s);
  float bat = m.bat_mv / 1000.0f;
  if (posli(jmeno, h, bat, c.rssi) == 429) {      // Hlídač zrovna omezuje zápisy: jednou zkusit znovu
    delay(1500);
    posli(jmeno, h, bat, c.rssi);
  }
}

// Test dosahu: uzel neváží, takže čidlo ul-N nevznikne. Pošle se čidlo „lora-test“ (snr, temp_c – teplota
// čipu uzlu, RSSI jako lora_dbm), aby šlo mapovat dosah. Bez opakování: Hlídač bere čidlo nejvýš jednou za 20 s, zbytek zahodí.
static void posli_test(const Cekajici& c) {
  posli("lora-test", "\"snr\":" + String(c.snr, 1) + ",\"temp_c\":" + String(c.m.teplota_x10 / 10.0f, 1),
        c.m.bat_mv / 1000.0f, c.rssi);
}

// Jeden krok odesílání do Hlídače: jeden úl nejstarší čekající zprávy (nezměřené úly se přeskočí).
// Hotovou zprávu zahodí z fronty. Voláno z loop() jen když nepřišlo nic nového, takže příjem jde první.
static void preposli_krok() {
  if (!cekajici_n) return;
  const Cekajici& c = cekajici[0];
  if (cekajici_ul == 0 && je_test_dosahu(c.m.raw, c.m.n, CHYBA)) {
    posli_test(c);
    delay(300);
    for (uint8_t i = 1; i < cekajici_n; i++) cekajici[i - 1] = cekajici[i];
    cekajici_n--;
    return;
  }
  while (cekajici_ul < c.m.n && c.m.raw[cekajici_ul] == CHYBA) cekajici_ul++;   // úl nezměřen
  if (cekajici_ul < c.m.n) {
    posli_ul(c, cekajici_ul++);
    delay(300);                                   // nezahltit Hlídač (6 úlů = necelé 2 s)
  }
  if (cekajici_ul >= c.m.n) {
    for (uint8_t i = 1; i < cekajici_n; i++) cekajici[i - 1] = cekajici[i];
    cekajici_n--;
    cekajici_ul = 0;
  }
}

// Zařadí přijatou zprávu k odeslání. Plná fronta (Hlídač dlouho nejde) zahodí nejstarší.
static void zarad(const Mereni& m, float rssi, float snr) {
  if (cekajici_n == CEKAJICI_MAX) {
    for (uint8_t i = 1; i < cekajici_n; i++) cekajici[i - 1] = cekajici[i];
    cekajici_n--;
    cekajici_ul = 0;
  }
  cekajici[cekajici_n++] = Cekajici{m, rssi, snr};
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
  const uint32_t predtim = okno[u].nejvyssi;
  const bool prazdne = okno[u].prazdne;
  const bool nova_zprava = nova(okno[u], m.seq);
  // ACK vždy na novou zprávu; na opakovanou nejvýš jednou za ACK_OPAKOVANA_MS (opakovaný paket
  // z rušičky by jinak nutil přijímač vysílat bez přestávky a překročit střídu)
  if (nova_zprava || millis() - posledni_ack[u] >= ACK_OPAKOVANA_MS) {
    odpovez(m, rssi, snr);
    posledni_ack[u] = millis();
  }
  if (nova_zprava) uloz_okno(u);                  // po restartu přijímače nejde přehrát starou zprávu
  if (!nova_zprava) {
    Serial.printf("seq=%u už přijato - jen potvrzeno\n", m.seq);
    return;
  }
  if (!prazdne && m.seq > predtim) ztrat[u] += ztraceno(m.seq, predtim, false);
  else if (!prazdne && ztrat[u] > 0) ztrat[u]--;  // doplněná zpráva z fronty uzlu: už nechybí
  prijato[u]++;
  mam_zpravu = true;
  z_uzel = m.uzel; z_seq = m.seq; z_cas = millis(); z_rssi = rssi; z_snr = snr; z_bat = m.bat_mv;
  Serial.printf("uzel %u seq=%u rssi=%.0f snr=%.1f ztraceno=%u\n", m.uzel, m.seq, rssi, snr, ztrat[u]);
  rozsvit();
  zarad(m, rssi, snr);
}

static void ukaz_heslo(const char* sit, const char* heslo) {
  displej.zap();
  String r[4] = {"NASTAVENI", String("Wi-Fi: ") + sit, String("Heslo: ") + heslo, "http://192.168.4.1"};
  displej.ukaz(r, 4);
}

void setup() {
  Serial.begin(115200);
  delay(500);
  if (drzi_boot() || nacti("wifi_ssid").isEmpty() || nacti("klic").length() < 16 || nacti("hlidac").length() < 7)
    portal("VceliVaha-prijimac", "Včelí váha – přijímač", POLE, sizeof(POLE) / sizeof(POLE[0]), ukaz_heslo);
  klic = nacti("klic");
  hlidac = nacti("hlidac");
  nacti_okna();

  WiFi.mode(WIFI_STA);
  token = nacti("token");                         // až po zapnutí rádia: esp_random() je pak opravdu náhodné
  if (token.length() < 32) { token = novy_token(); uloz("token", token); }   // jen v zařízení, nikde jinde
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
  } else {
    preposli_krok();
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
