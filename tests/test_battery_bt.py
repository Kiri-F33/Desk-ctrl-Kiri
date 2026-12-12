import ctypes as ct
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from desk_ctrl import battery_bt as bt


AG = r"BTHENUM\{0000111E-0000-1000-8000-00805F9B34FB}"
HF = AG.replace("111E", "111F")
PARENT = r"BTHENUM\DEV_112233445566\8&0123456&0&BLUETOOTHDEVICE_112233445566"
HEADSET = AG + r"_LOCALMFG&0046\B&0123456&0&112233445566_C00000000"
BLE = r"BTHLE\DEV_AABBCCDDEEFF\8&0123456&0&AABBCCDDEEFF"
BLE_SERVICE = r"BTHLEDEVICE\{0000180F-0000-1000-8000-00805F9B34FB}\8&AABBCCDDEEFF"
CONTAINER = "11111111-2222-3333-4444-555555555555"
GM2_RAW = r"@System32\drivers\bthhfenum.sys,123;" + "(\u200e\u200ethinkplus-GM2 pro)"


def properties(*, connected=False, percent=None, friendly=None, name=None, container=None):
    values = {
        bt.DEVPKEY_Device_IsConnected.pid: 255 if connected else 0,
        bt.DEVPKEY_Device_FriendlyName.pid: friendly,
        bt.DEVPKEY_NAME.pid: name,
    }

    def read(key, expected_type):
        if key is bt.DEVPKEY_Device_ContainerId:
            return container
        if key is bt.DEVPKEY_Bluetooth_Battery:
            return percent
        return values[key.pid]

    return Mock(side_effect=read)


def list_connected(**enumerators):
    return bt.BluetoothBatteryReader(enumerate_devices=lambda name: enumerators.get(name, [])).list_connected()


