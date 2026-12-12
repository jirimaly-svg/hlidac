// Společné nastavení LoRa (piny podle desky v deska.h).
#pragma once
#include <Arduino.h>
#include <RadioLib.h>
#include <SPI.h>

#include "deska.h"

namespace vv {

// EU 868: podpásmo 869,4–869,65 MHz (10 % vysílací doby, do 500 mW). SF7/125 kHz: zpráva ~50–90 ms.
static const float FREKVENCE = 869.45;
static const float SIRKA = 125.0;
static const uint8_t SF = 7, CR = 5;
static const uint8_t SYNC = 0x12;   // soukromá síť (ne LoRaWAN)

inline uint32_t nc(int pin) { return pin < 0 ? RADIOLIB_NC : (uint32_t)pin; }

// Zesilovač (jen Heltec V4.3): napájení a CSD zapnout, CTX přepíná RadioLib.
inline void fem_zap() {
  if (FEM_NAPAJENI >= 0) { pinMode(FEM_NAPAJENI, OUTPUT); digitalWrite(FEM_NAPAJENI, HIGH); }
  if (FEM_CSD >= 0) { pinMode(FEM_CSD, OUTPUT); digitalWrite(FEM_CSD, HIGH); }
  if (LORA_TXEN >= 0) { pinMode(LORA_TXEN, OUTPUT); digitalWrite(LORA_TXEN, LOW); }
  if (FEM_NAPAJENI >= 0) delay(1);
}

// Před hlubokým spánkem: zesilovač vypnout (jinak bere proud). Piny se pak drží přes gpio_hold.
inline void fem_vyp() {
  if (LORA_TXEN >= 0) { pinMode(LORA_TXEN, OUTPUT); digitalWrite(LORA_TXEN, LOW); }
  if (FEM_CSD >= 0) { pinMode(FEM_CSD, OUTPUT); digitalWrite(FEM_CSD, LOW); }
  if (FEM_NAPAJENI >= 0) { pinMode(FEM_NAPAJENI, OUTPUT); digitalWrite(FEM_NAPAJENI, LOW); }
}

inline int lora_start(SX1262& radio) {
  fem_zap();
  SPI.begin(LORA_SCK, LORA_MISO, LORA_MOSI, LORA_NSS);
  int st = radio.begin(FREKVENCE, SIRKA, SF, CR, SYNC, VYKON_DBM, 8, 1.8 /* TCXO */);
  if (st != RADIOLIB_ERR_NONE) return st;
  radio.setDio2AsRfSwitch(true);
  radio.setRfSwitchPins(nc(LORA_RXEN), nc(LORA_TXEN));
  radio.setCRC(2);
  return RADIOLIB_ERR_NONE;
}

}  // namespace vv
