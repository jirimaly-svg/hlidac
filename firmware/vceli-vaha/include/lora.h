// Společné nastavení LoRa pro XIAO ESP32S3 & Wio-SX1262 (B2B konektor).
#pragma once
#include <RadioLib.h>
#include <SPI.h>

namespace vv {

// Piny Wio-SX1262 pro XIAO ESP32S3 (stejné jako v Meshtastic variantě seeed-xiao-s3).
static const int LORA_SCK = 7, LORA_MISO = 8, LORA_MOSI = 9;
static const int LORA_NSS = 41, LORA_DIO1 = 39, LORA_RST = 42, LORA_BUSY = 40, LORA_RXEN = 38;

// EU 868: podpásmo 869,4–869,65 MHz (10 % vysílací doby, do 500 mW). SF7/125 kHz: zpráva ~50–90 ms.
static const float FREKVENCE = 869.45;
static const float SIRKA = 125.0;
static const uint8_t SF = 7, CR = 5;
static const int8_t VYKON_DBM = 14;
static const uint8_t SYNC = 0x12;   // soukromá síť (ne LoRaWAN)

inline int lora_start(SX1262& radio) {
  SPI.begin(LORA_SCK, LORA_MISO, LORA_MOSI, LORA_NSS);
  int st = radio.begin(FREKVENCE, SIRKA, SF, CR, SYNC, VYKON_DBM, 8, 1.8 /* TCXO */);
  if (st != RADIOLIB_ERR_NONE) return st;
  radio.setDio2AsRfSwitch(true);
  radio.setRfSwitchPins(LORA_RXEN, RADIOLIB_NC);
  radio.setCRC(2);
  return RADIOLIB_ERR_NONE;
}

}  // namespace vv
