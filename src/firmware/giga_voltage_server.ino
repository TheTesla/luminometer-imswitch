/*
 * PDF10A2 voltage server — Arduino Giga R1 WiFi (STM32H747), v4
 *
 * SPDX-FileCopyrightText: 2026 Stefan Helmert <stefan.helmert@htw-dresden.de>
 * SPDX-License-Identifier: GPL-3.0-or-later
 *
 * This program is free software: you can redistribute it and/or modify
 * it under the terms of the GNU General Public License as published by
 * the Free Software Foundation, either version 3 of the License, or
 * (at your option) any later version.
 *
 * Signal chain:
 *   PDF10A2 (BNC, 0-10 V, Hi-Z only!)
 *     -> Op-amp voltage follower (impedance buffer)
 *     -> Voltage divider 3:1 down to 0-3.3 V
 *     -> A0
 *
 * Data acquisition:
 *   - ADC: 16 bit, 1000 S/s
 *   - digital low-pass stage: block average over 20 raw samples
 *     (boxcar filter, -3 dB at ~22 Hz -> matches the PDF10A2's 20 Hz
 *     bandwidth)
 *   -> net output rate 50 Hz (one output per 20 raw samples)
 *   - values are stored COMPACTLY (uint16) in a ring buffer (1024 entries
 *     = ~20 s). Every sample carries its sequential number.
 *
 * Protocol (pull-by-number, NOT consuming):
 *   The client names the FIRST sample it wants and the maximum count.
 *   The server returns values starting at that number, as far as
 *   available:
 *
 *   GET /voltage?first=<sample_no>&n=<max>
 *     -> {"n", "first_sample", "last_sample", "counter", "overrun",
 *         "oldest_available", "fs_hz":50, "samples_v":[... oldest first ...]}
 *
 *     - Without "first": starting at the OLDEST available sample.
 *     - oldest_available <= first_sample <= counter:
 *         n = min(n_max, counter - first_sample + 1)
 *         Values from first_sample to last_sample (= first+n-1 or counter).
 *         If at least n_max samples are buffered, exactly n_max values are
 *         returned; otherwise only up to the newest.
 *     - first_sample < oldest_available (already overwritten):
 *         "overrun":true — values are delivered starting at
 *         oldest_available; the samples in between are irretrievably lost
 *         (the client marks a gap).
 *     - first_sample > counter (not yet captured):
 *         "n":0, plus "counter" — the client waits and asks again.
 *   - Requests are IDEMPOTENT: the same request returns the same values,
 *     reading does NOT consume anything from the ring buffer. A lost HTTP
 *     response can simply be repeated by the client.
 *
 * Counter:
 *   - counter: sequential number of the most recently CAPTURED sample
 *     since boot (counts always, independent of queries, never reset).
 *   - oldest_available = counter - occupancy + 1 (0 if empty).
 *
 * Race-condition safety:
 *   loop() is single-threaded; in addition, all ring-buffer writes and
 *   reads (values + counter together) run inside short critical sections
 *   (noInterrupts). JSON formatting happens OUTSIDE the critical section
 *   from the copies — no torn reads possible.
 *
 * Library: Arduino_AdvancedAnalog (Library Manager)
 * Board package: Arduino Mbed OS Giga Boards
 */

#include <WiFi.h>
#include <Arduino_AdvancedAnalog.h>
#include "SDRAM.h"

// ---- Network mode: choose AP (own hotspot) and/or STA (join a WiFi) -------
// AP mode (recommended for lab use): the Giga creates its own WiFi network
// "PDF10A2" with the given password. The PC connects to it and reaches the
// board at the fixed address http://192.168.4.1 — no router, no IT login.
const char* AP_SSID     = "PDF10A2";
const char* AP_PASS     = "luminescence";   // at least 8 characters
const IPAddress AP_IP   (192, 168, 4, 1);

// STA mode (optional): also join an existing network. Leave SSID empty ("")
// to run in pure AP mode. The DHCP address is printed on the serial monitor.
const char* WIFI_SSID   = "";               // "" = pure AP mode
const char* WIFI_PASS   = "YOUR_PASSWORD";
// --------------------------------------------------------------------------

