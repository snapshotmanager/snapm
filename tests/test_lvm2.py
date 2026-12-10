# Copyright Red Hat
#
# tests/test_lvm2.py - LVM2 plugin unit tests
#
# This file is part of the snapm project.
#
# SPDX-License-Identifier: Apache-2.0
import unittest
import logging
import os.path
import os
import shlex
from pathlib import Path
from subprocess import CalledProcessError, CompletedProcess, PIPE
from unittest.mock import patch

from configparser import ConfigParser

log = logging.getLogger()

import snapm.manager.plugins.lvm2 as lvm2
from snapm import (
    SNAPM_DEBUG_PLUGIN_ERR,
    SNAPM_SUBSYSTEM_PLUGIN,
    SNAPM_SUBSYSTEM_PLUGIN_ERR,
    SnapmCalloutError,
    SnapmPluginError,
    get_debug_mask,
    set_debug_mask,
)

from tests import have_root
from ._util import LvmLoopBacked, _VG_NAME, _THIN_POOL_NAME


class Lvm2TestsSimple(unittest.TestCase):
    """Unit test lvm2 plugin functions with mock tool output"""

    _old_path = None

    def setUp(self):
        log.debug("Preparing %s", self._testMethodName)
        def cleanup():
            log.debug("Cleaning up (%s)", self._testMethodName)
            if hasattr(self, "_old_path"):
                os.environ["PATH"] = self._old_path

        self.addCleanup(cleanup)

        bin_path = os.path.abspath("tests/bin")
        cur_path = os.environ["PATH"]
        self._old_path = cur_path
        os.environ["PATH"] = bin_path + os.pathsep + cur_path

    def test__round_up_extents(self):
        # ((size_bytes, extent_size, expected), ...)
        test_values = (
            # Zero always rounds to zero.
            (0, 524288, 0),
            (0, 1048576, 0),
            (0, 4194304, 0),
            (0, 8388608, 0),
            (0, 16777216, 0),
            # An extent size of 1 always rounds to the identity.
            (12345, 1, 12345),
            (67890, 1, 67890),
            (314159265359, 1, 314159265359),
            # Random sizes and extent sizes with expected rounded value.
            (403471635, 524288, 403701760),
            (163534215, 1048576, 163577856),
            (255837780, 16777216, 268435456),
            (114549255, 131072, 114556928),
            (306983115, 131072, 307101696),
            (66724725, 524288, 67108864),
            (14159715, 16777216, 16777216),
            (401138430, 8388608, 402653184),
            (248862855, 131072, 248905728),
            (153398970, 131072, 153485312),
            (147485715, 524288, 147849216),
            (248899890, 1048576, 249561088),
            (41343405, 131072, 41418752),
        )
        for size, extent_size, expected in test_values:
            with self.subTest(size=size, extent_size=extent_size, expected=expected):
                log.debug("Testing _round_up_extents(%d,  %d) -> %d", size, extent_size, expected)
                self.assertEqual(expected, lvm2._round_up_extents(size, extent_size))

    def test__round_up_extents_zero_extent_size_raises(self):
        with self.assertRaises(ValueError):
            lvm2._round_up_extents(1048576, 0)

    def test__round_up_extents_negative_extent_size_raises(self):
        with self.assertRaises(ValueError):
            lvm2._round_up_extents(1048576, -1024)

    def test__round_up_extents_negative_size_raises(self):
        with self.assertRaises(ValueError):
            lvm2._round_up_extents(-4096, 1048576)

    def test_lvm2cow_is_lvm_device(self):
        lvm2cow = lvm2.Lvm2Cow(log, ConfigParser())
        devs = {
            "/dev/mapper/fedora-home": True,
            "/dev/mapper/fedora-root": True,
            "/dev/mapper/fedora-var": True,
            "/dev/mapper/stratis-1-1c7c941a2dba4eb78d57d3fb01aacc61-thin-fs-202ea1667fa54123bd24f0c353b9914c": False,
            "/dev/mapper/mpatha": False,
        }
        for dev in devs.keys():
            if not os.path.exists(dev):
                continue
            self.assertEqual(lvm2cow._is_lvm_device(dev), devs[dev])

    def test_lvm2thin_is_lvm_device(self):
        lvm2thin = lvm2.Lvm2Cow(log, ConfigParser())
        devs = {
            "/dev/mapper/fedora-home": True,
            "/dev/mapper/fedora-root": True,
            "/dev/mapper/fedora-var": True,
            "/dev/mapper/stratis-1-1c7c941a2dba4eb78d57d3fb01aacc61-thin-fs-202ea1667fa54123bd24f0c353b9914c": False,
            "/dev/mapper/mpatha": False,
        }
        for dev in devs.keys():
            if not os.path.exists(dev):
                continue
            self.assertEqual(lvm2thin._is_lvm_device(dev), devs[dev])

    def test_vg_lv_from_device_path(self):
        lvm2cow = lvm2.Lvm2Cow(log, ConfigParser())
        devs = {
            "/dev/mapper/fedora-home": ("fedora", "home"),
            "/dev/mapper/fedora-root": ("fedora", "root"),
            "/dev/mapper/fedora-var": ("fedora", "var"),
            "/dev/mapper/appdata-datavol1--test": ("appdata", "datavol1-test"),
            "/dev/mapper/vg_test0-lv_test0": ("vg_test0", "lv_test0"),
            "/dev/mapper/notadev": None,
            "/dev/fedora/home": ("fedora", "home"),
            "/dev/fedora/root": ("fedora", "root"),
            "/dev/fedora/var": ("fedora", "var"),
            "/dev/appdata/datavol1-test": ("appdata", "datavol1-test"),
            "/dev/vg_test0/lv_test0": ("vg_test0", "lv_test0"),
            "/dev/not/a/dev": None,
        }
        for dev in devs.keys():
            if devs[dev] is not None:
                self.assertEqual(lvm2cow.vg_lv_from_device_path(dev), devs[dev])
            else:
                with self.assertRaises(SnapmCalloutError) as cm:
                    lvm2cow.vg_lv_from_device_path(dev)

    def test_vg_lv_from_origin(self):
        devs = {
            "/dev/fedora/root": ("fedora", "root"),
            "/dev/fedora/home": ("fedora", "home"),
            "/dev/rhel/var": ("rhel", "var"),
            "/dev/vg00/lvol00": ("vg00", "lvol00"),
        }
        for dev in devs.keys():
            self.assertEqual(lvm2.vg_lv_from_origin(dev), devs[dev])

    def test_pool_name_from_vg_lv(self):
        lvm2thin = lvm2.Lvm2Thin(log, ConfigParser())
        devs = {
            "fedora/srv": "pool0",
            "fedora/home": "",
        }
        for dev in devs.keys():
            self.assertEqual(lvm2thin.pool_name_from_vg_lv(dev), devs[dev])

    def test_pool_name_from_vg_lv_bad_lv(self):
        lvm2thin = lvm2.Lvm2Thin(log, ConfigParser())
        with self.assertRaises(SnapmCalloutError) as cm:
            lvm2thin.pool_name_from_vg_lv("some/lv")

    def test_pool_free_space(self):
        lvm2thin = lvm2.Lvm2Thin(log, ConfigParser())
        pools = {
            ("fedora", "pool0"): 933940639,
            ("fedora", "pool1"): 1073741824,
            ("fedora", "pool2"): None,
        }
        for pool in pools.keys():
            if pools[pool] is not None:
                self.assertEqual(lvm2thin.pool_free_space(pool[0], pool[1]), pools[pool])
            else:
                with self.assertRaises(SnapmCalloutError) as cm:
                    lvm2thin.pool_free_space(pool[0], pool[1])

    def test_vg_free_space(self):
        lvm2cow = lvm2.Lvm2Cow(log, ConfigParser())
        groups = {
            "fedora": (9097445376, 4096 * 1024),
            "vg_hex": (16903045120, 4096 * 1024),
            "appdata": (0, 4096 * 1024),
            "nosuch": (-1, 0),
        }
        for vg in groups.keys():
            if groups[vg][0] != -1:
                self.assertEqual(lvm2cow.vg_free_space(vg), groups[vg])
            else:
                with self.assertRaises(SnapmCalloutError) as cm:
                    lvm2cow.vg_free_space(vg)

    def test_lvm2cow_discover_snapshots(self):
        lvm2cow = lvm2.Lvm2Cow(log, ConfigParser())
        snapshots = lvm2cow.discover_snapshots()
        # FIXME: hardcoded value based on test data
        self.assertEqual(len(snapshots), 11)

    def test_lvm2thin_discover_snapshots(self):
        lvm2thin = lvm2.Lvm2Thin(log, ConfigParser())
        snapshots = lvm2thin.discover_snapshots()
        # FIXME: hardcoded value based on test data
        self.assertEqual(len(snapshots), 5)

    def test__run_rejects_non_sequence_command(self):
        lvm2cow = lvm2.Lvm2Cow(log, ConfigParser())
        for cmd in ("lvs", b"lvs", Path("/usr/sbin/lvs")):
            with self.subTest(cmd=cmd):
                with self.assertRaises(SnapmPluginError):
                    lvm2cow._run(cmd)

    def test__run_failure_logs_plugin_err(self):
        lvm2cow = lvm2.Lvm2Cow(log, ConfigParser())
        self.addCleanup(set_debug_mask, get_debug_mask())
        set_debug_mask(SNAPM_DEBUG_PLUGIN_ERR)
        cmd = ["sh", "-c", "echo 'no such vg' >&2; exit 5"]
        with self.assertLogs("snapm.manager.plugins._plugin", logging.DEBUG) as cm:
            with self.assertRaises(CalledProcessError):
                lvm2cow._run(cmd, capture_output=True, check=True)
        self.assertEqual(
            [(r.subsystem, r.getMessage()) for r in cm.records],
            [
                (SNAPM_SUBSYSTEM_PLUGIN, f"lvm2-cow: {shlex.join(cmd)}"),
                (
                    SNAPM_SUBSYSTEM_PLUGIN_ERR,
                    f"lvm2-cow: {shlex.join(cmd)} failed: no such vg",
                ),
            ],
        )

    def test__run_failure_without_capture_logs_exit_status(self):
        lvm2cow = lvm2.Lvm2Cow(log, ConfigParser())
        self.addCleanup(set_debug_mask, get_debug_mask())
        set_debug_mask(SNAPM_DEBUG_PLUGIN_ERR)
        cmd = ["sh", "-c", "exit 5"]
        with self.assertLogs("snapm.manager.plugins._plugin", logging.DEBUG) as cm:
            with self.assertRaises(CalledProcessError):
                lvm2cow._run(cmd, capture_output=False, check=True)
        self.assertEqual(
            cm.records[-1].getMessage(),
            f"lvm2-cow: {shlex.join(cmd)} failed: exit status 5",
        )

    def test_revert_snapshot_failure_logs_merge_error(self):
        lvm2cow = lvm2.Lvm2Cow(log, ConfigParser())
        self.addCleanup(set_debug_mask, get_debug_mask())
        set_debug_mask(SNAPM_DEBUG_PLUGIN_ERR)
        cmd = [lvm2.LVCONVERT_CMD, lvm2.LVCONVERT_MERGE, "vg/snap"]
        err = CalledProcessError(5, cmd, stderr=b"merge failed\n")
        with patch("snapm.manager.plugins.lvm2.run", side_effect=err) as mock_run:
            with self.assertLogs("snapm.manager.plugins._plugin", logging.DEBUG) as cm:
                with self.assertRaisesRegex(SnapmCalloutError, "merge failed"):
                    lvm2cow.revert_snapshot("vg/snap")
        # Merge progress goes to the terminal: only stderr is captured.
        kwargs = mock_run.call_args.kwargs
        self.assertFalse(kwargs["capture_output"])
        self.assertEqual(kwargs["stderr"], PIPE)
        self.assertEqual(
            cm.records[-1].getMessage(),
            f"lvm2-cow: {shlex.join(cmd)} failed: merge failed",
        )

    def test_revert_snapshot_logs_merge_warnings(self):
        lvm2cow = lvm2.Lvm2Cow(log, ConfigParser())
        cmd = [lvm2.LVCONVERT_CMD, lvm2.LVCONVERT_MERGE, "vg/snap"]
        result = CompletedProcess(cmd, 0, stderr=b"WARNING: delaying merge\n")
        with patch("snapm.manager.plugins.lvm2.run", return_value=result):
            with self.assertLogs(log, logging.WARNING) as cm:
                lvm2cow.revert_snapshot("vg/snap")
        self.assertEqual(
            cm.records[-1].getMessage(),
            f"{lvm2.LVCONVERT_CMD}: WARNING: delaying merge",
        )

    def test_revert_snapshot_non_utf8_warning(self):
        lvm2cow = lvm2.Lvm2Cow(log, ConfigParser())
        cmd = [lvm2.LVCONVERT_CMD, lvm2.LVCONVERT_MERGE, "vg/snap"]
        result = CompletedProcess(cmd, 0, stderr=b"Ignoring /dev/\xff\xfe\n")
        with patch("snapm.manager.plugins.lvm2.run", return_value=result):
            with self.assertLogs(log, logging.WARNING) as cm:
                # Must not raise UnicodeDecodeError after a successful merge.
                lvm2cow.revert_snapshot("vg/snap")
        self.assertEqual(
            cm.records[-1].getMessage(),
            f"{lvm2.LVCONVERT_CMD}: Ignoring /dev/��",
        )

    def test__stream_text(self):
        cases = [
            (None, ""),
            (b"", ""),
            ("", ""),
            (b" bytes\n", "bytes"),
            (" text\n", "text"),
            (b"bad \xff\n", "bad �"),
        ]
        for stream, expected in cases:
            with self.subTest(stream=stream):
                self.assertEqual(lvm2._stream_text(stream), expected)

    def test__run_text_mode(self):
        lvm2cow = lvm2.Lvm2Cow(log, ConfigParser())
        self.addCleanup(set_debug_mask, get_debug_mask())
        set_debug_mask(SNAPM_DEBUG_PLUGIN_ERR)
        result = lvm2cow._run(
            ["sh", "-c", "echo ok"], capture_output=True, text=True, check=True
        )
        self.assertEqual(result.stdout, "ok\n")
        cmd = ["sh", "-c", "echo 'no such vg' >&2; exit 5"]
        with self.assertLogs("snapm.manager.plugins._plugin", logging.DEBUG) as cm:
            with self.assertRaises(CalledProcessError) as raised:
                lvm2cow._run(cmd, capture_output=True, text=True, check=True)
        self.assertEqual(raised.exception.stderr, "no such vg\n")
        self.assertEqual(
            cm.records[-1].getMessage(),
            f"lvm2-cow: {shlex.join(cmd)} failed: no such vg",
        )

    def test__run_non_utf8_stderr_preserves_error(self):
        lvm2cow = lvm2.Lvm2Cow(log, ConfigParser())
        self.addCleanup(set_debug_mask, get_debug_mask())
        set_debug_mask(SNAPM_DEBUG_PLUGIN_ERR)
        cmd = ["sh", "-c", r"printf 'bad \377\n' >&2; exit 5"]
        with self.assertLogs("snapm.manager.plugins._plugin", logging.DEBUG) as cm:
            with self.assertRaises(CalledProcessError):
                lvm2cow._run(cmd, capture_output=True, check=True)
        self.assertEqual(
            cm.records[-1].getMessage(),
            f"lvm2-cow: {shlex.join(cmd)} failed: bad �",
        )

    def test__run_args_keyword(self):
        lvm2cow = lvm2.Lvm2Cow(log, ConfigParser())
        result = lvm2cow._run(args=["sh", "-c", "echo ok"], capture_output=True)
        self.assertEqual(result.stdout, b"ok\n")
        with self.assertRaises(SnapmPluginError):
            lvm2cow._run(args="lvs")
        with self.assertRaises(SnapmPluginError):
            lvm2cow._run(capture_output=True)


