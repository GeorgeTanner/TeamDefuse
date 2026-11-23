// Arduino-side drivers shared by all module boards (Nano R4 / any ArduinoCore-API board).
#pragma once
#include <Arduino.h>
#include <SPI.h>
#include <Wire.h>

#include "../td_core/Link.h"

namespace td {

// ------------------------------------------------------------------------- MCP23017
// 16 inputs with internal pull-ups, read as one 16-bit word (bit 0..7 = GPA0..7,
// bit 8..15 = GPB0..7). A missing or failing chip is reported, never hangs the loop.
class MCP23017 {
 public:
  explicit MCP23017(uint8_t addr = 0x20, TwoWire* wire = &Wire) : addr_(addr), wire_(wire) {}
  void setAddress(uint8_t addr) { addr_ = addr; }

  bool begin() {
    present_ = writeReg(0x00, 0xFF) && writeReg(0x01, 0xFF)    // IODIRA/B: all inputs
               && writeReg(0x02, 0x00) && writeReg(0x03, 0x00)  // IPOLA/B: no inversion
               && writeReg(0x0C, 0xFF) && writeReg(0x0D, 0xFF); // GPPUA/B: pull-ups on
    return present_;
  }

  bool read(uint16_t& value) {
    wire_->beginTransmission(addr_);
    wire_->write((uint8_t)0x12);  // GPIOA, auto-increments to GPIOB
    if (wire_->endTransmission() != 0 || wire_->requestFrom(addr_, (size_t)2) != 2) {
      present_ = false;
      return false;
    }
    uint8_t a = wire_->read();
    uint8_t b = wire_->read();
    value = (uint16_t)a | ((uint16_t)b << 8);
    return true;
  }

  bool present() const { return present_; }
  uint8_t address() const { return addr_; }

 private:
  bool writeReg(uint8_t reg, uint8_t val) {
    wire_->beginTransmission(addr_);
    wire_->write(reg);
    wire_->write(val);
    return wire_->endTransmission() == 0;
  }

  uint8_t addr_;
  TwoWire* wire_;
  bool present_ = false;
};

// Reads several MCP23017s into one 64-bit word: chip k fills bits 16k..16k+15.
// Pass invert=true for active-low inputs (button/switch to GND reads as 1).
template <uint8_t CHIPS>
class ExpanderBank {
 public:
  explicit ExpanderBank(const uint8_t (&addrs)[CHIPS]) {
    for (uint8_t i = 0; i < CHIPS; i++) chips_[i].setAddress(addrs[i]);
  }
  bool begin() {
    ok_ = true;
    for (uint8_t i = 0; i < CHIPS; i++) ok_ &= chips_[i].begin();
    return ok_;
  }
  bool read(uint64_t& out, bool invert) {
    out = 0;
    for (uint8_t i = 0; i < CHIPS; i++) {
      uint16_t v;
      if (!chips_[i].read(v)) return ok_ = false;
      out |= (uint64_t)(invert ? (uint16_t)~v : v) << (16 * i);
    }
    return true;
  }
  bool ok() const { return ok_; }
  // First missing chip's I2C address, or 0.
  uint8_t missing() const {
    for (uint8_t i = 0; i < CHIPS; i++)
      if (!chips_[i].present()) return chips_[i].address();
    return 0;
  }

 private:
  MCP23017 chips_[CHIPS];
  bool ok_ = false;
};

// ------------------------------------------------------------------- TPIC6B595 chain
// Daisy-chained power shift registers over SPI (SER IN = COPI, SRCK = SCK, RCK = latch).
// Bit i -> chip i/8 (chip 0 is the one wired to the Nano), drain i%8. Bit set = lamp on.
// G (output enable, active low) on a PWM pin gives global brightness; put a 10k pull-up
// on G so lamps stay dark while the Nano boots. SRCLR tied to 5V.
class TPIC6B595Chain {
 public:
  TPIC6B595Chain(uint8_t chips, uint8_t latchPin, int8_t oePin, uint32_t spiHz = 1000000)
      : chips_(chips), latch_(latchPin), oe_(oePin), hz_(spiHz) {}

  void begin() {
    pinMode(latch_, OUTPUT);
    digitalWrite(latch_, LOW);
    SPI.begin();
    write(0, 0, true);
    if (oe_ >= 0) {
      pinMode(oe_, OUTPUT);
      setBrightness(255);
    }
  }