// ---- Configuration --------------------------------------------------------
const int      ADC_PIN     = A0;
const uint32_t RAW_FS      = 1000;   // raw ADC rate [S/s]
const int      RAW_PER_OUT = 20;     // block average -> 1000/20 = 50 Hz net
const int      QUEUE_DEPTH = 32;     // ADC driver buffer
const float    VREF_VOLTS  = 3.3f;   // Giga: 3.3 V reference (name must not be
                                      // ADC_VREF: that is a PinName in the core)
const int      RING_SIZE   = 131072; // ring buffer 128k samples ~43.7 min @ 50 Hz
                                      // lives in SDRAM; can be raised up to ~4M
                                      // entries (~23 h) within the 8 MB SDRAM
const int      MAX_N       = 200;    // max. samples per REST response
// ----------------------------------------------------------------------------

AdvancedADC adc(ADC_PIN);
WiFiServer  server(80);

// --- Ring buffer with sample numbers (non-consuming), placed in SDRAM -------
// The 8 MB external SDRAM keeps the 256 KB buffer out of the internal
// ~524 KB dynamic memory budget, leaving it entirely to WiFi/HTTP. RING_SIZE
// can now be raised to millions of entries (e.g. 2M = ~11 h @ 50 Hz).
uint16_t* ring = nullptr;             // allocated in setup() via SDRAM.malloc()
int      ringWrite = 0;               // next write index
int      ringCount = 0;               // occupied slots
uint64_t sampleCounter = 0;           // number of the most recently CAPTURED sample

inline void pushSample(uint16_t raw16) {
  noInterrupts();
  ring[ringWrite] = raw16;
  ringWrite = (ringWrite + 1) % RING_SIZE;
  if (ringCount < RING_SIZE) ringCount++;
  sampleCounter++;
  interrupts();
}

void setup() {
  Serial.begin(115200);

  // Ring buffer in the external 8 MB SDRAM (must be initialised first)
  SDRAM.begin();
  ring = (uint16_t*)SDRAM.malloc((size_t)RING_SIZE * sizeof(uint16_t));
  if (ring == nullptr) {
    Serial.println("SDRAM allocation for ring buffer failed!");
    while (1) {}
  }
  Serial.print("Ring buffer: ");
  Serial.print(RING_SIZE);
  Serial.print(" samples (");
  Serial.print((RING_SIZE * sizeof(uint16_t)) / 1024);
  Serial.println(" KB) in SDRAM.");

  // ADC: 16 bit, 1000 S/s, driver buffer = 1 output sample (20 raw samples)
  if (!adc.begin(AN_RESOLUTION_16, RAW_FS, RAW_PER_OUT, QUEUE_DEPTH)) {
    Serial.println("ADC start failed!");
    while (1) {}
  }

  Serial.print("Starting network");
  if (strlen(AP_SSID) > 0) {
    // AP mode: own hotspot with a fixed, known IP address
    WiFi.config(AP_IP);                 // board IP inside its own network
    if (WiFi.beginAP(AP_SSID, AP_PASS) != WL_AP_LISTENING) {
      Serial.println("\nAP start failed!");
      while (1) {}
    }
    Serial.print("\nAccess point '");
    Serial.print(AP_SSID);
    Serial.print("' up. Board address: ");
    Serial.println(WiFi.localIP());
  }
  if (strlen(WIFI_SSID) > 0) {
    // STA mode (optional): additionally join an existing network
    WiFi.begin(WIFI_SSID, WIFI_PASS);
    while (WiFi.status() != WL_CONNECTED) {
      delay(500);
      Serial.print(".");
    }
    Serial.print("\nJoined WiFi '");
    Serial.print(WIFI_SSID);
    Serial.print("'. DHCP address: ");
    Serial.println(WiFi.localIP());
  }

  server.begin();
}

