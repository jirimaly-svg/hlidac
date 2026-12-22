# Tabulka spojů (netlist) – nosná DPS uzlu včelí váhy

Piny ESP32-S3 podle `firmware/vceli-vaha/include/deska.h` (jediný zdroj pravdy). Polohu pinů na lištách
Heltecu ověř podle pinoutu **Heltec WiFi LoRa 32 V4.3** a potisku desky.

| Síť | Z | Přes | Na |
|---|---|---|---|
| +3V3 | U1 pin 3V3 | – | C1, C2, R2, R10, J2–J8 pin 1, U2/U3 VCC, C3–C9 |
| GND | U1 pin GND | – | C1–C9, J2–J7 pin 2, J8 pin 3, U2/U3 GND, BAT− |
| SCK | U1 GPIO47 | R1 100 Ω | J2–J7 pin 3, U2 kanál 1, R2 10 kΩ na +3V3 |
| DT1 | U1 GPIO48 | R3 100 Ω | J2 pin 4, U2 kanál 2 |
| DT2 | U1 GPIO4 | R4 100 Ω | J3 pin 4, U2 kanál 3 |
| DT3 | U1 GPIO6 | R5 100 Ω | J4 pin 4, U2 kanál 4 |
| DT4 | U1 GPIO3 ⚠ | R6 100 Ω | J5 pin 4, U3 kanál 1 |
| DT5 | U1 GPIO33 | R7 100 Ω | J6 pin 4, U3 kanál 2 |
| DT6 | U1 GPIO34 | R8 100 Ω | J7 pin 4, U3 kanál 3 |
| DATA (1-Wire) | U1 GPIO42 * | R9 100 Ω | J8 pin 2, U3 kanál 4, R10 4,7 kΩ na +3V3 |
| BAT+ | BT1 + | F1, SW1 | J1 → konektor BAT desky (+) |
| BAT− | BT1 − | – | J1 → konektor BAT desky (−), GND |

**Konektory J2–J7 (úl 1–6):** 1 = 3V3, 2 = GND, 3 = SCK, 4 = DT. **J8 (DS18B20):** 1 = 3V3, 2 = DATA, 3 = GND.

⚠ **GPIO3** je u ESP32-S3 strapping pin (volba zdroje JTAG). Při startu ho nesmí nic tlačit do opačné úrovně:
HX711 na úlu 4 má DOUT při zapnutí v log. 1, což by nemělo vadit – ověřit na desce.

\* **GPIO42** pro DS18B20 je návrh (není ve firmwaru ani v obsazených pinech; není strapping pin). Před výrobou
DPS ověř, že je na lištách Heltecu V4.3 vyvedený a volný, a doplň ho do `deska.h`.

Nepoužité a obsazené piny (nic nepřipojovat): 0 (PRG), 1 (měření baterie), 2, 5, 7 (zesilovač LoRa),
8–14 (rádio SX1262), 17, 18, 21 (OLED), 35 (LED), 36 (Vext), 37 (ADC_Ctrl), 19/20 (USB).
