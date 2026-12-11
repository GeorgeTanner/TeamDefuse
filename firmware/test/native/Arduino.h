// Minimal Arduino API mock so module sketches compile and run on a laptop (Linux/macOS).
// Serial = a pseudo-terminal (the Python Uno Q code can open it like a real board).
// MCP23017 input pins are injected from a text file (TD_PINS_FILE), see mock.cpp.
#pragma once
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <stddef.h>

#define HIGH 1
#define LOW 0
#define INPUT 0
#define OUTPUT 1
#define INPUT_PULLUP 2
#define LED_BUILTIN 13
#define A7 21

uint32_t millis();
uint32_t micros();
void delayMicroseconds(unsigned);
void pinMode(uint8_t, uint8_t);
void digitalWrite(uint8_t, uint8_t);
int digitalRead(uint8_t);
void analogWrite(uint8_t, int);
int analogRead(uint8_t);

class MockSerial {
 public:
  void begin(unsigned long) {}
  int available();
  int read();
  size_t write(const uint8_t* p, size_t n);
  explicit operator bool() const;
};
extern MockSerial Serial;
