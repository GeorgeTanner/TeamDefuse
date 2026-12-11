// Radio keypad – board configuration (Raspberry Pi Pico, arduino-pico core).
#pragma once
#include <stdint.h>

#define MODULE_ID  "NUMPAD"      // must match radio.numpad_module in config/default.toml
#define FW_VERSION "1.0"
#define TD_USE_WDT 1             // RP2040 hardware watchdog, 2 s

// ------------------------------------------------------------------------- 3x4 keypad
// Rows are driven LOW one at a time; columns are read with pull-ups. A common membrane
// keypad's 7 pins, left to right, are R1 R2 R3 R4 C1 C2 C3.
const uint8_t ROW_PINS[4] = {2, 3, 4, 5};    // GP2..GP5
const uint8_t COL_PINS[3] = {6, 7, 8};       // GP6..GP8

// KEYMAP[row * 3 + col]. 'D' = DELETE (hold to clear), 'E' = ENTER.
// On a phone-style keypad the bottom row is  *  0  #  ->  DELETE 0 ENTER.
// CMD:DEBUG:1 logs every key; if they come out wrong, change this (or swap pins).
const char KEYMAP[12] = {
    '1', '2', '3',
    '4', '5', '6',
    '7', '8', '9',
    'D', '0', 'E',
};

const uint16_t DEBOUNCE_MS = 20;
const uint16_t HOLD_CLEAR_MS = 800;   // hold DELETE this long to clear the whole code
