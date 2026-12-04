# MicroModem-PCL

Shared cellular messaging and calling through a stock Moto G (2026), with
MicroModem enforcing a paired-device allowlist. Intended clients: Linux,
Windows, macOS, and Android.

## Current status

This is an initial foundation, not a working phone relay. It contains a tested,
authorization component, SQLite device storage, and a read-only Linux audio diagnostic.
There is no network server, Android APK, client UI, or audio forwarding yet.

Run from this directory using Python 3.10 or later:

```sh
python3 -m unittest discover -s tests -v
python3 tools/probe_audio.py
```

Diagnostic output may include device names and Bluetooth addresses; review it
before sharing. `DeviceRegistry` is an in-memory prototype;
`PersistentDeviceRegistry` in `pcl/storage.py` preserves device settings in SQLite
and stores only credential hashes. Its administration methods are local Python
APIs for now. No administration endpoint is exposed.

## Intended architecture

Clients exchange authenticated commands and events with the PCL gateway over
an encrypted connection. The gateway authorizes every operation against the
current device settings before forwarding it to the separately authenticated
phone companion. Incoming events also require recipient authorization.

The Android companion handles SIM messaging and call control with explicitly
granted permissions and the required default-app roles. TetherFuseNet supplies
connectivity; it is not itself a telephony API.

Call audio uses a separate proposed path: the Linux MicroModem host acts as a
Bluetooth HFP hands-free device for the Moto G, then relays that audio to one
authorized client. This must be demonstrated on the actual phone before it is
advertised as supported. A normal Android app cannot capture cellular call
audio through Android's privileged call-audio sources.

## Implementation sequence

1. Prove two-way cellular audio over Bluetooth on the target Linux host and phone.
2. Connect durable device storage to explicit local pairing approval, encrypted
   transport, and an authenticated administration interface.
3. Build the Android companion: start with SMS and capability reporting, then
   MMS and call control. Report unsupported capabilities instead of simulating success.
4. Add cross-platform clients and network audio, including exclusive call
   ownership and immediate revocation of active sessions.

Requests will need unique operation IDs and delivery tracking. Never blindly
retry an SMS, MMS, or dial operation after a connection failure: the phone may
already have executed it. One SIM's cellular calling capacity is shared by all
clients; this does not create independent phone lines.

## Bluetooth proof of concept

Use `tools/probe_audio.py` on the MicroModem host to inventory its Bluetooth
controller and PipeWire graph. Pair the Moto G through the host's normal
Bluetooth settings. The host needs the **HFP hands-free** role (`hfp_hf`), while
the phone is the audio gateway. A2DP music playback alone is insufficient.

With an ordinary test call, verify both remote-party audio reaching the Linux
host and host microphone audio reaching the remote party. Also check hang-up,
reconnection, and simultaneous TetherFuseNet connectivity. Inventory output
alone is not a pass. Do not use emergency numbers for testing.

References:
- [Android audio-input restrictions](https://developer.android.com/media/platform/sharing-audio-input)
- [PipeWire Bluetooth roles](https://pipewire.pages.freedesktop.org/pipewire/page_man_pipewire-props_7.html)
