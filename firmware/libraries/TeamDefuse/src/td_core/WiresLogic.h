// Cut-the-wire finale logic. Plain C++.
//
// Up to 48 wire channels; `populated` marks the ones actually fitted (unused channels are
// ignored). Input is the debounced "cut" mask: each wire pulls its input to GND, so
// intact = LOW, cut = HIGH (pull-up).
//
// Rule: a list of wires that must be cut, optionally in order.
//   * cutting a wire not on the list           -> STRIKE:WRONG_WIRE:n (once per wire)
//   * cutting a listed wire before its turn    -> STRIKE:WRONG_ORDER:n, but it still counts
//     (a cut wire can't be uncut, so the puzzle must stay solvable)
//   * all listed wires cut                     -> SOLVED
// Cuts are latched while enabled: a wire that touches again is still cut.
//
// While NOT enabled (standby / before the finale): any cut wire is a FAULT so the
// facilitator sees an un-reset board, and nothing is latched (re-clamping a segment clears
// it). On ENABLE, wires already cut are judged immediately, without order strikes.
#pragma once
#include "Core.h"

namespace td {

class WiresLogic {
 public:
  static const uint8_t MAX_WIRES = 48;

  void configure(uint64_t populated) { populated_ = populated & lowMask(MAX_WIRES); }

  // Returns false if the rule names a wire that isn't fitted or repeats one.
  bool setRule(const uint8_t* wires, uint8_t len, bool ordered) {
    if (len > MAX_WIRES) return false;
    uint64_t seen = 0;
    for (uint8_t i = 0; i < len; i++) {
      if (wires[i] >= MAX_WIRES || !(populated_ & bit64(wires[i])) || (seen & bit64(wires[i]))) return false;
      seen |= bit64(wires[i]);
      rule_[i] = wires[i];
    }
    len_ = len;
    ordered_ = ordered;
    return true;
  }

  void arm(uint64_t cut) {
    enabled_ = solved_ = false;
    done_ = struck_ = latched_ = 0;
    events_.clear();
    fault_ = (cut & populated_) != 0;  // caller syncs STATE from fault() after arm()
  }

  void enable(uint64_t cut, uint32_t now) {
    if (enabled_) return;
    enabled_ = true;
    if (fault_) {
      fault_ = false;
      events_.push(Ev::Fault, 0);
    }
    uint64_t newly = cut & populated_ & ~latched_;
    if (newly) process(newly, true);
    (void)now;
  }

  void disable() { enabled_ = false; }

  void update(uint64_t cut, uint32_t /*now*/) {
    cut &= populated_;
    if (!enabled_) {
      bool f = cut != 0;
      if (f != fault_) {
        fault_ = f;
        events_.push(Ev::Fault, f ? 1 : 0);
      }
      return;
    }
    uint64_t newly = cut & ~latched_;
    if (newly) process(newly, false);
  }

  void forceSolve() {
    if (solved_) return;
    done_ = lowMask(len_);
    events_.push(Ev::Progress, len_, len_);
    solved_ = true;
    events_.push(Ev::Solved);
  }

  EventQueue<32>& events() { return events_; }
  bool fault() const { return fault_; }
  bool solved() const { return solved_; }
  uint8_t cutCount() const { return (uint8_t)popcount64(done_); }
  uint8_t ruleLength() const { return len_; }
  uint64_t populated() const { return populated_; }

 private:
  void process(uint64_t mask, bool early) {
    latched_ |= mask;
    for (uint8_t w = 0; w < MAX_WIRES; w++) {
      if (!(mask & bit64(w))) continue;
      if (!early) events_.push(Ev::Cut, w);
      judge(w, early);
    }
  }

  void judge(uint8_t w, bool early) {
    int pos = -1;
    for (uint8_t i = 0; i < len_; i++)
      if (rule_[i] == w) pos = i;
    if (pos < 0) {
      if (!(struck_ & bit64(w))) {
        struck_ |= bit64(w);
        events_.push(Ev::Strike, WrongWire, w);
      }
      return;
    }
    if (done_ & bit64(pos)) return;
    if (ordered_ && !early && pos != firstOpen()) events_.push(Ev::Strike, WrongOrder, w);
    done_ |= bit64(pos);
    events_.push(Ev::Progress, cutCount(), len_);
    if (cutCount() == len_ && !solved_) {
      solved_ = true;
      events_.push(Ev::Solved);
    }
  }

  int firstOpen() const {
    for (uint8_t i = 0; i < len_; i++)
      if (!(done_ & bit64(i))) return i;
    return -1;
  }

  uint64_t populated_ = 0, latched_ = 0, done_ = 0, struck_ = 0;
  uint8_t rule_[MAX_WIRES] = {};
  uint8_t len_ = 0;
  bool ordered_ = false, enabled_ = false, solved_ = false, fault_ = false;
  EventQueue<32> events_;
};

}  // namespace td
