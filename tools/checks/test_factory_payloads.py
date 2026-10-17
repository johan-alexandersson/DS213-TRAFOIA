#!/usr/bin/env python3
"""Device-free preflight regressions; never opens a raw volume."""
import ctypes
import importlib.util
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('factory_restore', ROOT / 'recovery/factory_ds213/flash_factory.py')
assert spec is not None and spec.loader is not None
factory = importlib.util.module_from_spec(spec)
with patch.object(ctypes, 'WinDLL', create=True, return_value=MagicMock()):
    spec.loader.exec_module(factory)


class PayloadPreflightTests(unittest.TestCase):
    def test_missing_hex_stops_before_device_detection(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            (root / 'FPGA_CFG.ADR').write_bytes(b'address')
            (root / 'STMU_213_018.bin').write_bytes(b'binary')
            with patch.object(sys, 'argv', ['flash_factory.py', '--dir', str(root)]), \
                 patch.object(factory, 'find_dfu_drive', return_value=None) as detect, \
                 patch.object(factory, 'write_one') as write:
                self.assertEqual(factory.main(), 2)
                detect.assert_not_called()
                write.assert_not_called()

    def test_single_hex_mode_does_not_require_other_payloads(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            image = root / 'demo.hex'
            image.write_bytes(b':00000001FF\n')
            with patch.object(sys, 'argv', ['flash_factory.py', '--only', 'hex', '--dir', str(root)]), \
                 patch.object(factory, 'find_dfu_drive', return_value='TEST:'), \
                 patch.object(factory, 'write_one') as write:
                self.assertEqual(factory.main(), 0)
                write.assert_called_once_with('TEST:', image)


if __name__ == '__main__':
    unittest.main()
