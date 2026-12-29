// TeamDefuse link: the module side of the Uno Q line protocol (teamdefuse/protocol.py).
// Plain C++: the serial port is reached through the small LinkIO interface, so the whole
// protocol is unit-tested on a laptop.
//
// Board -> Q : ID:<NAME>:<fw>  HB  STATE:<IDLE|ARMED|ACTIVE|SOLVED|FAULT>  PROG:n:total
//              SOLVED  STRIKE:<reason>[:n]  EVT:<name>[:n]  LOG:<text>
// Q -> board : WHO HB RESET ARM ENABLE DISABLE DIFF:n CMD:<name>[:arg]
#pragma once
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

namespace td {

// ------------------------------------------------------------------------ line parser
class LineParser {
 public:
  static const uint8_t MAX = 64;
  static const uint8_t MAX_ARGS = 3;

  // Feed one character. Returns true when a complete, valid line is ready; its fields
  // stay valid until the next feed(). Over-long or non-printable lines are discarded.
  bool feed(char c) {
    if (c == '\n' || c == '\r') {
      bool ok = len_ > 0 && !overflow_ && !bad_;
      if (ok) {
        buf_[len_] = 0;
        split();
      }
      len_ = 0;
      overflow_ = bad_ = false;
      return ok;
    }
    if (overflow_) return false;
    if (len_ >= MAX - 1) {
      overflow_ = true;
      return false;
    }
    if (c < 32 || c > 126) bad_ = true;
    buf_[len_++] = c;
    return false;
  }

  const char* kind() const { return kind_; }
  const char* arg(uint8_t i) const { return i < nargs_ ? args_[i] : ""; }
  uint8_t nargs() const { return nargs_; }
  bool is(const char* k) const { return strcmp(kind_, k) == 0; }

 private:
  void split() {
    nargs_ = 0;
    kind_ = buf_;
    for (char* p = buf_; *p; p++) {
      if (*p == ':') {
        *p = 0;
        if (nargs_ < MAX_ARGS) args_[nargs_++] = p + 1;
      }
    }
    for (char* p = buf_; *p; p++)
      if (*p >= 'a' && *p <= 'z') *p -= 32;  // kind is case-insensitive
  }

  char buf_[MAX];
  uint8_t len_ = 0;
  bool overflow_ = false, bad_ = false;
  const char* kind_ = "";
  const char* args_[MAX_ARGS] = {};
  uint8_t nargs_ = 0;
};

// ------------------------------------------------------------------------------- link
struct LinkIO {
  virtual int read() = 0;               // -1 when nothing to read
  virtual int availableForWrite() = 0;  // 0 = host not listening: lines are dropped
  virtual void write(const char* s, size_t n) = 0;
  virtual ~LinkIO() {}
};

enum class ModState : uint8_t { Idle, Armed, Active, Solved };

class LinkHandler {
 public:
  virtual void onArm() {}  // ARM or RESET: back to a known, idle game state
  virtual void onEnable() {}
  virtual void onDisable() {}
  virtual void onDifficulty(int) {}
  virtual void onCommand(const char* /*name*/, const char* /*arg*/) {}
  virtual void onHostLost() {}  // no line from the Q for HOST_TIMEOUT_MS
  virtual void onHostBack() {}
  virtual ~LinkHandler() {}
};

class Link {
 public:
  static const uint32_t HB_MS = 500;
  static const uint32_t HOST_TIMEOUT_MS = 5000;

  Link(const char* id, const char* fw) : id_(id), fw_(fw) {}

  void begin(LinkIO& io, LinkHandler& h, uint32_t now) {
    io_ = &io;
    h_ = &h;
    lastHb_ = now;
    announce();
    sendState();
  }

  void poll(uint32_t now) {
    int c, budget = 256;  // bounded so a flood of input can't starve the puzzle
    while (budget-- > 0 && (c = io_->read()) >= 0)
      if (parser_.feed((char)c)) handle(now);
    if ((uint32_t)(now - lastHb_) >= HB_MS) {
      lastHb_ = now;
      send("HB");
    }
    if (hostSeen_ && !hostLost_ && (uint32_t)(now - lastRx_) > HOST_TIMEOUT_MS) {
      hostLost_ = true;
      h_->onHostLost();
    }
  }

