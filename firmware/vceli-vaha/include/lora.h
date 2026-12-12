// Společné nastavení LoRa pro Heltec WiFi LoRa 32 V4.3 (ESP32-S3R2 + SX1262 + zesilovač KCT8103L).
// Piny a ovládání zesilovače podle Heltec datasheetu V4.3 a Meshtastic varianty heltec_v4.
#pragma once
#include <RadioLib.h>
#include <SPI.h>
#include <driver/gpio.h>

namespace vv {

// SX1262 na desce (stejné jako V3).
static const int LORA_SCK = 9, LORA_MISO = 11, LORA_MOSI = 10;
static const int LORA_NSS = 8, LORA_DIO1 = 14, LORA_RST = 12, LORA_BUSY = 13;

// Zesilovač (FEM) KCT8103L: GPIO7 = napájení zesilovače, GPIO2 = CSD (zapnutí),
// GPIO5 = CTX (vysílání / příjem přes LNA). Přepínání TX/RX dělá i DIO2 SX1262 (pin CPS).
static const int FEM_NAPAJENI = 7, FEM_CSD = 2, FEM_CTX = 5;

// Vext (GPIO36) spíná 3,3 V pro displej a periferie desky; aktivní v log. 0.
static const int VEXT = 36;

// EU 868: podpásmo 869,4–869,65 MHz (10 % vysílací doby, do 500 mW). SF7/125 kHz: zpráva ~50–90 ms.
static const float FREKVENCE = 869.45;
static const float SIRKA = 125.0;
static const uint8_t SF = 7, CR = 5;
// Výkon čipu SX1262. Zesilovač desky přidá zhruba +11 dB, takže 3 dBm dá na anténě ~14 dBm (~25 mW):
// na 150 m s přímou viditelností víc než dost a hluboko pod limitem podpásma.
static const int8_t VYKON_DBM = 3;
static const uint8_t SYNC = 0x12;   // soukromá síť (ne LoRaWAN)

inline void pin_uvolni(int pin) { gpio_hold_dis((gpio_num_t)pin); }

inline void pin_drz(int pin, int uroven) {
  pinMode(pin, OUTPUT);
  digitalWrite(pin, uroven);
  gpio_hold_en((gpio_num_t)pin);
}

// Zapne napájení desky (Vext) a zesilovač v režimu příjmu s LNA.
inline void deska_zapni() {
  pin_uvolni(VEXT);
  pin_uvolni(FEM_NAPAJENI);
  pin_uvolni(FEM_CSD);
  pin_uvolni(FEM_CTX);
  pinMode(VEXT, OUTPUT);
  digitalWrite(VEXT, LOW);
  pinMode(FEM_NAPAJENI, OUTPUT);
  digitalWrite(FEM_NAPAJENI, HIGH);
  delay(5);                                       // náběh napájení zesilovače
  pinMode(FEM_CSD, OUTPUT);
  digitalWrite(FEM_CSD, HIGH);
  pinMode(FEM_CTX, OUTPUT);
  digitalWrite(FEM_CTX, LOW);
}

// Před hlubokým spánkem: vypnout zesilovač i Vext a stav podržet (jinak by bral proud).
inline void deska_vypni() {
  pin_drz(FEM_CSD, LOW);
  pin_drz(FEM_CTX, LOW);
  pin_drz(FEM_NAPAJENI, LOW);
  pin_drz(VEXT, HIGH);
}

inline int lora_start(SX1262& radio) {
  deska_zapni();
  SPI.begin(LORA_SCK, LORA_MISO, LORA_MOSI, LORA_NSS);
  int st = radio.begin(FREKVENCE, SIRKA, SF, CR, SYNC, VYKON_DBM, 8, 1.8 /* TCXO */);
  if (st != RADIOLIB_ERR_NONE) return st;
  radio.setDio2AsRfSwitch(true);                  // CPS zesilovače
  radio.setRfSwitchPins(RADIOLIB_NC, FEM_CTX);    // CTX: 1 při vysílání, 0 při příjmu (LNA)
  radio.setCRC(2);
  return RADIOLIB_ERR_NONE;
}

}  // namespace vv
