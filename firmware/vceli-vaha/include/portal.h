// Konfigurační stránka zařízení (Wi-Fi hotspot). Tajemství (klíč, heslo Wi-Fi) se zadávají jen tady,
// ukládají se do paměti zařízení (NVS) a nikdy se nezobrazují zpět ani neposílají jinam.
#pragma once
#include <Arduino.h>
#include <Preferences.h>
#include <WebServer.h>
#include <WiFi.h>

namespace vv {

// Heslo hotspotu se při každém spuštění portálu vylosuje (audit 22. 12. 2026: pevné heslo znal každý
// a v dosahu šlo přepsat adresu Hlídače). Ukáže se na displeji a na sériové lince.
static const char HESLO_ZNAKY[] = "abcdefghjkmnpqrstuvwxyz23456789";   // bez 0/O, 1/l/i
inline String nahodne_heslo(int n = 10) {
  String h;
  for (int i = 0; i < n; i++) h += HESLO_ZNAKY[esp_random() % (sizeof(HESLO_ZNAKY) - 1)];
  return h;
}
static const uint32_t PORTAL_MS = 15UL * 60 * 1000;

struct Pole {
  const char* klic;        // jméno v NVS a ve formuláři
  const char* popis;
  bool tajne;              // nezobrazovat hodnotu, prázdné pole = ponechat
  int min_delka;           // 0 = nepovinné
  const char* vychozi;
};

inline String esc(const String& s) {
  String o;
  for (char c : s) {
    if (c == '<') o += "&lt;"; else if (c == '>') o += "&gt;"; else if (c == '&') o += "&amp;";
    else if (c == '"') o += "&quot;"; else o += c;
  }
  return o;
}

inline String nacti(const char* klic, const char* vychozi = "") {
  Preferences p; p.begin("vv", true);
  String v = p.getString(klic, vychozi);
  p.end();
  return v;
}

inline void uloz(const char* klic, const String& v) {
  Preferences p; p.begin("vv", false);
  p.putString(klic, v);
  p.end();
}

// Spustí hotspot `nazev` se stránkou na 192.168.4.1. Po uložení nebo po PORTAL_MS restartuje zařízení.
inline void portal(const char* nazev, const char* titulek, const Pole* pole, size_t n,
                   void (*ukaz_heslo)(const char* sit, const char* heslo) = nullptr) {
  WiFi.mode(WIFI_AP);                        // až se zapnutým rádiem je esp_random() opravdu náhodné
  const String heslo = nahodne_heslo();
  WiFi.softAP(nazev, heslo.c_str());
  Serial.printf("Nastavení: Wi-Fi %s, heslo %s, http://192.168.4.1\n", nazev, heslo.c_str());
  if (ukaz_heslo) ukaz_heslo(nazev, heslo.c_str());
  WebServer srv(80);
  String chyba;
  bool hotovo = false;

  auto stranka = [&]() {
    String h = F("<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
                 "<style>body{font-family:sans-serif;max-width:480px;margin:20px auto;padding:0 12px}"
                 "label{display:block;margin:12px 0 4px}input{width:100%;padding:8px;font-size:16px}"
                 "button{margin-top:16px;padding:10px 20px;font-size:16px}.e{color:#b00}</style><h2>");
    h += titulek;
    h += F("</h2>");
    if (chyba.length()) h += "<p class=e>" + esc(chyba) + "</p>";
    h += F("<form method=post>");
    for (size_t i = 0; i < n; i++) {
      String v = nacti(pole[i].klic, pole[i].vychozi);
      h += "<label>" + String(pole[i].popis) + "</label><input name='" + pole[i].klic + "'";
      if (pole[i].tajne) h += String(" type=password placeholder='") + (v.length() ? "nastaveno – prázdné = ponechat" : "") + "'";
      else h += " value=\"" + esc(v) + "\"";
      h += ">";
    }
    h += F("<button>Uložit a restartovat</button></form>");
    srv.send(200, "text/html; charset=utf-8", h);
  };

  srv.on("/", HTTP_GET, stranka);
  srv.on("/", HTTP_POST, [&]() {
    chyba = "";
    for (size_t i = 0; i < n; i++) {
      String v = srv.arg(pole[i].klic); v.trim();
      bool ponechat = pole[i].tajne && v.length() == 0 && nacti(pole[i].klic).length() > 0;
      if (!ponechat && (int)v.length() < pole[i].min_delka)
        chyba += String(pole[i].popis) + ": aspoň " + pole[i].min_delka + " znaků. ";
    }
    if (chyba.length()) { stranka(); return; }
    for (size_t i = 0; i < n; i++) {
      String v = srv.arg(pole[i].klic); v.trim();
      if (pole[i].tajne && v.length() == 0) continue;
      uloz(pole[i].klic, v);
    }
    uloz("okno_reset", "1");                 // přijímač po uložení zapomene čísla zpráv (např. po nahrání uzlu)
    srv.send(200, "text/html; charset=utf-8",
             F("<meta charset=utf-8><p>Uloženo. Zařízení se restartuje a hotspot zmizí.</p>"));
    hotovo = true;
  });
  srv.begin();
  uint32_t start = millis();
  while (!hotovo && millis() - start < PORTAL_MS) { srv.handleClient(); delay(5); }
  delay(1500);
  ESP.restart();
}

// Tlačítko BOOT (GPIO0) držené při zapnutí = vynutit konfiguraci.
inline bool drzi_boot() {
  pinMode(0, INPUT_PULLUP);
  delay(50);
  return digitalRead(0) == LOW;
}

}  // namespace vv
