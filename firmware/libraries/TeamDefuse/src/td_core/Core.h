// TeamDefuse core utilities: events, debouncing, RNG, bit helpers.
// Plain C++ (no Arduino headers) so it compiles and is unit-tested on a laptop.
#pragma once
#include <stdint.h>
#include <string.h>

namespace td {

inline uint64_t bit64(uint8_t i) { return 1ULL << i; }
inline int popcount64(uint64_t v) { return __builtin_popcountll(v); }
inline uint64_t lowMask(uint8_t n) { return n >= 64 ? ~0ULL : (1ULL << n) - 1; }

// ------------------------------------------------------------------------------ events
// Puzzle logic never talks to the serial link directly: it queues events and the sketch
// forwards them (PROG / STRIKE / SOLVED / EVT / STATE:FAULT).
enum class Ev : uint8_t { Progress, Strike, Solved, Cut, Fault, Probe, ProbeDone };

enum StrikeReason : int16_t { WrongButton = 1, WrongWire = 2, WrongOrder = 3 };

inline const char* strikeName(int16_t r) {
  switch (r) {
    case WrongButton: return "WRONG_BUTTON";
    case WrongWire:   return "WRONG_WIRE";
    case WrongOrder:  return "WRONG_ORDER";
    default:          return "ERROR";
  }
}

struct Event {
  Ev type;
  int16_t a;
  int16_t b;
};

template <uint8_t N = 16>
class EventQueue {
 public:
  bool push(Ev t, int16_t a = 0, int16_t b = 0) {
    if (count_ >= N) return false;  // full: drop (progress repeats anyway)
    buf_[(head_ + count_) % N] = Event{t, a, b};
    count_++;
    return true;
  }
  bool pop(Event& e) {
    if (!count_) return false;
    e = buf_[head_];
    head_ = (head_ + 1) % N;
    count_--;
    return true;
  }
  uint8_t size() const { return count_; }
  void clear() { head_ = count_ = 0; }

 private:
  Event buf_[N];
  uint8_t head_ = 0, count_ = 0;
};

// --------------------------------------------------------------------------- debounce
// Debounces up to 64 inputs at once. A bit's stable state changes only after its raw
// value has been unchanged for `ms`. update() returns the bits that changed.
template <uint8_t N>
class Debouncer {
 public:
  explicit Debouncer(uint16_t ms = 20) : ms_(ms) {}

  void reset(uint64_t state, uint32_t now) {
    stable_ = raw_ = state & lowMask(N);
    for (uint8_t i = 0; i < N; i++) t_[i] = now;
  }

  uint64_t update(uint64_t raw, uint32_t now) {
    raw &= lowMask(N);
    uint64_t moved = raw ^ raw_;
    for (uint8_t i = 0; moved && i < N; i++)
      if (moved & bit64(i)) t_[i] = now;
    raw_ = raw;
    uint64_t diff = raw ^ stable_, out = 0;
    for (uint8_t i = 0; diff && i < N; i++)
      if ((diff & bit64(i)) && (uint32_t)(now - t_[i]) >= ms_) out |= bit64(i);
    stable_ ^= out;
    return out;
  }

  uint64_t stable() const { return stable_; }

 private:
  uint16_t ms_;
  uint64_t stable_ = 0, raw_ = 0;
  uint32_t t_[N] = {};
};

// -------------------------------------------------------------------------------- rng
class Rng {
 public:
  explicit Rng(uint32_t seed = 1) { this->seed(seed); }
  void seed(uint32_t s) { s_ = s ? s : 0x9E3779B9u; }
  uint32_t next() {  // xorshift32
    s_ ^= s_ << 13;
    s_ ^= s_ >> 17;
    s_ ^= s_ << 5;
    return s_;
  }
  uint32_t below(uint32_t n) { return n ? next() % n : 0; }

 private:
  uint32_t s_;
};

}  // namespace td
