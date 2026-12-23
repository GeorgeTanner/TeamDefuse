// Arduino-side drivers shared by all module boards (Nano R4 / any ArduinoCore-API board).
#pragma once
#include <Arduino.h>
#include <SPI.h>
#include <Wire.h>

#include "../td_core/Link.h"
#include "../td_core/SevenSeg.h"

#ifndef TD_NOISE_PIN
#if defined(ARDUINO_ARCH_RP2040)
#define TD_NOISE_PIN A2   // Pico: no A7
#else
#define TD_NOISE_PIN A7   // a floating analog pin
#endif
#endif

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
// useSoftware(dataPin, clockPin) before begin() sends the bits by hand on any two pins
// instead of hardware SPI (D11/D13) – plenty fast for a few chips.
class TPIC6B595Chain {
 public:
  TPIC6B595Chain(uint8_t chips, uint8_t latchPin, int8_t oePin, uint32_t spiHz = 1000000)
      : chips_(chips), latch_(latchPin), oe_(oePin), hz_(spiHz) {}

  void useSoftware(uint8_t dataPin, uint8_t clockPin) {
    data_ = dataPin;
    clk_ = clockPin;
  }

  void begin() {
    pinMode(latch_, OUTPUT);
    digitalWrite(latch_, LOW);
    if (data_ >= 0) {
      pinMode(data_, OUTPUT);
      pinMode(clk_, OUTPUT);
      digitalWrite(clk_, LOW);
    } else {
      SPI.begin();
    }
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
    if (data_ >= 0) {
      for (int c = chips_ - 1; c >= 0; c--) {
        uint8_t v = (uint8_t)(bits >> (8 * c));
        for (int8_t b = 7; b >= 0; b--) {          // MSB first, same order as the SPI path
          digitalWrite(data_, (v >> b) & 1 ? HIGH : LOW);
          delayMicroseconds(1);
          digitalWrite(clk_, HIGH);                // TPIC6B595 shifts on the rising edge
          delayMicroseconds(1);
          digitalWrite(clk_, LOW);
        }
      }
    } else {
      SPI.beginTransaction(SPISettings(hz_, MSBFIRST, SPI_MODE0));
      for (int c = chips_ - 1; c >= 0; c--) SPI.transfer((uint8_t)(bits >> (8 * c)));
      SPI.endTransaction();
    }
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
  int8_t data_ = -1, clk_ = -1;  // >= 0: software shifting on these pins
  uint32_t hz_;
  uint64_t last_ = ~0ULL;
  uint32_t lastAt_ = 0;
};

// ------------------------------------------------------------------ 7-segment drivers
// Both take one pattern per display position, left to right, in td::seg bit order
// (bit0 = a ... bit6 = g, bit7 = dp; see td_core/SevenSeg.h), plus a table mapping each
// position to the chip's digit number, because modules wire digits in odd orders.
// Bit-banged on any three/two pins, so they never share the lamp chain's SPI bus.

// MAX7219 / MAX7221 (the common red 8-digit "MAX7219 module"): DIN, CLK, CS/LOAD.
class Max7219 {
 public:
  Max7219(uint8_t din, uint8_t clk, uint8_t cs) : din_(din), clk_(clk), cs_(cs) {}

  void begin(uint8_t digits, uint8_t brightness) {
    pinMode(din_, OUTPUT);
    pinMode(clk_, OUTPUT);
    pinMode(cs_, OUTPUT);
    digitalWrite(cs_, HIGH);
    digitalWrite(clk_, LOW);
    digits_ = digits < 1 ? 1 : digits > 8 ? 8 : digits;
    bright_ = brightness > 15 ? 15 : brightness;
    configure();
  }

  // Re-sends the setup registers too, so a glitch (ESD, a long cable) can't leave the
  // chip in test mode or shut down for long. Cheap: 5 + digits register writes.
  void write(const uint8_t* pats, const uint8_t* map) {
    configure();
    uint8_t raw[8] = {};
    for (uint8_t i = 0; i < digits_; i++) raw[map[i] & 7] = seg::toMax7219(pats[i]);
    for (uint8_t d = 0; d < digits_; d++) reg(0x01 + d, raw[d]);
  }

  void setBrightness(uint8_t b) { bright_ = b > 15 ? 15 : b; reg(0x0A, bright_); }

