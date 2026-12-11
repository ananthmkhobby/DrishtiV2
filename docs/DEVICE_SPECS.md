# Drishti Device: Recommended Specifications

The recommended production build. The ESP32-S3 prototype in `device/` is a separate, minimal test rig.

## 1. Processor and memory

| Item | Spec |
|---|---|
| SoC | Rockchip RK3576 (4x Cortex-A72 at 2.2 GHz and 4x Cortex-A53 at 1.8 GHz) |
| GPU | Mali-G52 MC3 |
| NPU | 6 TOPS (INT8) |
| RAM | 4 GB LPDDR4X |
| Storage | 32 GB eMMC 5.1 |
| OS | Debian or Buildroot Linux, Chromium in kiosk mode running the Drishti frontend |
| Budget alternative | RK3566 (4x Cortex-A55, 0.8 TOPS NPU), 2 GB RAM, 16 GB eMMC |

## 2. Camera

| Item | Spec |
|---|---|
| Sensor | Sony IMX258, 13 MP (4208x3120), or IMX219, 8 MP, as the cheaper option |
| Interface | MIPI-CSI 2/4-lane |
| Focus | Autofocus (VCM), working distance 25–60 cm |
| Field of view | 70–80° diagonal, covers an A3 double page from about 40 cm |
| Effective resolution on the page | 150 dpi or more across an A3 spread |
| Features | HDR (for glossy pages), auto exposure and white balance |
| Mount | In the lamp head, pointing straight down. The board sits in the base, so the camera runs 40–50 cm up the arm: use a shielded MIPI FPC cable (2-lane, as Raspberry Pi long camera cables do) or a USB UVC autofocus module instead |
| Privacy | Physical sliding shutter over the lens |

## 3. Display and touch

| Item | Spec |
|---|---|
| Panel | 8" IPS, 1280x800 |
| Interface | MIPI-DSI |
| Brightness | 400 nits or more |
| Touch | Capacitive, 5-point multi-touch (I2C, GT911 or similar) |
| Glass | Toughened, optically bonded, anti-glare coating |
| Viewing angle | 170° |

## 4. Audio

| Item | Spec |
|---|---|
| Microphones | 2x MEMS mic array, about 40 mm spacing, SNR 65 dB or more |
| Processing | Echo cancellation, noise suppression and beamforming (software on the CPU, or a dedicated DSP) |
| Codec | ES8311 or ES8388 |
| Amplifier | Class-D, 3 W |
| Speaker | 40 mm, 3 W, 4 Ω |
| Mic mute | Hardware cut to the mic power line, with a red LED wired to the same line |

## 5. Lamp lighting

| Item | Spec |
|---|---|
| LEDs | High-CRI mid-power LEDs, CRI Ra 90 or higher, R9 above 50 |
| Colour temperature | Tunable 2700–6500 K (separate warm and cool channels) |
| Illuminance | 500 lux or more at the desk at 40 cm, uniform across an A3 area |
| Dimming | Constant-current DC dimming, or PWM at 20 kHz or more (no flicker and no camera banding) |
| Glare | Diffuser so the light source isn't visible to the student |
| Ambient light sensor | For automatic lamp and screen brightness |

## 6. Connectivity

| Item | Spec |
|---|---|
| Wi-Fi | Wi-Fi 6 (802.11ax), dual-band 2.4/5 GHz, 2x2 MIMO |
| Bluetooth | BT 5.0 or later (Wi-Fi setup from a phone app) |
| USB | 1x USB-C for power and service, 1x USB-A optional |
| Updates | OTA updates with A/B partitions and rollback |

## 7. Power

| Item | Spec |
|---|---|
| Input | USB-C PD, 12 V, 20 W or more |
| Typical draw | SoC and screen about 5 W, lamp about 5–8 W, total about 8–12 W |
| Standby | Under 0.5 W |
| Battery | None (desk device, wall power) |

## 8. Security and privacy

| Item | Spec |
|---|---|
| Boot | Secure boot with a signed firmware chain |
| Storage | Encrypted user partition |
| Network | TLS 1.3 only, certificate pinning to the Drishti server |
| Camera and mic | Physical camera shutter, hardware mic mute, LED shown whenever the camera or mic is live |
| Data | Images are processed and deleted on the server, nothing is kept on the device (DPDP Act) |

## 9. Mechanical

| Item | Spec |
|---|---|
| Base | Weighted, holds the screen at a 15–20° tilt, footprint about 20x15 cm |
| Arm | Adjustable height 35–50 cm, with the camera and light in the head |
| Cooling | Passive heatsink, no fan (silent) |
| Materials | Rounded edges, child-safe ABS or PC plastic, no small detachable parts |
| Operating temperature | 0–40 °C |

## 10. Certification (India)

- BIS (CRS) for electronics and LED lighting
- WPC/ETA for Wi-Fi and Bluetooth
- IEC 62471 photobiological (blue-light) safety for the lamp
- RoHS

## 11. Estimated BOM cost

Approximate. Get real supplier quotes; DRAM prices are rising.

| Part | RK3576 build | RK3566 build |
|---|---|---|
| SoC board with RAM and eMMC | ₹3,500–4,500 | ₹2,000–2,800 |
| Camera module (AF) | ₹800–1,200 | ₹500–800 |
| 8" display with touch | ₹1,500–2,000 | ₹1,500–2,000 |
| Audio (mics, codec, amp, speaker) | ₹300–500 | ₹300–500 |
| LED light and driver | ₹300–500 | ₹300–500 |
| Enclosure, arm, power supply | ₹800–1,300 | ₹800–1,300 |
| **Total** | **₹7,200–10,000** | **₹5,400–7,900** |

## Recommendation

Use the RK3576 build. The existing frontend runs unchanged in Chromium, and the NPU leaves room to move page-change detection, wake word and offline fallback onto the device later.
