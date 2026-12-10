// Seven-segment text: font + what to show (plain C++, unit-tested on a laptop).
//
// The Uno Q decides what the display says (the radio passcode as it's typed, "Err",
// "OPEn"...) and sends it as CMD:SEG:<text> (steady) or CMD:SEGBLINK:<text> (blinking).
// This turns that text into one segment pattern per digit.
//
// Segment bits (the TM1637 / "gfedcba" order): bit0 = a (top), 1 = b (top right),
// 2 = c (bottom right), 3 = d (bottom), 4 = e (bottom left), 5 = f (top left),
// 6 = g (middle), 7 = decimal point. Drivers convert to their own order.
#pragma once
#include <stdint.h>
#include <string.h>

namespace td {

namespace seg {
const uint8_t A = 1, B = 2, C = 4, D = 8, E = 16, F = 32, G = 64, DP = 128;

// Best-effort glyphs. Digits and '-' are exact; letters are the usual 7-seg shapes
// (some look alike: 5/S, 0/O, 1/I, 2/Z, 8/B), lowercase gives the small forms where
// they exist (o, n, r, u, c, h, b, d).
inline uint8_t glyph(char ch) {
  switch (ch) {
    case '0': return A | B | C | D | E | F;
    case '1': return B | C;
    case '2': return A | B | D | E | G;
    case '3': return A | B | C | D | G;
    case '4': return B | C | F | G;
    case '5': return A | C | D | F | G;
    case '6': return A | C | D | E | F | G;
    case '7': return A | B | C;
    case '8': return A | B | C | D | E | F | G;
    case '9': return A | B | C | D | F | G;
    case '-': return G;
    case '_': return D;
    case '=': return D | G;
    case '\'': return F;
    case 'A': case 'a': return A | B | C | E | F | G;
    case 'b': case 'B': return C | D | E | F | G;
    case 'C': return A | D | E | F;
    case 'c': return D | E | G;
    case 'd': case 'D': return B | C | D | E | G;
    case 'E': case 'e': return A | D | E | F | G;
    case 'F': case 'f': return A | E | F | G;
    case 'G': case 'g': return A | C | D | E | F;
    case 'H': return B | C | E | F | G;
    case 'h': return C | E | F | G;
    case 'I': case 'i': return E | F;
    case 'J': case 'j': return B | C | D | E;
    case 'L': case 'l': return D | E | F;
    case 'n': case 'N': return C | E | G;
    case 'O': return A | B | C | D | E | F;
    case 'o': return C | D | E | G;
    case 'P': case 'p': return A | B | E | F | G;
    case 'q': case 'Q': return A | B | C | F | G;
    case 'r': case 'R': return E | G;
    case 'S': case 's': return A | C | D | F | G;
    case 't': case 'T': return D | E | F | G;
    case 'U': return B | C | D | E | F;
    case 'u': case 'v': case 'V': return C | D | E;
    case 'y': case 'Y': return B | C | D | F | G;
    default: return 0;  // space and anything unknown = blank
  }
}
// td::seg order (a = bit0 ... g = bit6, dp = bit7) -> MAX7219 no-decode order (DP A B C D E F G).
inline uint8_t toMax7219(uint8_t p) {
  uint8_t o = p & DP;
  for (uint8_t s = 0; s < 7; s++)
    if (p & (1 << s)) o |= (uint8_t)(0x40 >> s);
  return o;
}
}  // namespace seg

// What the display shows: up to MAX_DIGITS characters, steady or blinking.
class SegText {
 public:
  static const uint8_t MAX_DIGITS = 8;
  static const uint16_t BLINK_MS = 250;   // on 250 ms, off 250 ms

  // digits: how many the display has; rightAlign: short text sits at the right end
  // (like a calculator / safe) or at the left.
  explicit SegText(uint8_t digits = 8, bool rightAlign = true)
      : digits_(digits > MAX_DIGITS ? MAX_DIGITS : digits), right_(rightAlign) {}

  // A '.' after a character lights that digit's decimal point instead of using a digit.
  void set(const char* text, bool blink, uint32_t now) {
    uint8_t pats[MAX_DIGITS];
    uint8_t n = 0;
    for (const char* p = text ? text : ""; *p && n < MAX_DIGITS; p++) {
      if (*p == '.' && n > 0) { pats[n - 1] |= seg::DP; continue; }
      pats[n++] = seg::glyph(*p);
    }
    if (n > digits_) n = digits_;
    memset(pat_, 0, sizeof pat_);
    uint8_t first = right_ ? (uint8_t)(digits_ - n) : 0;
    for (uint8_t i = 0; i < n; i++) pat_[first + i] = pats[i];
    blink_ = blink;
    since_ = now;
    changed_ = true;
  }
  void clear(uint32_t now) { set("", false, now); }

  // Pattern for each digit, left to right, as it should look at time `now`.
  // Returns true when the picture differs from the last call (so the driver can skip
  // redundant writes).
  bool frame(uint32_t now, uint8_t* out) {
    bool on = !blink_ || ((now - since_) / BLINK_MS) % 2 == 0;
    bool diff = changed_ || on != lastOn_;
    for (uint8_t i = 0; i < digits_; i++) out[i] = on ? pat_[i] : 0;
    changed_ = false;
    lastOn_ = on;
    return diff;
  }

  uint8_t digits() const { return digits_; }
  bool blinking() const { return blink_; }
  uint8_t pattern(uint8_t i) const { return i < digits_ ? pat_[i] : 0; }

 private:
  uint8_t digits_;
  bool right_;
  uint8_t pat_[MAX_DIGITS] = {};
  bool blink_ = false;
  uint32_t since_ = 0;
  bool changed_ = true;
  bool lastOn_ = true;
};

}  // namespace td
