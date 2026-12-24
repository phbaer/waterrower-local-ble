"""Constants for the WaterRower Local BLE integration."""

from typing import Final

DOMAIN: Final = "waterrower_ble"
CONF_ADDRESS: Final = "address"
CONF_DEVICE_TYPE: Final = "device_type"
CONF_FULL_SCALE_POWER: Final = "full_scale_power"
CONF_RHYTHM_LEAD: Final = "rhythm_lead"

LOCAL_NAME: Final = "LightRing BF"
DEVICE_NAME: Final = "WaterRower LightRing"
MANUFACTURER: Final = "WaterRower"
MODEL: Final = "LightRing Bluetooth"

CONTROL_CHARACTERISTIC_UUID: Final = "e54b0003-67f5-479e-8711-b3b99198ce6c"

DEVICE_TYPE_LIGHTRING: Final = "lightring"
DEVICE_TYPE_SMARTROW: Final = "smartrow"
SMARTROW_LOCAL_NAME: Final = "SmartRow"
SMARTROW_DEVICE_NAME: Final = "SmartRow"
SMARTROW_MODEL: Final = "SmartRow power meter"
SMARTROW_SERVICE_UUID: Final = "00001234-0000-1000-8000-00805f9b34fb"
SMARTROW_COMMAND_CHARACTERISTIC_UUID: Final = "00001235-0000-1000-8000-00805f9b34fb"
SMARTROW_TELEMETRY_CHARACTERISTIC_UUID: Final = "00001236-0000-1000-8000-00805f9b34fb"
SMARTROW_HEARTBEAT_COMMAND: Final = b"$"
SMARTROW_HEARTBEAT_INTERVAL_SECONDS: Final = 2
SMARTROW_START_SESSION_COMMAND: Final = b"\rV@\r"
SMARTROW_CONFIG_REQUEST_COMMAND: Final = b"*"
SMARTROW_REMOTE_REQUEST_COMMAND: Final = b"\rREMOTE>\r"
SMARTROW_KEYLOCK_REQUEST_COMMAND: Final = b"#"

SERVICE_SET_PIXELS: Final = "set_pixels"
ATTR_ADDRESS: Final = "address"
ATTR_PIXELS: Final = "pixels"
