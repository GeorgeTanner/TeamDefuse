// Matrix keypad logic for the radio keypad (Raspberry Pi Pico). Plain C++, unit-tested.
//
// Feed it the set of keys held down at each scan (bit i = key i). It debounces them and
// queues one character per press, as given in the keymap. The delete key also queues
// CLEAR once it has been held for holdMs (it has already queued one DELETE by then).
#pragma once
#include <stdint.h>

namespace td {

class KeypadLogic {
 public:
  static const uint8_t MAX_KEYS = 16;
  static const char DELETE = 'D';
  static const char ENTER = 'E';
  static const char CLEAR = 'C';

  // keymap: one character per key ('0'..'9', DELETE, ENTER; anything else is ignored).
  KeypadLogic(const char* keymap, uint8_t keys, uint16_t debounceMs = 20, uint16_t holdMs = 800)
      : map_(keymap), keys_(keys > MAX_KEYS ? MAX_KEYS : keys), debounce_(debounceMs), hold_(holdMs) {}

  void update(uint16_t raw, uint32_t now) {
    for (uint8_t i = 0; i < keys_; i++) {
      bool r = (raw >> i) & 1;
      if (r != (bool)((raw_ >> i) & 1)) t_[i] = now;
      bool s = (stable_ >> i) & 1;
      if (r != s && (uint32_t)(now - t_[i]) >= debounce_) {
        stable_ ^= (uint16_t)(1u << i);
        if (r) {
          pressedAt_[i] = now;
          held_ &= (uint16_t)~(1u << i);
          push(map_[i]);
        }
      }
      if (s && r && map_[i] == DELETE && !((held_ >> i) & 1) &&
          (uint32_t)(now - pressedAt_[i]) >= hold_) {
        held_ |= (uint16_t)(1u << i);
        push(CLEAR);
      }
    }
    raw_ = raw;
  }

  // Next queued key, or 0 when there is none.
  char pop() {
    if (n_ == 0) return 0;
    char c = q_[head_];
    head_ = (uint8_t)((head_ + 1) % Q);
    n_--;
    return c;
  }

  uint16_t stable() const { return stable_; }

  // The protocol word for a key: "0".."9", "DEL", "ENT", "CLR" (nullptr = not a key).
  static const char* word(char c, char* buf2) {
    if (c >= '0' && c <= '9') {
      buf2[0] = c;
      buf2[1] = 0;
      return buf2;
    }
    if (c == DELETE) return "DEL";
    if (c == ENTER) return "ENT";
    if (c == CLEAR) return "CLR";
    return nullptr;
  }

 private:
  static const uint8_t Q = 16;
  void push(char c) {
    if (n_ < Q) {
      q_[(head_ + n_) % Q] = c;
      n_++;
    }
  }

  const char* map_;
  uint8_t keys_;
  uint16_t debounce_, hold_;
  uint16_t raw_ = 0, stable_ = 0, held_ = 0;
  uint32_t t_[MAX_KEYS] = {}, pressedAt_[MAX_KEYS] = {};
  char q_[Q] = {};
  uint8_t head_ = 0, n_ = 0;
};

}  // namespace td
