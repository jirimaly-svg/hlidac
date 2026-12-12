// OLED 128×64 (jen Heltec). Na desce bez displeje se řádky jen vypíšou na sériovou linku.
// Písmo je bez háčků a čárek (displejová písma je nemají spolehlivě).
#pragma once
#include <Arduino.h>

#include "deska.h"

#if defined(DESKA_HELTEC_V43)
#include <U8g2lib.h>
#include <Wire.h>
#endif

namespace vv {

class Displej {
 public:
  void zap() {
#if defined(DESKA_HELTEC_V43)
    if (!zapnuty_) {
      pinMode(VEXT, OUTPUT);
      digitalWrite(VEXT, LOW);
      delay(50);
      if (!init_) { oled_.begin(); init_ = true; } else oled_.setPowerSave(0);
      zapnuty_ = true;
    }
#endif
  }

  void vyp() {
#if defined(DESKA_HELTEC_V43)
    if (zapnuty_) { oled_.setPowerSave(1); zapnuty_ = false; }
#endif
  }

  // Před hlubokým spánkem: odpojit napájení displeje.
  void odpojit() {
    vyp();
#if defined(DESKA_HELTEC_V43)
    pinMode(VEXT, OUTPUT);
    digitalWrite(VEXT, HIGH);
#endif
  }

  bool zapnuty() const { return zapnuty_; }

  // Až 6 řádků po ~21 znacích. První řádek je zvýrazněný nadpis.
  void ukaz(const String* radky, int n) {
#if defined(DESKA_HELTEC_V43)
    if (!zapnuty_) return;
    oled_.clearBuffer();
    oled_.setFont(u8g2_font_6x10_tr);
    for (int i = 0; i < n && i < 6; i++) {
      if (i == 0) {
        oled_.drawBox(0, 0, 128, 11);
        oled_.setDrawColor(0);
        oled_.drawStr(1, 9, radky[0].c_str());
        oled_.setDrawColor(1);
      } else {
        oled_.drawStr(0, 10 + i * 10 + 1, radky[i].c_str());
      }
    }
    oled_.sendBuffer();
#else
    for (int i = 0; i < n; i++) Serial.printf("%s%s", i ? " | " : "", radky[i].c_str());
    Serial.println();
#endif
  }

 private:
  bool zapnuty_ = false;
#if defined(DESKA_HELTEC_V43)
  bool init_ = false;
  U8G2_SSD1306_128X64_NONAME_F_HW_I2C oled_{U8G2_R0, (uint8_t)OLED_RST, (uint8_t)OLED_SCL, (uint8_t)OLED_SDA};
#endif
};

}  // namespace vv
