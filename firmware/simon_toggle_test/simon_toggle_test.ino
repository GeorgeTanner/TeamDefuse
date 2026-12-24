// TeamDefuse – Simon Says toggle test (Nano R4)
// Each button press toggles that button's LED on/off.
// Wiring (rev E): MCP23017 on I2C (A4 SDA, A5 SCL), switches a..f on GPA0..GPA5 (LOW = pressed)
//                 TPIC6B595 chain: DATA D13, CLK D2, LATCH D3. Board 1 first in the chain.
// Serial Monitor at 115200 shows each press and which boards answered on I2C.

#include <Wire.h>

const int NBOARDS = 1;                                  // set to 2..4 as you chain more boards
const uint8_t ADDR[4] = {0x20, 0x21, 0x22, 0x23};      // board 1..4
const uint8_t DATA = 13, CLK = 2, LATCH = 3;
const uint8_t LED_DRAIN[6] = {3, 2, 1, 0, 4, 5};       // a..f -> TPIC DRAIN number
const char LETTER[6] = {'a', 'b', 'c', 'd', 'e', 'f'};
const uint16_t DEBOUNCE_MS = 25;

uint8_t ledOn[4];        // bit k = button k's LED is on (a = bit 0)
uint8_t stable[4];       // debounced pressed state, bit k = pressed
uint8_t lastRaw[4];
uint32_t changedAt[4];
bool present[4];

void mcpWrite(uint8_t addr, uint8_t reg, uint8_t val) {
  Wire.beginTransmission(addr); Wire.write(reg); Wire.write(val); Wire.endTransmission();
}

uint8_t readPressed(uint8_t addr) {                     // bits 0-5, 1 = pressed
  Wire.beginTransmission(addr); Wire.write(0x12);       // GPIOA
  if (Wire.endTransmission() != 0) return 0;
  if (Wire.requestFrom(addr, (uint8_t)1) != 1) return 0;
  return (~Wire.read()) & 0x3F;
}

void writeLamps() {
  digitalWrite(LATCH, LOW);
  for (int i = NBOARDS - 1; i >= 0; i--) {             // last board first
    uint8_t out = 0;
    for (int k = 0; k < 6; k++) if (ledOn[i] & (1 << k)) out |= 1 << LED_DRAIN[k];
    shiftOut(DATA, CLK, MSBFIRST, out);
  }
  digitalWrite(LATCH, HIGH);
}

void setup() {
  pinMode(DATA, OUTPUT); pinMode(CLK, OUTPUT); pinMode(LATCH, OUTPUT);
  writeLamps();                                         // all LEDs off
  Serial.begin(115200);
  Wire.begin();
  delay(500);
  Serial.println("Simon toggle test");
  for (int i = 0; i < NBOARDS; i++) {
    Wire.beginTransmission(ADDR[i]);
    present[i] = (Wire.endTransmission() == 0);
    Serial.print("Board "); Serial.print(i + 1); Serial.print(" (0x"); Serial.print(ADDR[i], HEX);
    Serial.println(present[i] ? ") found" : ") NOT FOUND - check SDA/SCL, pull-ups, RESET, address links");
    if (present[i]) {
      mcpWrite(ADDR[i], 0x00, 0xFF);                    // IODIRA: all inputs
      mcpWrite(ADDR[i], 0x0C, 0xFF);                    // GPPUA: pull-ups on
    }
  }
}

void loop() {
  uint32_t now = millis();
  bool changed = false;
  for (int i = 0; i < NBOARDS; i++) {
    if (!present[i]) continue;
    uint8_t raw = readPressed(ADDR[i]);
    if (raw != lastRaw[i]) { lastRaw[i] = raw; changedAt[i] = now; }
    if (raw != stable[i] && now - changedAt[i] >= DEBOUNCE_MS) {
      uint8_t newlyPressed = raw & ~stable[i];
      stable[i] = raw;
      for (int k = 0; k < 6; k++) {
        if (newlyPressed & (1 << k)) {
          ledOn[i] ^= 1 << k;
          changed = true;
          Serial.print("Board "); Serial.print(i + 1); Serial.print(" button "); Serial.print(LETTER[k]);
          Serial.println(ledOn[i] & (1 << k) ? " -> LED ON" : " -> LED OFF");
        }
      }
    }
  }
  if (changed) writeLamps();
  delay(2);
}