  // Re-sends at least every 500 ms even when unchanged, so a glitch on a long lamp cable
  // can't leave a wrong pattern latched.
  void write(uint64_t bits, uint32_t now, bool force = false) {
    if (!force && bits == last_ && (uint32_t)(now - lastAt_) < 500) return;
    SPI.beginTransaction(SPISettings(hz_, MSBFIRST, SPI_MODE0));
    for (int c = chips_ - 1; c >= 0; c--) SPI.transfer((uint8_t)(bits >> (8 * c)));
    SPI.endTransaction();
    digitalWrite(latch_, HIGH);
    delayMicroseconds(1);
    digitalWrite(latch_, LOW);
    last_ = bits;
    lastAt_ = now;
  }

  void setBrightness(uint8_t b) {
    if (oe_ < 0) return;
    if (b >= 255) digitalWrite(oe_, LOW);  // fully enabled
    else analogWrite(oe_, 255 - b);       // G is active low
  }

 private:
  uint8_t chips_, latch_;
  int8_t oe_;
  uint32_t hz_;
  uint64_t last_ = ~0ULL;
  uint32_t lastAt_ = 0;
};

// Remap a logical bitmask (button/lamp/wire index) through a wiring table.
template <uint8_t N>
inline uint64_t remap(uint64_t in, const uint8_t (&table)[N]) {
  uint64_t out = 0;
  for (uint8_t i = 0; i < N; i++)
    if (in & (1ULL << i)) out |= 1ULL << table[i];
  return out;
}
// Inverse: physical bits -> logical index order.
template <uint8_t N>
inline uint64_t gather(uint64_t phys, const uint8_t (&table)[N]) {
  uint64_t out = 0;
  for (uint8_t i = 0; i < N; i++)
    if (phys & (1ULL << table[i])) out |= 1ULL << i;
  return out;
}

// ----------------------------------------------------------------------- serial link IO
// Writes are dropped while the USB port isn't open (no DTR), so a board that isn't
// connected to the Q never blocks in Serial.write().
template <class S>
class SerialIO : public LinkIO {
 public:
  explicit SerialIO(S& s) : s_(s) {}
  int read() override { return s_.available() > 0 ? s_.read() : -1; }
  int availableForWrite() override { return s_ ? 256 : 0; }
  void write(const char* p, size_t n) override { s_.write((const uint8_t*)p, n); }

 private:
  S& s_;
};

// --------------------------------------------------------------------------- outputs
// Non-blocking timed pulse (ejector / latch solenoid via MOSFET).
class Pulse {
 public:
  explicit Pulse(int8_t pin) : pin_(pin) {}
  void begin() {
    if (pin_ < 0) return;
    pinMode(pin_, OUTPUT);
    digitalWrite(pin_, LOW);
  }
  void fire(uint32_t now, uint16_t ms) {
    if (pin_ < 0) return;
    digitalWrite(pin_, HIGH);
    offAt_ = now + ms;
    on_ = true;
  }
  void update(uint32_t now) {
    if (on_ && (int32_t)(now - offAt_) >= 0) {
      digitalWrite(pin_, LOW);
      on_ = false;
    }
  }

 private:
  int8_t pin_;
  bool on_ = false;
  uint32_t offAt_ = 0;
};

// On-board LED: slow blink = OK and linked, fast = fault, double = no host.
class StatusLed {
 public:
  void begin() { pinMode(LED_BUILTIN, OUTPUT); }
  void update(uint32_t now, bool fault, bool hostLost) {
    bool on;
    if (fault) on = (now / 100) % 2;
    else if (hostLost) on = (now % 1000) < 100 || ((now % 1000) > 200 && (now % 1000) < 300);
    else on = (now / 500) % 2;
    digitalWrite(LED_BUILTIN, on ? HIGH : LOW);
  }
};

// Seed for puzzle randomness: timing jitter + floating analog pin noise.
inline uint32_t entropySeed() {
  uint32_t s = micros();
  for (uint8_t i = 0; i < 8; i++) s = (s << 3) ^ (uint32_t)analogRead(A7) ^ micros();
  return s;
}

}  // namespace td
