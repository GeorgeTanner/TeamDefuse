// TeamDefuse – Lightboard bench test (Nano R4 on the Lightboard stripboard, rev A)
// 1. At start-up every lamp lights in turn: row 1 lamp 1 ... row 7 lamp 8.
// 2. Then each toggle flips its block of four lamps whenever it changes position,
//    and the Serial Monitor (115200) prints which toggle it was.
// Pins: DATA D11, CLK D13, LATCH D10, OE D9 (low = lamps on). I2C: SDA A4, SCL A5.

#include <Wire.h>

const uint8_t DATA = 11, CLK = 13, LATCH = 10, OE = 9;
const uint8_t ROWS = 7, COLS = 8;            // lamps
const uint8_t TROWS = 6, TCOLS = 7;          // toggles
const uint8_t MCP[3] = {0x20, 0x21, 0x22};   // toggle rows 1&2, 3&4, 5&6
const uint16_t DEBOUNCE_MS = 30;
const uint16_t WALK_MS = 60;                 // lamp walk speed at start-up

uint8_t lamps[ROWS];          // bit c = lamp c+1 of that row is on
bool found[3];
uint16_t stableIn[3], lastRaw[3];
uint32_t changedAt[3];

void showLamps() {
  digitalWrite(LATCH, LOW);
  for (int r = ROWS - 1; r >= 0; r--) shiftOut(DATA, CLK, MSBFIRST, lamps[r]);   // TPIC1 = row 1 is first in the chain
  digitalWrite(LATCH, HIGH);
}

void mcpWrite(uint8_t a, uint8_t reg, uint8_t v) { Wire.beginTransmission(a); Wire.write(reg); Wire.write(v); Wire.endTransmission(); }

bool mcpRead(uint8_t a, uint16_t &v) {          // bits 0-7 = GPA0-7, 8-15 = GPB0-7, 1 = HIGH
  Wire.beginTransmission(a); Wire.write(0x12);
  if (Wire.endTransmission() != 0 || Wire.requestFrom(a, (uint8_t)2) != 2) return false;
  uint8_t lo = Wire.read(), hi = Wire.read();
  v = lo | (uint16_t)hi << 8;
  return true;
}

// toggle row tr (0-5), toggle tc (0-6) -> its bit in that chip's 16-bit read
uint8_t toggleBit(uint8_t tr, uint8_t tc) { return (tr % 2 ? 8 : 0) + tc; }

void flipBlock(uint8_t tr, uint8_t tc) {
  for (uint8_t r = tr; r <= tr + 1; r++) lamps[r] ^= (uint8_t)(0b11 << tc);
  showLamps();
}

void setup() {
  pinMode(OE, OUTPUT); digitalWrite(OE, HIGH);          // lamps off while we set up
  pinMode(DATA, OUTPUT); pinMode(CLK, OUTPUT); pinMode(LATCH, OUTPUT);
  showLamps();
  digitalWrite(OE, LOW);
  Serial.begin(115200);
  Wire.begin();
  delay(800);
  Serial.println("Lightboard bench test");
  for (int i = 0; i < 3; i++) {
    Wire.beginTransmission(MCP[i]);
    found[i] = Wire.endTransmission() == 0;
    Serial.print("MCP 0x"); Serial.print(MCP[i], HEX); Serial.print(" (toggle rows "); Serial.print(2 * i + 1);
    Serial.print(" & "); Serial.print(2 * i + 2);
    Serial.println(found[i] ? ") found" : ") NOT FOUND - check SDA/SCL, pull-ups, address links");
    if (found[i]) {
      mcpWrite(MCP[i], 0x00, 0xFF); mcpWrite(MCP[i], 0x01, 0xFF);   // all inputs
      mcpWrite(MCP[i], 0x0C, 0xFF); mcpWrite(MCP[i], 0x0D, 0xFF);   // pull-ups on
      mcpRead(MCP[i], stableIn[i]); lastRaw[i] = stableIn[i];
    }
  }
  Serial.println("Lamp walk: row 1 lamp 1 ... row 7 lamp 8");
  for (int r = 0; r < ROWS; r++)
    for (int c = 0; c < COLS; c++) { memset(lamps, 0, sizeof lamps); lamps[r] = 1 << c; showLamps(); delay(WALK_MS); }
  memset(lamps, 0, sizeof lamps); showLamps();
  Serial.println("Ready: flip any toggle");
}

void loop() {
  uint32_t now = millis();
  for (int i = 0; i < 3; i++) {
    if (!found[i]) continue;
    uint16_t raw;
    if (!mcpRead(MCP[i], raw)) continue;
    if (raw != lastRaw[i]) { lastRaw[i] = raw; changedAt[i] = now; }
    if (raw != stableIn[i] && now - changedAt[i] >= DEBOUNCE_MS) {
      uint16_t diff = raw ^ stableIn[i];
      stableIn[i] = raw;
      for (uint8_t half = 0; half < 2; half++) {
        uint8_t tr = 2 * i + half;
        for (uint8_t tc = 0; tc < TCOLS; tc++) {
          uint8_t b = toggleBit(tr, tc);
          if (diff & (1u << b)) {
            flipBlock(tr, tc);
            Serial.print("Toggle row "); Serial.print(tr + 1); Serial.print(", toggle "); Serial.print(tc + 1);
            Serial.println(raw & (1u << b) ? " -> open" : " -> closed");
          }
        }
      }
      if (diff & 0x8080) { Serial.print("Note: unused input changed on MCP 0x"); Serial.println(MCP[i], HEX); }
    }
  }
  delay(2);
}
