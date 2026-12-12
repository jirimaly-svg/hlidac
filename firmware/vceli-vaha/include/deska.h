// Zapojení desky. Vybírá se v platformio.ini:
//   -DDESKA_HELTEC_V43  Heltec WiFi LoRa 32 V4.3 (ESP32-S3R2 + SX1262 + zesilovač KCT8103L, OLED)
//   (nic)               Seeed XIAO ESP32S3 & Wio-SX1262 Kit
#pragma once
#include <stdint.h>

namespace vv {

#if defined(DESKA_HELTEC_V43)

static const char* const DESKA = "Heltec V4.3";

// SX1262 (stejné jako V3)
static const int LORA_SCK = 9, LORA_MISO = 11, LORA_MOSI = 10;
static const int LORA_NSS = 8, LORA_DIO1 = 14, LORA_RST = 12, LORA_BUSY = 13;
// Zesilovač KCT8103L (V4.3; V4.2 má jiný čip GC1109 a jiné piny – není podporováno).
// Režimy podle Heltecu: TX = CSD 1, CTX 1, CPS 1; RX s LNA = CSD 1, CTX 0. CPS řídí DIO2 rádia.
static const int FEM_NAPAJENI = 7;     // VFEM_Ctrl, HIGH = zesilovač napájen
static const int FEM_CSD = 2;          // HIGH = zesilovač zapnut
static const int LORA_RXEN = -1;
static const int LORA_TXEN = 5;        // PA_CTX: RadioLib dá HIGH jen při vysílání
// Výkon do zesilovače. KCT8103L přidá ~11 dB → na anténě ~14 dBm (jako XIAO).
// Podpásmo 869,4–869,65 MHz dovoluje až 27 dBm ERP, tady to ale není potřeba.
static const int8_t VYKON_DBM = 3;

static const bool MA_DISPLEJ = true;
static const int OLED_SDA = 17, OLED_SCL = 18, OLED_RST = 21;
static const int VEXT = 36;            // LOW = napájení OLED (a konektoru Ve) zapnuto

static const int PIN_BATERIE = 1;      // dělič na desce, Li-ion článek na konektoru BAT
static const int PIN_BATERIE_ZAP = 37; // ADC_Ctrl: HIGH = měřit
static const float BATERIE_DELIC = 4.9f;

static const int PIN_TLACITKO = 0;     // PRG
static const int PIN_LED = 35;

// HX711: SCK společné, DT pro úly 1–6. GNSS konektor se nepoužívá.
static const int PIN_HX_SCK = 47;
static const int PIN_HX_DOUT[6] = {48, 4, 6, 3, 33, 34};

#else  // Seeed XIAO ESP32S3 & Wio-SX1262 (B2B konektor), piny jako Meshtastic varianta seeed-xiao-s3

static const char* const DESKA = "XIAO ESP32S3";

static const int LORA_SCK = 7, LORA_MISO = 8, LORA_MOSI = 9;
static const int LORA_NSS = 41, LORA_DIO1 = 39, LORA_RST = 42, LORA_BUSY = 40;
static const int FEM_NAPAJENI = -1, FEM_CSD = -1;
static const int LORA_RXEN = 38;
static const int LORA_TXEN = -1;
static const int8_t VYKON_DBM = 14;

static const bool MA_DISPLEJ = false;
static const int OLED_SDA = -1, OLED_SCL = -1, OLED_RST = -1;
static const int VEXT = -1;

static const int PIN_BATERIE = 1;      // D0: dělič 1 MΩ / 1 MΩ z +baterie (3× AA do pinu 5V)
static const int PIN_BATERIE_ZAP = -1;
static const float BATERIE_DELIC = 2.0f;

static const int PIN_TLACITKO = 0;     // B (BOOT)
static const int PIN_LED = -1;

static const int PIN_HX_SCK = 2;                          // D1
static const int PIN_HX_DOUT[6] = {3, 4, 5, 6, 43, 44};   // D2–D7 (D6/D7 přes 1 kΩ)

#endif

}  // namespace vv