@unittest.skipIf(not have_root(), "requires root privileges")
class Lvm2Tests(unittest.TestCase):
    """
    Test command interfaces with devices
    """

    volumes = ["root"]
    thin_volumes = ["opt"]

    def setUp(self):
        log.debug("Preparing %s", self._testMethodName)
        def cleanup_lvm():
            log.debug("Cleaning up LVM (%s)", self._testMethodName)
            if hasattr(self, "_lvm"):
                self._lvm.destroy()

        self.addCleanup(cleanup_lvm)

        self._lvm = LvmLoopBacked(self.volumes, thin_volumes=self.thin_volumes)

    def test_lvm2cow_create_delete_origin_accounting(self):
        # Verify that origin snapshot counters are properly updated around
        # create/delete operations.

        # Plugin setup
        lvm2cow_plugin = lvm2.Lvm2Cow(log, ConfigParser())
        snapshots = lvm2cow_plugin.discover_snapshots()

        # Create snapshot via Plugin.create_snapshot()
        lvm2cow_plugin.start_transaction()
        lvm2cow_plugin.check_create_snapshot(f"{_VG_NAME}/root", "test", 1721136677, "/", "1%SIZE")
        lvm2cow_plugin.create_snapshot(f"{_VG_NAME}/root", "test", 1721136677, "/", "1%SIZE")
        lvm2cow_plugin.end_transaction()

        # Verify counter set to one
        origin_count = lvm2cow_plugin.origins[f"/dev/{_VG_NAME}/root"]
        self.assertEqual(origin_count, 1)

        # Delete snapshot & verify decrement
        lvm2cow_plugin.delete_snapshot(f"{_VG_NAME}/root-snapset_test_1721136677_-")
        origin_count = lvm2cow_plugin.origins[f"/dev/{_VG_NAME}/root"]
        self.assertEqual(origin_count, 0)

    def test_lvm2thin_create_delete_pool_accounting(self):
        # Verify that pool snapshot counters are properly updated around
        # create/delete operations.

        # Plugin setup
        lvm2thin_plugin = lvm2.Lvm2Thin(log, ConfigParser())
        snapshots = lvm2thin_plugin.discover_snapshots()

        # Create snapshot via Plugin.create_snapshot()
        lvm2thin_plugin.start_transaction()
        lvm2thin_plugin.check_create_snapshot(f"{_VG_NAME}/opt", "test", 1721136677, "/opt", "1%SIZE")
        lvm2thin_plugin.create_snapshot(f"{_VG_NAME}/opt", "test", 1721136677, "/opt", "1%SIZE")
        lvm2thin_plugin.end_transaction()

        # Verify counter incremented
        pool0_count = lvm2thin_plugin.pools[f"{_VG_NAME}/{_THIN_POOL_NAME}"]
        self.assertEqual(pool0_count, 1)

        # Delete snapshot & verify decrement
        lvm2thin_plugin.delete_snapshot(f"{_VG_NAME}/opt-snapset_test_1721136677_-opt")
        pool0_count = lvm2thin_plugin.pools[f"{_VG_NAME}/{_THIN_POOL_NAME}"]
        self.assertEqual(pool0_count, 0)
