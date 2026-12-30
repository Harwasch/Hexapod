"""Run only with jail. Emit a small Swift fixture using invented test identities."""

import sys

sys.path.insert(0, "/src/smichea__dji-neo2-lan-client/src")

from neo2_control import ble_bootstrap, camera, duml, fec, flight, identity, transport
from neo2_control import wlm_modes, wlm_presence, wlm_query, wlm_switch, wlm_wire

seq = 0x9234
client = identity.WlmIdentity("2" * 32)
ble = identity.BleClientIdentity("1" * 32)
link = transport.ReliableTransport(session=0x4567, base_sequence=0x2000)
stick = flight.virtual_joystick((300, -600, -100, 600), seq)
modes = wlm_modes.WlmModes(4, 4, 4, 0, 0)
shards = [bytes(range(i, i + 8)) for i in (10, 126, 242)]
vectors = {
    "verify": ble_bootstrap.setup_request(0x45, seq, ble),
    "link": client.link_report(seq, physical_port=9003),
    "wifi": client.wifi_report(seq, physical_port=9003),
    "heartbeat": duml.neo2_heartbeat(seq),
    "stick": stick,
    "neutral": flight.virtual_joystick((0, 0, 0, 0), seq),
    "takeOff": flight.flight_action(flight.FlightAction.TAKEOFF, seq),
    "land": flight.flight_action(flight.FlightAction.LAND, seq),
    "forceLand": flight.flight_action(flight.FlightAction.FORCE_LANDING, seq),
    "record": camera.camera_recording(True, seq),
    "stop": camera.camera_recording(False, seq),
    "pitch": camera.gimbal_pitch(-10, seq),
    "presence": wlm_presence.own_presence(client, peer_format=5, nonce=10, counter=7),
    "query": wlm_query.capability_query(client.wlm_device_hash, seq, 1),
    "serviceRequest": wlm_switch.wifi_service_request(modes, seq),
    "forward": wlm_wire.wifi_forward(stick, client.wlm_device_hash, 54321),
    "syn": link.open_session(),
    "reliable": link.first_reliable_data(stick.encode()),
    "qos": link.qos_data(stick.encode()),
    "holes": link.idle_window(periodic=False, video_receive=transport.ReceiveWindowStatus(
        0x2000, 0x2028, (0x2008, 0x2018, 0x2020))),
    "parity": fec._xor([fec._scale(s, 1 << i) for i, s in enumerate(shards)], 8),
}
print("// Generated under jail by tools/drone/fake_neo2/golden.py")
print("enum Golden {")
for key, value in vectors.items():
    if not isinstance(value, bytes):
        value = value.encode()
    print(f'  static let {key} = "{value.hex()}"')
print("}")
