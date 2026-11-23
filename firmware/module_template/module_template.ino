// TeamDefuse – module board template (Arduino Nano R4 / Teensy 4.1).
// Implements the Uno Q line protocol (see teamdefuse/protocol.py). Copy this sketch per
// module, set MODULE_ID, and fill in the four puzzle hooks at the bottom.
//
// Contract with the Uno Q:
//   * announce "ID:<NAME>:<fw>" at boot and whenever "WHO" arrives
//   * send "HB" at least once per second (the Q marks you offline after 4 s of silence)
//   * only accept player input while ENABLED
//   * report "PROG:n:total", "SOLVED", "STRIKE[:reason]"
//   * after RESET/ARM: lamps off, puzzle re-randomised/cleared, wait for ENABLE
//   * if the Q's own HB stops for 5 s, go to a safe state (lamps steady, no strikes)

#define MODULE_ID  "LIGHTBOARD"     // SIMON | LIGHTBOARD | WIRES | RADIO
#define FW_VERSION "0.1"

const uint32_t HB_INTERVAL_MS = 500;
const uint32_t Q_TIMEOUT_MS   = 5000;

enum State { IDLE, ARMED, ACTIVE, SOLVED };
State state = IDLE;
bool enabled = false;
uint32_t lastHbSent = 0, lastQSeen = 0;
char line[64];
uint8_t lineLen = 0;

void send(const char *s) { Serial.println(s); }

void sendState() {
  static const char *names[] = {"IDLE", "ARMED", "ACTIVE", "SOLVED"};
  Serial.print("STATE:");
  Serial.println(names[state]);
}

void announce() {
  Serial.print("ID:" MODULE_ID ":" FW_VERSION "\n");
}

// ---------------------------------------------------------------- puzzle hooks
void puzzleReset() { /* lamps off, clear progress, randomise */ }
void puzzleCommand(const char *name, const char *arg) {
  // e.g. Simon: name="START", arg="FULL"/"SHORT".  "EJECT": fire cartridge solenoid.
  // "SOLVE": facilitator forced a solve – show the solved animation.
  if (strcmp(name, "SOLVE") == 0) { state = SOLVED; sendState(); }
}
void puzzleUpdate(uint32_t now) {
  // Poll inputs here (only act on them if enabled && state == ACTIVE).
  // On progress:  Serial.print("PROG:"); Serial.print(n); Serial.print(':'); Serial.println(total);
  // On error:     send("STRIKE:WRONG");
  // On success:   state = SOLVED; send("SOLVED");
}
void puzzleSafe() { /* Q went silent: hold lamps in a neutral state */ }

// ---------------------------------------------------------------- protocol
void handleLine(char *s) {
  lastQSeen = millis();
  char *kind = strtok(s, ":");
  if (!kind) return;
  char *a0 = strtok(NULL, ":");
  char *a1 = strtok(NULL, ":");

  if      (!strcmp(kind, "WHO"))     announce();
  else if (!strcmp(kind, "HB"))      { /* Q alive */ }
  else if (!strcmp(kind, "RESET") || !strcmp(kind, "ARM")) {
    enabled = false; state = ARMED; puzzleReset(); sendState();
  }
  else if (!strcmp(kind, "ENABLE"))  { enabled = true; if (state != SOLVED) state = ACTIVE; sendState(); }
  else if (!strcmp(kind, "DISABLE")) { enabled = false; if (state == ACTIVE) state = ARMED; sendState(); }
  else if (!strcmp(kind, "DIFF"))    { /* atoi(a0) */ }
  else if (!strcmp(kind, "CMD") && a0) puzzleCommand(a0, a1 ? a1 : "");
}

void setup() {
  Serial.begin(115200);
  uint32_t t0 = millis();
  while (!Serial && millis() - t0 < 2000) {}
  puzzleReset();
  announce();
}

void loop() {
  uint32_t now = millis();
  while (Serial.available()) {
    char c = Serial.read();
    if (c == '\n' || c == '\r') {
      if (lineLen) { line[lineLen] = 0; handleLine(line); lineLen = 0; }
    } else if (lineLen < sizeof(line) - 1) {
      line[lineLen++] = c;
    } else {
      lineLen = 0;                         // overlong garbage: drop it
    }
  }
  if (now - lastHbSent >= HB_INTERVAL_MS) { lastHbSent = now; send("HB"); }
  if (lastQSeen && now - lastQSeen > Q_TIMEOUT_MS) puzzleSafe();
  puzzleUpdate(now);
}
