"""Tests for the HACS release archive."""

from __future__ import annotations

import json
import subprocess
import sys
import tomllib
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
COMPONENT = ROOT / "custom_components" / "waterrower_ble"


class PackageTest(unittest.TestCase):
    """Verify the generated archive installs as a custom component."""

    def test_archive_has_component_at_hacs_path(self) -> None:
        """The release archive must retain the custom_components prefix."""
        with TemporaryDirectory() as temporary_directory:
            output_directory = Path(temporary_directory)
            subprocess.run(
                [sys.executable, "scripts/package.py", "--output", str(output_directory)],
                cwd=ROOT,
                check=True,
            )
            archive = output_directory / "waterrower_local_ble.zip"
            with ZipFile(archive) as zip_file:
                contents = set(zip_file.namelist())

        self.assertIn(
            "custom_components/waterrower_ble/manifest.json", contents
        )
        self.assertIn("custom_components/waterrower_ble/light.py", contents)
        self.assertIn("custom_components/waterrower_ble/services.yaml", contents)
        self.assertIn("hacs.json", contents)
        self.assertFalse(any("__pycache__" in path for path in contents))


class MetadataTest(unittest.TestCase):
    """Keep metadata that is stored in more than one file consistent."""

    def test_versions_match(self) -> None:
        """HACS reads the manifest version; uv reads the project version."""
        manifest = json.loads((COMPONENT / "manifest.json").read_text(encoding="utf-8"))
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        self.assertEqual(manifest["version"], project["project"]["version"])

    def test_english_translation_matches_strings(self) -> None:
        """Home Assistant only loads translations/ for custom integrations."""
        self.assertEqual(
            json.loads((COMPONENT / "strings.json").read_text(encoding="utf-8")),
            json.loads((COMPONENT / "translations/en.json").read_text(encoding="utf-8")),
        )
