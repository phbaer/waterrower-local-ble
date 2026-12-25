# WaterRower Local BLE

Project and vendor-neutral AI-agent documentation is available as an
[Open Knowledge Format (OKF) bundle](okf/index.md).

## Development

This project is managed with [uv](https://docs.astral.sh/uv/). Development uses
the Python minor release pinned in `.python-version` (3.15); Python 3.14, which
Home Assistant runs on, is also supported and tested in CI. uv downloads a
matching interpreter when it is not already available.

```sh
uv sync
uv run python -m unittest discover -s tests -v
uv run python scripts/package.py --output dist
```

## Home Assistant / HACS

This repository is a HACS custom integration. Add it as a custom repository of
type **Integration**, then install **WaterRower Local BLE** and restart Home
Assistant. Each `LightRing BF` discovered through Home Assistant's Bluetooth
integration (including ESPHome Bluetooth proxies) is offered for setup and
creates one RGB light entity. Home Assistant 2026.6 or newer is required.

To add a ring manually, choose **Add Integration**, select **WaterRower
LightRing**, then choose a currently reachable `LightRing BF`. The flow requests
an active scan from the configured Bluetooth adapters and proxies.

The integration connects through Home Assistant's nearest connectable Bluetooth
adapter when an entity is changed; it does not require the HA host itself to
have a Bluetooth radio.

### LED addressing

The LightRing supports 52 independently-addressable LEDs. The integration
offers device-side `Rainbow`, `Chase`, `Breathe`, `Water Reflections`, and
`Aurora` effects on every RGB light entity. Each uploads its frame and native
52-step timeline once; the ring then runs the animation locally, avoiding
proxy-link frame streaming and its flicker. `Chase` and `Breathe` use the
light's current RGB colour and brightness. It also exposes the
`waterrower_ble.set_pixels` action for static pixel frames:

```yaml
action: waterrower_ble.set_pixels
data:
  address: "AA:BB:CC:DD:EE:FF"
  pixels:
    - [255, 0, 0]
    - [0, 255, 0]
    - [0, 0, 255]
```

`pixels` is a list of RGB triplets in the physical ring order; it may contain
up to 52 entries. Unspecified LEDs are turned off. The first physical LED has
not yet been mapped to a visible reference point on the ring, so install a
single red pixel test frame to establish the orientation for your device.

The integration uses an independently implemented wire encoder. The observed
format is: `0x02` uploads a 52-pixel frame (G/R/B wire order), a timeline
refers to that frame, and `0x03` starts the timeline. The native timeline commands used by
the effects are documented with their evidence level in the
[protocol reference](okf/protocol.md). The timeline remains experimental until
confirmed against a physical LightRing by this project.

### Rowing effects

With a SmartRow configured, three more effects follow your workout:

| Effect | Shows |
| --- | --- |
| `Rowing Power` | Your power zone as one colour |
| `Rowing Rhythm` | A flash in the power zone colour on every stroke, timed from your stroke rate |
| `Rowing Consistency` | The latest stroke's peak force against the previous five: green within 10 %, red stronger, blue weaker |

The power zones are green, lime, yellow, orange, and red. By default they start at
0, 50, 100, 150, and 200 W. The whole ring always shows one colour, because
moving water blurs individual LEDs. Except in `Rowing Rhythm`, it shimmers gently
around that colour.

The ring glows dim blue until you row and after 10 seconds without a stroke.
Brightness applies to all three; choosing a colour ends the effect. Power and
force are only known once a stroke is complete, so colours follow by about one
stroke.

These effects need Home Assistant to keep running. While the SmartRow is
connected, they hold a second Bluetooth connection to the ring, so a proxy needs
two free connection slots.

The LightRing's **Configure** dialog under **Settings → Devices & services →
WaterRower Local BLE** has two options. A running effect picks up changes
immediately.

* **Full-scale power** (50 to 1000 W): where the ring turns red.
* **Rhythm lead time** (0 to 2 s, default 0.6 s): the SmartRow reports strokes
  late, so `Rowing Rhythm` keeps its own beat at your stroke rate and lets the
  reports only correct it. This sets how far the flash runs ahead. Increase the
  lead if the flash comes too late, decrease it if it comes too early.

### Adding an effect

Native effect definitions live in
`custom_components/waterrower_ble/effects.py`, independently of Home
Assistant and BLE transport. Add a builder returning one 52-pixel frame and 52
`TimelineFrame` records, assign it a unique animation ID, and register it in
`EFFECT_BUILDERS`. The registry is unit-tested so every definition remains
within the device's byte and frame limits. Effects driven by SmartRow data are
registered in `ROWING_EFFECT_BUILDERS` in `rowing_effects.py` instead.

### SmartRow

SmartRow is discovered through the same Home Assistant Bluetooth proxies. It
provides power, average power, stroke rate/count, work per stroke, stroke time,
split times, elapsed time, and a `Stroke force curve` entity. The latter holds
the latest 24-point force profile in its `points` attribute; its state is the
profile peak.

SmartRow is only reachable while it is awake, and it accepts one connection at a
time, so close other apps that use it. The integration reconnects by itself, and
each new connection resets the workout on the SmartRow. If it does not connect:

1. Pull the handle to wake the SmartRow, then press **Reconnect**. It drops any
   existing connection, scans actively, and tries again right away.
2. Look at the `Telemetry capture` sensor. Its state is `waiting` (not seen),
   `connecting`, `listening` (connected), `receiving`, or `unavailable` (retrying
   shortly). Its `last_error` attribute gives the reason for the last failure, and
   `rssi` the signal strength when it last tried to connect.

`BleakOutOfConnectionSlotsError` means that the Bluetooth proxy has no free
connection; `no response` means that the SmartRow connected but stayed silent.

For an app-like live chart, install **ApexCharts Card** from HACS →
**Dashboards**. Then add this Lovelace card (replace the entity ID if HA
assigned a suffix):

```yaml
type: custom:apexcharts-card
header:
  show: true
  title: SmartRow stroke force
chart_type: line
apex_config:
  xaxis:
    type: numeric
    title:
      text: Stroke position
  yaxis:
    title:
      text: Force profile
series:
  - entity: sensor.smartrow_stroke_force_curve
    name: Force
    data_generator: |
      return entity.attributes.points.map((point, index) => [index, point]);
```

### Release artifact

Both GitHub Actions and Forgejo Actions run the unit tests and create
`waterrower_local_ble.zip`, an optional local/CI archive. HACS installs the
tagged repository source directly; the archive contains the required
`custom_components/waterrower_ble/` path and is uploaded as the
`waterrower-local-ble-hacs` workflow artifact.

### Publishing a release

Pushing a version tag to Forgejo mirrors it to GitHub. On both, the workflow
runs the tests and then creates a release; HACS lists the one on GitHub:

```sh
git tag -a v1.2.0-rc.1 -m "v1.2.0-rc.1"
git push origin v1.2.0-rc.1
```

* `vMAJOR.MINOR.PATCH-rc.N` creates a pre-release and may point to a pull
  request branch. Use a new `N` for every revision.
* `vMAJOR.MINOR.PATCH` creates the latest stable release and must be on `main`.

Forgejo's release notes list the commits since the previous tag, or since the
previous stable tag for a stable release. An existing release is never changed.

The version in `manifest.json` and `pyproject.toml` stays `MAJOR.MINOR.PATCH`,
without the `-rc.N` suffix, and must match the tag.

## Standalone local CLI

`./lightringctl` controls a WaterRower LightRing BF that BlueZ on this host has
already discovered. Set `LIGHTRING_ADDRESS` if it knows more than one.
It uses the LightRing's unauthenticated BLE control characteristic:

```sh
./lightringctl red
./lightringctl rgb 255 128 0
./lightringctl off
```

The protocol command for a solid colour is `[00, green, red, blue]`, written
to `e54b0003-67f5-479e-8711-b3b99198ce6c`.

## Interoperability and provenance

This is an independent interoperability implementation. It contains no
vendor application source, binaries, decompiled output, copied classes,
assets, or proprietary documentation. Protocol claims are limited to
black-box BLE observations, byte-level tests, and behavior that can be
verified on owner-controlled hardware. Historical research may have used the
official application as a behavioral reference; that does not make this
repository a distribution of the application or a claim of clean-room legal
status. See the [provenance record](okf/provenance.md), and obtain legal advice
for a jurisdiction-specific copyright assessment.

## Security result

The LightRing accepts these control writes without pairing or bonding. This is
an authorization vulnerability: a nearby Bluetooth device can issue the same
commands. Keep the LightRing unpowered when unused and request a firmware
update from WaterRower that requires LE Secure Connections with authenticated,
encrypted writes. The local controller does not mitigate this firmware issue.