 private:
  void configure() {
    reg(0x0F, 0);             // display test off
    reg(0x09, 0);             // no BCD decode: raw segments
    reg(0x0B, digits_ - 1);   // scan limit
    reg(0x0A, bright_);       // intensity 0..15
    reg(0x0C, 1);             // normal operation (not shutdown)
  }
  void reg(uint8_t addr, uint8_t data) {
    digitalWrite(cs_, LOW);
    shift(addr);
    shift(data);
    digitalWrite(cs_, HIGH);
  }
  void shift(uint8_t v) {
    for (int8_t b = 7; b >= 0; b--) {
      digitalWrite(din_, (v >> b) & 1 ? HIGH : LOW);
      digitalWrite(clk_, HIGH);
      digitalWrite(clk_, LOW);
    }
  }
  uint8_t din_, clk_, cs_;
  uint8_t digits_ = 8, bright_ = 8;
};

// TM1637 (the common 4- or 6-digit modules with CLK + DIO): open-drain style bus, the
// module has its own pull-ups. Brightness 0..7.
class Tm1637 {
 public:
  Tm1637(uint8_t clk, uint8_t dio) : clk_(clk), dio_(dio) {}

  void begin(uint8_t digits, uint8_t brightness) {
    digits_ = digits < 1 ? 1 : digits > 6 ? 6 : digits;
    bright_ = brightness > 7 ? 7 : brightness;
    pinMode(clk_, INPUT);
    pinMode(dio_, INPUT);
    digitalWrite(clk_, LOW);
    digitalWrite(dio_, LOW);
  }

  void write(const uint8_t* pats, const uint8_t* map) {
    uint8_t raw[6] = {};
    for (uint8_t i = 0; i < digits_; i++) raw[map[i] % 6] = pats[i];  // same bit order
    start(); byte(0x40); stop();                      // data command: auto-increment
    start(); byte(0xC0);                              // address 0
    for (uint8_t d = 0; d < 6; d++) byte(raw[d]);
    stop();
    start(); byte((uint8_t)(0x88 | bright_)); stop(); // display on + brightness
  }

  void setBrightness(uint8_t b) { bright_ = b > 7 ? 7 : b; }

 private:
  void low(uint8_t pin) { pinMode(pin, OUTPUT); }   // driven low (output latch is LOW)
  void release(uint8_t pin) { pinMode(pin, INPUT); } // pulled high by the module
  void bitDelay() { delayMicroseconds(5); }
  void start() { release(clk_); release(dio_); bitDelay(); low(dio_); bitDelay(); }
  void stop() { low(clk_); low(dio_); bitDelay(); release(clk_); bitDelay(); release(dio_); bitDelay(); }
  void byte(uint8_t v) {
    for (uint8_t b = 0; b < 8; b++) {
      low(clk_);
      if (v & (1 << b)) release(dio_); else low(dio_);
      bitDelay();
      release(clk_);
      bitDelay();
    }
    low(clk_); release(dio_); bitDelay();  // ack clock (the ack itself is not needed)
    release(clk_); bitDelay(); low(clk_);
  }
  uint8_t clk_, dio_;
  uint8_t digits_ = 6, bright_ = 4;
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
// Pass false when LED_BUILTIN (D13) is in use for something else, e.g. a shift-register clock.
class StatusLed {
 public:
  explicit StatusLed(bool enabled = true) : enabled_(enabled) {}
  void begin() { if (enabled_) pinMode(LED_BUILTIN, OUTPUT); }
  void update(uint32_t now, bool fault, bool hostLost) {
    if (!enabled_) return;
    bool on;
    if (fault) on = (now / 100) % 2;
    else if (hostLost) on = (now % 1000) < 100 || ((now % 1000) > 200 && (now % 1000) < 300);
    else on = (now / 500) % 2;
    digitalWrite(LED_BUILTIN, on ? HIGH : LOW);
  }

 private:
  bool enabled_;
};

// Seed for puzzle randomness: timing jitter + floating analog pin noise.
inline uint32_t entropySeed() {
  uint32_t s = micros();
  for (uint8_t i = 0; i < 8; i++) s = (s << 3) ^ (uint32_t)analogRead(TD_NOISE_PIN) ^ micros();
  return s;
}

}  // namespace td