void loop() {
  // --- 1) Push new 50 Hz samples into the ring buffer ------------------------
  while (adc.available()) {
    SampleBuffer buf = adc.read();
    uint32_t sum = 0;
    for (int i = 0; i < (int)buf.size(); i++) sum += buf[i];
    uint16_t avg16 = (uint16_t)(sum / buf.size());
    pushSample(avg16);
    buf.release();
  }

  // --- 2) Serve HTTP ---------------------------------------------------------
  WiFiClient client = server.available();
  if (!client) return;

  String req = client.readStringUntil('\n');
  while (client.available()) client.read();   // discard rest of the header

  if (req.startsWith("GET /health")) {
    client.print("HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                 "Connection: close\r\n\r\n{\"status\":\"ok\",\"fs_hz\":50}");
    client.stop();
    return;
  }
  if (!req.startsWith("GET /voltage")) {
    client.print("HTTP/1.1 404 Not Found\r\nConnection: close\r\n\r\n");
    client.stop();
    return;
  }

  // Parse parameters: ?first=<num>&n=<max>
  long first_req = -1;                 // -1 = starting at oldest available
  long n_req     = 50;
  int idx = req.indexOf("first=");
  if (idx >= 0) first_req = (long)req.substring(idx + 6).toInt();
  idx = req.indexOf("n=");
  if (idx >= 0) n_req = (long)req.substring(idx + 2).toInt();
  if (n_req < 1)     n_req = 1;
  if (n_req > MAX_N) n_req = MAX_N;

  // --- Snapshot: determine range + copy values, ONE critical section ---------
  uint16_t snap[MAX_N];
  int      n_out = 0;
  uint64_t snapFirst = 0, snapLast = 0, snapCounter = 0, snapOldest = 0;
  bool     overrun = false;

  noInterrupts();
  snapCounter = sampleCounter;
  if (ringCount > 0) {
    snapOldest = sampleCounter - (uint64_t)ringCount + 1;   // oldest number

    uint64_t want = (first_req >= 0) ? (uint64_t)first_req : snapOldest;

    if (want > snapCounter) {
      n_out = 0;                       // not yet captured -> client waits
    } else {
      if (want < snapOldest) {         // already overwritten
        overrun = true;
        want = snapOldest;             // deliver starting at oldest available
      }
      uint64_t avail = snapCounter - want + 1;
      n_out = (avail < (uint64_t)n_req) ? (int)avail : n_req;
      // Index: sample #s lives at (ringWrite - 1 - (counter - s)) mod RING_SIZE
      int base = (ringWrite - 1 - (int)((snapCounter - want) % RING_SIZE)
                  + RING_SIZE) % RING_SIZE;
      for (int i = 0; i < n_out; i++)
        snap[i] = ring[(base + i) % RING_SIZE];
      snapFirst = want;
      snapLast  = want + (uint64_t)(n_out - 1);
    }
  }
  interrupts();

  // --- Build JSON OUTSIDE the critical section from the copies ---------------
  String json;
  json.reserve(160 + n_out * 12);
  json += "{\"n\":";
  json += String(n_out);
  json += ",\"first_sample\":";
  json += String((unsigned long)snapFirst);
  json += ",\"last_sample\":";
  json += String((unsigned long)snapLast);
  json += ",\"counter\":";
  json += String((unsigned long)snapCounter);
  json += ",\"oldest_available\":";
  json += String((unsigned long)snapOldest);
  json += ",\"overrun\":";
  json += overrun ? "true" : "false";
  json += ",\"fs_hz\":50,\"samples_v\":[";
  for (int i = 0; i < n_out; i++) {
    float v = (float)snap[i] * VREF_VOLTS / 65535.0f;
    json += String(v, 6);
    if (i < n_out - 1) json += ',';
  }
  json += "]}";

  client.print("HTTP/1.1 200 OK\r\n");
  client.print("Content-Type: application/json\r\n");
  client.print("Access-Control-Allow-Origin: *\r\n");
  client.print("Connection: close\r\n");
  client.print("Content-Length: " + String(json.length()) + "\r\n\r\n");
  client.print(json);
  client.stop();
}
