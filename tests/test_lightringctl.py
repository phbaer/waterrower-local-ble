"""Tests for the standalone CLI against a fake ``gdbus``; no BLE is used."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest

ROOT = Path(__file__).resolve().parents[1]
FIRST = "/org/bluez/hci0/dev_AA_BB_CC_DD_EE_01"
SECOND = "/org/bluez/hci1/dev_AA_BB_CC_DD_EE_02"
CONTROL_UUID = "e54b0003-67f5-479e-8711-b3b99198ce6c"


def _device(path: str) -> str:
    address = path[-17:].replace("_", ":")
    return (
        f"'{path}': {{'org.bluez.Device1': "
        f"{{'Address': <'{address}'>, 'Name': <'LightRing BF'>}}}}, "
        f"'{path}/service0001/char0002': {{'org.bluez.GattCharacteristic1': "
        f"{{'UUID': <'0000aaaa-0000-1000-8000-00805f9b34fb'>, "
        f"'Service': <objectpath '{path}/service0001'>}}}}, "
        f"'{path}/service0001/char0009': {{'org.bluez.GattCharacteristic1': "
        f"{{'Service': <objectpath '{path}/service0001'>, 'UUID': <'{CONTROL_UUID}'>}}}}"
    )


class LightRingCtlTest(unittest.TestCase):
    """Verify device discovery and the written command."""

    def _run(self, *arguments: str, devices: tuple[str, ...] = (FIRST,), address: str = ""):
        with TemporaryDirectory() as directory:
            objects = "({" + ", ".join(map(_device, devices)) + "},)\n"
            Path(directory, "objects").write_text(objects, encoding="utf-8")
            fake = Path(directory, "gdbus")
            fake.write_text(
                "#!/bin/sh\n"
                f'case "$*" in *GetManagedObjects*) cat "{directory}/objects" ;;\n'
                f'*) echo "$*" >> "{directory}/calls" ;; esac\n',
                encoding="utf-8",
            )
            fake.chmod(0o755)
            environment = {
                **os.environ,
                "PATH": f"{directory}:{os.environ['PATH']}",
                "LIGHTRING_ADDRESS": address,
            }
            result = subprocess.run(
                [ROOT / "lightringctl", *arguments],
                env=environment, capture_output=True, text=True, check=False, timeout=30,
            )
            calls = Path(directory, "calls")
            return result, calls.read_text(encoding="utf-8") if calls.exists() else ""

    def test_writes_to_the_discovered_control_characteristic(self) -> None:
        result, calls = self._run("rgb", "1", "2", "3")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"{FIRST}/service0001/char0009 ", calls)
        self.assertIn("[byte 0x00, 2, 1, 3]", calls)
        self.assertIn("Device1.Disconnect", calls)

    def test_requires_a_choice_between_several_rings(self) -> None:
        result, calls = self._run("red", devices=(FIRST, SECOND))
        self.assertEqual((result.returncode, calls), (1, ""))
        result, calls = self._run("red", devices=(FIRST, SECOND), address="aa:bb:cc:dd:ee:02")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(f"{SECOND}/service0001/char0009 ", calls)
        self.assertNotIn(FIRST, calls)

    def test_rejects_bad_input_without_connecting(self) -> None:
        for arguments, address in (
            ((), ""), (("red", "extra"), ""), (("rgb", "1", "2", "256"), ""), (("red",), ".*"),
        ):
            with self.subTest(arguments=arguments, address=address):
                result, calls = self._run(*arguments, address=address)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(calls, "")

    def test_reports_a_missing_device(self) -> None:
        result, calls = self._run("off", devices=())
        self.assertEqual((result.returncode, calls), (1, ""))
