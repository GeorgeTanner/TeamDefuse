// Native runner for a module sketch.
//   ./simon_native <pty-link-path> [pins-file]
// Creates a pseudo-terminal, symlinks its device to <pty-link-path> (open it like
// /dev/ttyACM0), then runs setup()/loop(). The pins file is re-read every 20 ms:
// lines "0x20 FFFF" give the raw GPIO value (B<<8|A) of each MCP23017 (1 = HIGH).
#include <fcntl.h>
#include <signal.h>
#include <termios.h>
#include <time.h>
#include <unistd.h>

#include <chrono>
#include <map>

#include "Arduino.h"
#include "SPI.h"
#include "Wire.h"

void setup();
void loop();

static int g_master = -1;
static std::chrono::steady_clock::time_point g_t0 = std::chrono::steady_clock::now();
static std::map<uint8_t, uint16_t> g_mcp;

uint32_t millis() {
  return (uint32_t)std::chrono::duration_cast<std::chrono::milliseconds>(std::chrono::steady_clock::now() - g_t0).count();
}
uint32_t micros() {
  return (uint32_t)std::chrono::duration_cast<std::chrono::microseconds>(std::chrono::steady_clock::now() - g_t0).count();
}
void delayMicroseconds(unsigned) {}
void pinMode(uint8_t, uint8_t) {}
void digitalWrite(uint8_t, uint8_t) {}
int digitalRead(uint8_t) { return HIGH; }   // no key held
void analogWrite(uint8_t, int) {}
int analogRead(uint8_t) { return rand() & 1023; }

MockSerial Serial;
int MockSerial::available() { return 1; }
int MockSerial::read() {
  unsigned char c;
  return ::read(g_master, &c, 1) == 1 ? c : -1;
}
size_t MockSerial::write(const uint8_t* p, size_t n) { return (size_t)::write(g_master, p, n); }
MockSerial::operator bool() const { return g_master >= 0; }

TwoWire Wire;
static uint8_t g_addr, g_reg;
static bool g_haveReg;
static uint8_t g_rx[2];
static size_t g_rxn, g_rxi;
void mock_mcp_add(uint8_t a) { g_mcp.emplace(a, 0xFFFF); }
void mock_mcp_set(uint8_t a, uint16_t v) { g_mcp[a] = v; }
void TwoWire::beginTransmission(uint8_t a) { g_addr = a; g_haveReg = false; }
size_t TwoWire::write(uint8_t b) {
  if (!g_haveReg) { g_reg = b; g_haveReg = true; }
  return 1;
}
uint8_t TwoWire::endTransmission(bool) { return g_mcp.count(g_addr) ? 0 : 2; }
size_t TwoWire::requestFrom(uint8_t a, size_t n) {
  auto it = g_mcp.find(a);
  if (it == g_mcp.end() || n > 2) return 0;
  g_rx[0] = it->second & 0xFF;
  g_rx[1] = it->second >> 8;
  g_rxn = n;
  g_rxi = 0;
  return n;
}
int TwoWire::read() { return g_rxi < g_rxn ? g_rx[g_rxi++] : -1; }

SPIClass SPI;
uint8_t SPIClass::transfer(uint8_t b) { return b; }

static void load_pins(const char* path) {
  FILE* f = fopen(path, "r");
  if (!f) return;
  unsigned a, v;
  while (fscanf(f, "%x %x", &a, &v) == 2) g_mcp[(uint8_t)a] = (uint16_t)v;
  fclose(f);
}

static volatile bool g_run = true;
static void on_signal(int) { g_run = false; }

int main(int argc, char** argv) {
  if (argc < 2) {
    fprintf(stderr, "usage: %s <pty-link-path> [pins-file]\n", argv[0]);
    return 2;
  }
  g_master = posix_openpt(O_RDWR | O_NOCTTY);
  grantpt(g_master);
  unlockpt(g_master);
  const char* slave = ptsname(g_master);
  int sfd = open(slave, O_RDWR | O_NOCTTY);  // keep the slave configured raw
  struct termios t;
  tcgetattr(sfd, &t);
  cfmakeraw(&t);
  tcsetattr(sfd, TCSANOW, &t);
  fcntl(g_master, F_SETFL, O_NONBLOCK);
  unlink(argv[1]);
  if (symlink(slave, argv[1]) != 0) { perror("symlink"); return 1; }
  const char* pins = argc > 2 ? argv[2] : nullptr;
  for (uint8_t a = 0x20; a <= 0x22; a++) mock_mcp_add(a);
  if (pins) load_pins(pins);
  signal(SIGTERM, on_signal);
  signal(SIGINT, on_signal);
  printf("%s\n", slave);
  fflush(stdout);
  setup();
  uint32_t nextPins = 0;
  while (g_run) {
    if (pins && millis() >= nextPins) { load_pins(pins); nextPins = millis() + 20; }
    loop();
    usleep(1000);
  }
  unlink(argv[1]);
  close(sfd);
  return 0;
}