class BluetoothTests(unittest.TestCase):
    def test_abi_profiles_and_names(self):
        self.assertEqual(ct.sizeof(bt.DEVPROPKEY), 20)
        key = bt.DEVPKEY_Device_ContainerId
        self.assertEqual(UUID(bytes_le=bytes(key.fmtid)), UUID("8C7ED206-3F8A-4827-B3AB-AE9E1FAEFC6C"))
        self.assertEqual(key.pid, 2)
        self.assertEqual(bt.DEVPROP_TYPE_GUID, 13)
        for profile in ("111E", "1124", "180F"):
            self.assertTrue(bt.is_supported_bt_peripheral(AG.replace("111E", profile)))
        self.assertFalse(bt.is_supported_bt_peripheral(HF))
        self.assertTrue(bt.is_supported_bt_peripheral(BLE))
        self.assertEqual(bt.clean_bt_friendly_name(GM2_RAW), "thinkplus-GM2 pro")
        for suffix in ("Hands-Free AG", "Mãos Livres AG", "Stereo", "Audio"):
            self.assertEqual(bt.clean_bt_friendly_name(f"GM2 pro {suffix}"), "GM2 pro")

    def test_clean_lenovo_prefix_preserves_nonempty_name(self):
        for raw, expected in (
            ("联想thinkplus-GM2 pro", "thinkplus-GM2 pro"),
            (r"@System32\drivers\bthhfenum.sys,123;(" + "\u200e联想  thinkplus-GM2 pro Stereo)",
             "thinkplus-GM2 pro"),
            ("联想", "联想"),
            ("联想 Hands-Free AG", "联想"),
        ):
            with self.subTest(raw=raw):
                self.assertEqual(bt.clean_bt_friendly_name(raw), expected)

    def test_read_container_id_checks_size_and_zero_guid(self):
        guid = UUID(CONTAINER)
        for payload, expected in ((guid.bytes_le, CONTAINER), (bytes(16), None), (bytes(15), None)):
            with self.subTest(payload=payload):
                def get_property(devices, info, key, prop_type, buffer, capacity, size, flags):
                    size._obj.value = len(payload)
                    prop_type._obj.value = bt.DEVPROP_TYPE_GUID
                    if buffer is not None:
                        ct.memmove(buffer, payload, len(payload))
                    return True

                api = Mock(SetupDiGetDevicePropertyW=get_property)
                self.assertEqual(bt._read_property(api, None, bt.SP_DEVINFO_DATA(),
                                                   bt.DEVPKEY_Device_ContainerId, bt.DEVPROP_TYPE_GUID),
                                 expected)

    def test_instance_id_parsing(self):
        self.assertTrue(bt.is_bt_classic_parent(PARENT.lower()))
        self.assertTrue(bt.is_bt_le_device(BLE.lower()))
        self.assertFalse(bt.is_bt_classic_parent(HEADSET))
        self.assertEqual(bt.extract_bt_mac(PARENT), "112233445566")
        self.assertEqual(bt.extract_bt_mac(HEADSET), "112233445566")
        self.assertEqual(bt.extract_bt_mac(BLE), "aabbccddeeff")
        self.assertIsNone(bt.extract_bt_mac(AG + r"\B&112233445566A"))

    def test_classic_correlation_by_container_and_by_mac(self):
        for child, container in ((AG, CONTAINER), (HEADSET, None)):
            with self.subTest(child=child):
                readings = list_connected(BTHENUM=[
                    (child, properties(percent=90, friendly="Hands-Free Audio", container=container)),
                    (PARENT, properties(connected=True, friendly=GM2_RAW, container=CONTAINER)),
                ])
                # O id é o MAC quando ele aparece no nó; sem MAC (o nó AG) resta o nome.
                key = "bt:112233445566" if child == HEADSET else "bt:thinkplus-gm2 pro"
                self.assertEqual([(r.key, r.name, r.percent, r.connected, r.source) for r in readings],
                                 [(key, "thinkplus-GM2 pro", 90, True, "bluetooth")])

    def test_disconnected_classic_parent_hides_cached_battery(self):
        self.assertEqual(list_connected(BTHENUM=[
            (PARENT, properties(friendly=GM2_RAW, container=CONTAINER)),
            (HEADSET, properties(percent=90, container=CONTAINER)),
        ]), [])

    def test_phone_profile_is_excluded_even_when_connected(self):
        phone = properties(connected=True, percent=70, container=CONTAINER)
        self.assertEqual(list_connected(BTHENUM=[
            (PARENT, properties(connected=True, friendly="Smartphone Teste", container=CONTAINER)),
            (HEADSET.replace("111E", "111F"), phone),
        ]), [])
        phone.assert_not_called()

    def test_ble_parent_requires_its_own_connection(self):
        for connected in (True, False):
            with self.subTest(connected=connected):
                readings = list_connected(BTHLE=[
                    (BLE, properties(connected=connected, percent=89, name="X11mouse1")),
                ])
                self.assertEqual([(r.name, r.percent, r.connected) for r in readings],
                                 [("X11mouse1", 89, True)] if connected else [])

    def test_ble_service_can_supply_battery_for_connected_parent(self):
        readings = list_connected(
            BTHLE=[(BLE, properties(connected=True, friendly="X11mouse1"))],
            BTHLEDEVICE=[(BLE_SERVICE, properties(percent=41))],
        )
        self.assertEqual([(r.name, r.percent) for r in readings], [("X11mouse1", 41)])

    def test_deduplication_by_container_mac_or_name(self):
        for classic_id, classic_container, classic_name in (
            (AG, CONTAINER, "Different name"),
            (BLE_SERVICE, None, "Different name"),
            (AG, None, "x11mouse1 Stereo"),
        ):
            with self.subTest(instance_id=classic_id, container=classic_container):
                readings = list_connected(
                    BTHENUM=[(classic_id, properties(connected=True, percent=77,
                                                     name=classic_name, container=classic_container))],
                    BTHLE=[(BLE, properties(connected=True, percent=89, friendly="X11mouse1",
                                            container=CONTAINER))],
                )
                self.assertEqual([(r.name, r.percent) for r in readings], [("X11mouse1", 89)])

    def test_connected_service_and_absent_enumerator(self):
        def enumerate_devices(enumerator):
            if enumerator == "BTHLEDEVICE":
                raise OSError("Enumerator unavailable")
            if enumerator == "BTHENUM":
                return [(AG, properties(connected=True, percent=percent, friendly=title))
                        for percent, title in ((255, "Invalid"), (None, "Missing"), (0, "Empty"))]
            return []

        readings = bt.BluetoothBatteryReader(enumerate_devices).list_connected()
        self.assertEqual([(r.name, r.percent) for r in readings], [("Empty", 0)])

