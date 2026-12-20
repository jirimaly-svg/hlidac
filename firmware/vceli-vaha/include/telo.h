// Pomocné části těla JSON pro Hlídač (bez Arduina, aby je šlo zkoušet na PC: pio test -e native).
#pragma once
#include <math.h>
#include <stdio.h>
#include <stddef.h>
#include <stdint.h>

namespace vv {

// Pole `"lora_dbm":-97` (RSSI zaokrouhlené na celé dBm) pro `values` čidla; Hlídač z něj kreslí
// mapu dosahu LoRa. Při rssi == 0 (údaj chybí) vrací prázdný řetězec. Vrací délku.
inline size_t pole_lora_dbm(float rssi, char* out, size_t n) {
  if (!n) return 0;
  out[0] = 0;
  if (rssi == 0) return 0;
  int w = snprintf(out, n, "\"lora_dbm\":%ld", lroundf(rssi));
  if (w < 0 || (size_t)w >= n) { out[0] = 0; return 0; }
  return (size_t)w;
}

// Zpráva, ve které nebyl změřen žádný úl (všechna raw == CHYBA), je test dosahu (uzel neváží).
// Přijímač ji pošle Hlídači jako čidlo „lora-test“ jen s lora_dbm, snr, temp_c a rssi.
// Pozn.: stejně se tváří zpráva, kde selhaly všechny HX711 – i tu přijímač vezme jako „lora-test“.
inline bool je_test_dosahu(const int32_t* raw, uint8_t n, int32_t chyba) {
  if (n == 0) return false;
  for (uint8_t i = 0; i < n; i++) if (raw[i] != chyba) return false;
  return true;
}

}  // namespace vv