  // ---- state ------------------------------------------------------------------------
  bool enabled() const { return enabled_; }
  ModState state() const { return state_; }
  int difficulty() const { return diff_; }
  bool hostLost() const { return hostLost_; }
  bool fault() const { return fault_; }

  void setFault(bool f) {
    if (f == fault_) return;
    fault_ = f;
    sendState();
  }

  // Re-open a solved module for another run (Simon's repeat).
  void restart() {
    if (state_ == ModState::Solved && enabled_) {
      state_ = ModState::Active;
      sendState();
    }
  }

  // ---- reports ----------------------------------------------------------------------
  void solved() {
    state_ = ModState::Solved;
    send("SOLVED");
    sendState();
  }
  void progress(int n, int total) {
    snprintf(out_, sizeof out_, "PROG:%d:%d", n, total);
    send(out_);
  }
  void strike(const char* reason, int n = -1) {
    if (n >= 0) snprintf(out_, sizeof out_, "STRIKE:%s:%d", reason, n);
    else snprintf(out_, sizeof out_, "STRIKE:%s", reason);
    send(out_);
  }
  void event(const char* name, int n = -1) {
    if (n >= 0) snprintf(out_, sizeof out_, "EVT:%s:%d", name, n);
    else snprintf(out_, sizeof out_, "EVT:%s", name);
    send(out_);
  }
  // LAMPS:<14 hex digits>: a 56-bit lamp pattern, bit i = lamp i (Lightboard: row * 8 + col)
  void lamps(uint64_t bits) {
    snprintf(out_, sizeof out_, "LAMPS:%06lX%08lX", (unsigned long)((bits >> 32) & 0xFFFFFFUL),
             (unsigned long)(bits & 0xFFFFFFFFUL));
    send(out_);
  }
  void log(const char* text) {
    snprintf(out_, sizeof out_, "LOG:%s", text);
    send(out_);
  }
  void sendState() {
    static const char* names[] = {"IDLE", "ARMED", "ACTIVE", "SOLVED"};
    const char* s = (fault_ && state_ != ModState::Active) ? "FAULT" : names[(int)state_];
    snprintf(out_, sizeof out_, "STATE:%s", s);
    send(out_);
  }

  // Writes one line; dropped (never blocks) if the host isn't reading.
  void send(const char* s) {
    size_t n = strlen(s);
    if (!io_ || io_->availableForWrite() < (int)n + 1) {
      dropped_++;
      return;
    }
    io_->write(s, n);
    io_->write("\n", 1);
  }

  uint32_t dropped() const { return dropped_; }

 private:
  void announce() {
    snprintf(out_, sizeof out_, "ID:%s:%s", id_, fw_);
    send(out_);
  }

  void handle(uint32_t now) {
    lastRx_ = now;
    hostSeen_ = true;
    if (hostLost_) {
      hostLost_ = false;
      h_->onHostBack();
    }
    const LineParser& p = parser_;
    if (p.is("WHO")) {
      announce();
    } else if (p.is("HB")) {
      // host alive
    } else if (p.is("ARM") || p.is("RESET")) {
      enabled_ = false;
      state_ = ModState::Armed;
      h_->onArm();
      sendState();
    } else if (p.is("ENABLE")) {
      enabled_ = true;
      if (state_ != ModState::Solved) state_ = ModState::Active;
      sendState();
      h_->onEnable();  // after STATE:ACTIVE so the Q accepts what it reports
    } else if (p.is("DISABLE")) {
      enabled_ = false;
      if (state_ == ModState::Active) state_ = ModState::Armed;
      h_->onDisable();
      sendState();
    } else if (p.is("DIFF")) {
      int d = atoi(p.arg(0));
      if (d > 0) {
        diff_ = d;
        h_->onDifficulty(d);
      }
    } else if (p.is("CMD")) {
      h_->onCommand(p.arg(0), p.arg(1));
    }
  }

  const char* id_;
  const char* fw_;
  LinkIO* io_ = nullptr;
  LinkHandler* h_ = nullptr;
  LineParser parser_;
  char out_[72];
  ModState state_ = ModState::Idle;
  bool enabled_ = false, fault_ = false;
  bool hostSeen_ = false, hostLost_ = false;
  int diff_ = 2;
  uint32_t lastHb_ = 0, lastRx_ = 0, dropped_ = 0;
};

}  // namespace td
