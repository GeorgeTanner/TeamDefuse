#pragma once
#include "Arduino.h"
// Models MCP23017s: any address registered via mock_mcp_add() answers.
class TwoWire {
 public:
  void begin() {}
  void setClock(uint32_t) {}
  void beginTransmission(uint8_t addr);
  size_t write(uint8_t b);
  uint8_t endTransmission(bool stop = true);
  size_t requestFrom(uint8_t addr, size_t n);
  int read();
};
extern TwoWire Wire;
void mock_mcp_add(uint8_t addr);
void mock_mcp_set(uint8_t addr, uint16_t pins);
