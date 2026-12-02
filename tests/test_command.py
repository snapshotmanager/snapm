# Copyright Red Hat
#
# tests/test_command.py - CLI layer tests
#
# This file is part of the snapm project.
#
# SPDX-License-Identifier: Apache-2.0
import unittest
from unittest.mock import MagicMock, patch
import logging
import os
import tempfile

log = logging.getLogger()

import snapm
import snapm.command as command
from snapm.report import ReportOpts
import snapm.manager
import boom

from tests import MockArgs, have_root, BOOT_ROOT_TEST, in_rh_ci

from ._util import LvmLoopBacked, StratisLoopBacked


boom.set_boot_path(BOOT_ROOT_TEST)


class CommandTestsBase(unittest.TestCase):
    def get_main_args(self):
        """
        Return an argument array (in the form of sys.argv) reflecting the
        ``bin/snapm`` command, with verbose logging and debug enabled.

        :returns: A list of command arguments.
        """
        return [os.path.join(os.getcwd(), "bin/snapm")]

    def get_debug_main_args(self):
        """
        Return an argument array (in the form of sys.argv) reflecting the
        ``bin/snapm`` command, with verbose logging and debug enabled.

        :returns: A list of command arguments.
        """
        return self.get_main_args() + ["-vv", "--debug=all"]


class CommandTestsSimple(CommandTestsBase):
    """
    Test command interfaces
    """

    _old_path = None

    def setUp(self):
        log.debug("Preparing %s", self._testMethodName)
        bin_path = os.path.abspath("tests/bin")
        cur_path = os.environ["PATH"]
        self._old_path = cur_path
        os.environ["PATH"] = bin_path + os.pathsep + cur_path

    def tearDown(self):
        log.debug("Tearing down %s", self._testMethodName)
        os.environ["PATH"] = self._old_path

    def test__str_indent(self):
        test_str = "a\nb\nc\nd"
        xstr = "    a\n    b\n    c\n    d"
        output = command._str_indent(test_str, 4)
        self.assertEqual(output, xstr)

    def test__expand_fields_default(self):
        default_fields = "one,two,three"
        xfields = default_fields
        output = command._expand_fields(default_fields, "")
        self.assertEqual(output, xfields)

    def test__expand_fields_add(self):
        default_fields = "one,two,three"
        user_fields = "+four"
        xfields = default_fields + ",four"
        output = command._expand_fields(default_fields, user_fields)
        self.assertEqual(output, xfields)

    def test__expand_fields_replace(self):
        default_fields = "one,two,three"
        user_fields = "four,five,six"
        xfields = user_fields
        output = command._expand_fields(default_fields, user_fields)
        self.assertEqual(output, xfields)

    def test__report_opts_from_args_none(self):
        args = MockArgs()
        xopts = ReportOpts()
        opts = command._report_opts_from_args(args)
        self.assertEqual(opts, xopts)

    def test__report_opts_from_args_no_args(self):
        args = None
        xopts = ReportOpts()
        opts = command._report_opts_from_args(args)
        self.assertEqual(opts, xopts)

    def test__report_opts_from_args(self):
        args = MockArgs()
        args.rows = True
        args.separator = ":"
        args.name_prefixes = True
        args.no_headings = True

        xopts = ReportOpts()
        xopts.columns_as_rows = True
        xopts.separator = ":"
        xopts.field_name_prefix = "SNAPM_"
        xopts.unquoted = False
        xopts.aligned = False
        xopts.headings = False

        opts = command._report_opts_from_args(args)

        self.assertEqual(opts, xopts)

    @unittest.skipIf(not have_root(), "requires root privileges")
    def test__list_cmd_simple(self):
        args = MockArgs()
        command._list_cmd(args)

    @unittest.skipIf(not have_root(), "requires root privileges")
    def test__list_cmd_simple_bad_field(self):
        args = MockArgs()
        args.options = "nosuchfield"
        command._list_cmd(args)

    @unittest.skipIf(not have_root(), "requires root privileges")
    def test__list_cmd_simple_debug(self):
        args = MockArgs()
        args.debug = "all"
        command._list_cmd(args)

    @unittest.skipIf(not have_root(), "requires root privileges")
    def test__list_cmd_simple_debug_bad_field(self):
        args = MockArgs()
        args.debug = "all"
        args.options = "nosuchfield"
        with self.assertRaises(ValueError):
            command._list_cmd(args)

    @unittest.skipIf(not have_root(), "requires root privileges")
    def test__list_cmd_simple_verbose(self):
        args = MockArgs()
        args.verbose = 1
        command._list_cmd(args)

    @unittest.skipIf(not have_root(), "requires root privileges")
    def test__list_cmd_simple_fields(self):
        args = MockArgs()
        args.options = "name,uuid"
        command._list_cmd(args)

    @unittest.skipIf(not have_root(), "requires root privileges")
    def test__list_snapshot_cmd_simple(self):
        args = MockArgs()
        command._snapshot_list_cmd(args)

    @unittest.skipIf(not have_root(), "requires root privileges")
    def test__show_cmd_simple(self):
        args = MockArgs()
        command._show_cmd(args)

    @unittest.skipIf(not have_root(), "requires root privileges")
    def test__show_cmd_simple_verbose(self):
        args = MockArgs()
        args.verbose = 1
        command._show_cmd(args)

    @unittest.skipIf(not have_root(), "requires root privileges")
    def test__show_snapshot_cmd_simple(self):
        args = MockArgs()
        command._snapshot_show_cmd(args)

    @unittest.skipIf(not have_root(), "requires root privileges")
    def test__plugin_list_cmd_simple(self):
        args = MockArgs()
        command._plugin_list_cmd(args)

    @unittest.skipIf(not have_root(), "requires root privileges")
    def test_main_plugin_list(self):
        args = self.get_debug_main_args()
        args += ["plugin", "list"]
        self.assertEqual(command.main(args), 0)

    def test_set_debug_none(self):
        args = MockArgs()
        command.set_debug(args.debug)

    def test_set_debug_single(self):
        from snapm import get_debug_mask, SNAPM_DEBUG_COMMAND

        args = MockArgs()
        args.debug = "command"
        command.set_debug(args.debug)
        self.assertEqual(get_debug_mask(), SNAPM_DEBUG_COMMAND)

    def test_set_debug_list(self):
        from snapm import get_debug_mask, SNAPM_DEBUG_ALL

        args = MockArgs()
        args.debug = "manager,command,report,schedule,mounts,fsdiff,plugin,lvm2,lvm2err"
        command.set_debug(args.debug)
        self.assertEqual(get_debug_mask(), SNAPM_DEBUG_ALL)

    def test_set_debug_all(self):
        from snapm import get_debug_mask, SNAPM_DEBUG_ALL

        args = MockArgs()
        args.debug = "all"
        command.set_debug(args.debug)
        self.assertEqual(get_debug_mask(), SNAPM_DEBUG_ALL)

    def test_set_debug_single_bad(self):
        args = MockArgs()
        args.debug = "nosuch"
        with self.assertRaises(ValueError) as cm:
            command.set_debug(args.debug)

    def test_main_version(self):
        args = self.get_debug_main_args()
        args += ["--version"]
        with self.assertRaises(SystemExit) as cm:
            command.main(args)

    def test_main_too_few_args(self):
        args = self.get_debug_main_args()
        r = command.main(args)
        self.assertEqual(r, 1)

    def test_main_bad_command_type(self):
        args = self.get_debug_main_args()
        args += ["nosuch", "command"]
        with self.assertRaises(SystemExit) as cm:
            command.main(args)

    def test_main_bad_command(self):
        args = self.get_debug_main_args()
        args += ["snapset", "nocommand"]
        with self.assertRaises(SystemExit) as cm:
            command.main(args)

    def test_main_schedule_create_requires_policy_type(self):
        args = self.get_debug_main_args()
        args += [
            "schedule", "create",
            "--keep-days", "7",
            "--calendarspec", "hourly",
            "hourly", "/", "/var",
        ]
        with self.assertRaises(SystemExit) as cm:
            command.main(args)
        self.assertEqual(cm.exception.code, 2)

    def test_main_schedule_create_requires_calendar_spec(self):
        args = self.get_debug_main_args()
        args += [
            "schedule", "create",
            "--keep-days", "7",
            "--policy", "timeline",
            "hourly", "/", "/var",
        ]
        with self.assertRaises(SystemExit) as cm:
            command.main(args)
        self.assertEqual(cm.exception.code, 2)

    def _run_schedule_edit(self, edit_args, debug=True, side_effect=None):
        """
        Run a 'schedule edit' command with the Manager patched out and
        return the status along with the keyword arguments that reached
        ``Scheduler.edit()``.

        The schedule to be edited is a mock named 'hourly' with an
        'hourly' calendar expression.

        :param edit_args: Arguments to follow 'schedule edit'.
        :param debug: Run with debug enabled, so that errors propagate.
        :param side_effect: An optional side effect for Scheduler.edit().
        :returns: A tuple of the command status and the captured kwargs.
        """
        captured = {}

        old_schedule = MagicMock()
        old_schedule.name = "hourly"
        old_schedule.sources = ["/"]
        old_schedule.default_size_policy = None
        old_schedule.calendarspec = "hourly"
        old_schedule.boot = False
        old_schedule.revert = False

        # Mirrors the Scheduler.edit() signature.
        def fake_edit(
            name,
            sources,
            default_size_policy,
            autoindex,
            calendarspec,
            policy,
            **kwargs,
        ):
            captured.update(
                {
                    "name": name,
                    "sources": sources,
                    "default_size_policy": default_size_policy,
                    "autoindex": autoindex,
                    "calendarspec": calendarspec,
                    "policy": policy,
                }
            )
            captured.update(kwargs)
            if side_effect is not None:
                raise side_effect
            schedule = MagicMock()
            schedule.name = name
            schedule.calendarspec = calendarspec
            return schedule

        manager = MagicMock()
        manager.scheduler.find_schedules.return_value = [old_schedule]
        manager.scheduler.edit.side_effect = fake_edit

        args = self.get_debug_main_args() if debug else self.get_main_args()
        args += ["schedule", "edit"] + edit_args

        with patch.object(command, "Manager", return_value=manager):
            with patch.object(command.os, "geteuid", return_value=0):
                status = command.main(args)

        return (status, captured)

    def test_main_schedule_edit_no_calendar_spec_reuses_existing(self):
        """
        Test that omitting -C/--calendarspec from 'schedule edit' retains
        the calendar expression of the existing schedule.
        """
        (status, kwargs) = self._run_schedule_edit(["hourly"])
        self.assertEqual(status, 0)
        self.assertEqual(kwargs["calendarspec"], "hourly")

    def test_main_schedule_edit_empty_calendar_spec_fails(self):
        """
        Test that an empty -C/--calendarspec argument is passed through to
        Scheduler.edit() for validation, and that the resulting
        SnapmArgumentError fails the command rather than raising to the
        caller.
        """
        (status, kwargs) = self._run_schedule_edit(
            ["-C", "", "hourly"],
            debug=False,
            side_effect=snapm.SnapmArgumentError(
                "Editing schedule requires a valid calendar expression"
            ),
        )
        self.assertEqual(status, 1)
        self.assertEqual(kwargs["calendarspec"], "")

    def test_main_schedule_edit_calendar_spec_overrides_existing(self):
        """
        Test that a valid -C/--calendarspec argument overrides the calendar
        expression of the existing schedule.
        """
        (status, kwargs) = self._run_schedule_edit(["-C", "weekly", "hourly"])
        self.assertEqual(status, 0)
        self.assertEqual(kwargs["calendarspec"], "weekly")

    def _run_create(self, create_args, debug=True, side_effect=None):
        """
        Run a 'snapset create' command with the Manager patched out and
        return the status along with the keyword arguments that reached
        ``Manager.create_snapshot_set()``.

        :param create_args: Arguments to follow 'snapset create'.
        :param debug: Run with debug enabled, so that errors propagate.
        :param side_effect: An optional side effect for create_snapshot_set().
        :returns: A tuple of the command status and the captured kwargs.
        """
        captured = {}

        def fake_create(name, sources, **kwargs):
            captured.update(kwargs)
            if side_effect is not None:
                raise side_effect
            snapset = MagicMock()
            snapset.name = name
            snapset.nr_snapshots = len(sources)
            return snapset

        manager = MagicMock()
        manager.create_snapshot_set.side_effect = fake_create

        args = self.get_debug_main_args() if debug else self.get_main_args()
        args += ["snapset", "create"] + create_args

        with patch.object(command, "Manager", return_value=manager):
            with patch.object(command.os, "geteuid", return_value=0):
                status = command.main(args)

        return (status, captured)

    def test_main_create_without_services(self):
        """Test that no --services argument passes services=None."""
        (status, kwargs) = self._run_create(["testset0", "/"])
        self.assertEqual(status, 0)
        self.assertEqual(kwargs["services"], None)

    def test_main_create_with_services(self):
        """Test that --services is split into a list of modifications."""
        (status, kwargs) = self._run_create(
            ["testset0", "/", "--services=foo.service,-bar.service,quux.service"]
        )
        self.assertEqual(status, 0)
        self.assertEqual(
            kwargs["services"], ["foo.service", "-bar.service", "quux.service"]
        )

    def test_main_create_with_single_service(self):
        """Test that a single service unit is passed as a one element list."""
        (status, kwargs) = self._run_create(
            ["testset0", "/", "--services=foo.service"]
        )
        self.assertEqual(status, 0)
        self.assertEqual(kwargs["services"], ["foo.service"])

    def test_main_create_with_leading_removal(self):
        """
        Test that a list beginning with a removal is accepted in the
        '--services=SERVICES' form.
        """
        (status, kwargs) = self._run_create(
            ["testset0", "/", "--services=-bar.service"]
        )
        self.assertEqual(status, 0)
        self.assertEqual(kwargs["services"], ["-bar.service"])

    def test_main_create_with_empty_services(self):
        """
        Test that an empty --services value is treated as no modifications,
        so that an unset variable may be passed by a calling script.
        """
        (status, kwargs) = self._run_create(["testset0", "/", "--services="])
        self.assertEqual(status, 0)
        self.assertEqual(kwargs["services"], None)

    def test_main_create_invalid_services_fails(self):
        """
        Test that a service list rejected by the manager fails the command
        rather than raising to the caller.
        """
        (status, _) = self._run_create(
            ["testset0", "/", "--services=foo"],
            debug=False,
            side_effect=snapm.SnapmArgumentError("Invalid service unit name"),
        )
        self.assertEqual(status, 1)

    @patch("snapm.command.Manager")
    def test_mount_cmd_no_mount_root_passes_none(self, MockManager):
        """Test that omitting --mount-root passes None to mounts.mount()."""
        mock_manager = MockManager.return_value
        mock_snapset = MagicMock()
        mock_manager.find_snapshot_sets.return_value = [mock_snapset]

        args = MockArgs()
        args.name = "testset0"
        args.mount_root = None

        command._mount_cmd(args)
        mock_manager.mounts.mount.assert_called_once_with(
            mock_snapset,
            mount_root=None,
        )

    @patch("snapm.command.Manager")
    def test_mount_cmd_mount_root_passes_through(self, MockManager):
        """Test that --mount-root value is passed through to mounts.mount()."""
        mock_manager = MockManager.return_value
        mock_snapset = MagicMock()
        mock_manager.find_snapshot_sets.return_value = [mock_snapset]

        args = MockArgs()
        args.name = "testset0"
        args.mount_root = "/custom/root"

        command._mount_cmd(args)
        mock_manager.mounts.mount.assert_called_once_with(
            mock_snapset,
            mount_root="/custom/root",
        )

    @patch("snapm.command.Manager")
    def test_umount_cmd_no_mount_root_passes_none(self, MockManager):
        """Test that umount without --mount-root passes None to mounts.umount()."""
        mock_manager = MockManager.return_value
        mock_snapset = MagicMock()
        mock_snapset.name = "testset0"
        mock_manager.find_snapshot_sets.return_value = [mock_snapset]

        args = MockArgs()
        args.name = "testset0"
        args.mount_root = None

        ret = command._umount_cmd(args)
        self.assertEqual(ret, 0)
        mock_manager.mounts.umount.assert_called_once_with(
            mock_snapset,
            mount_root=None,
        )

    @patch("snapm.command.Manager")
    def test_umount_cmd_with_mount_root(self, MockManager):
        """Test that --mount-root value is passed through to mounts.umount()."""
        mock_manager = MockManager.return_value
        mock_snapset = MagicMock()
        mock_snapset.name = "testset0"
        mock_manager.find_snapshot_sets.return_value = [mock_snapset]

        args = MockArgs()
        args.name = "testset0"
        args.mount_root = "/custom/root"

        ret = command._umount_cmd(args)
        self.assertEqual(ret, 0)
        mock_manager.mounts.umount.assert_called_once_with(
            mock_snapset,
            mount_root="/custom/root",
        )

    @patch("snapm.command.Manager")
    def test_umount_cmd_not_mounted_raises(self, MockManager):
        """Test that umount propagates SnapmNotFoundError when not mounted."""
        mock_manager = MockManager.return_value
        mock_snapset = MagicMock()
        mock_snapset.name = "testset0"
        mock_manager.find_snapshot_sets.return_value = [mock_snapset]
        mock_manager.mounts.umount.side_effect = snapm.SnapmNotFoundError(
            "Mount for snapshot set testset0 not found"
        )

        args = MockArgs()
        args.name = "testset0"
        args.mount_root = None

        with self.assertRaises(snapm.SnapmNotFoundError):
            command._umount_cmd(args)

    @patch("snapm.command.Manager")
    def test_exec_cmd_umounts_the_mount_it_made(self, MockManager):
        """Test that exec unmounts by path rather than by snapshot set."""
        mock_manager = MockManager.return_value
        mock_snapset = MagicMock()
        mock_snapset.name = "testset0"
        mock_manager.find_snapshot_sets.return_value = [mock_snapset]

        # Nothing is mounted, so exec mounts the set and must clean up.
        mock_manager.mounts.find_mounts.return_value = []
        mock_mount = MagicMock()
        mock_mount.root = "/run/snapm/mounts/testset0"
        mock_mount.exec.return_value = 0
        mock_manager.mounts.mount.return_value = mock_mount

        args = MockArgs()
        args.name = "testset0"
        args.command = ["true"]

        self.assertEqual(command._exec_cmd(args), 0)
        mock_manager.mounts.umount.assert_called_once_with(
            mock_snapset,
            mount_root="/run/snapm/mounts/testset0",
        )

    @patch("snapm.command.Manager")
    def test_exec_cmd_leaves_a_pre_existing_mount(self, MockManager):
        """Test that exec does not unmount a set that was already mounted."""
        mock_manager = MockManager.return_value
        mock_snapset = MagicMock()
        mock_snapset.name = "testset0"
        mock_manager.find_snapshot_sets.return_value = [mock_snapset]

        pre_existing = MagicMock()
        pre_existing.mounted = True
        mock_manager.mounts.find_mounts.return_value = [pre_existing]
        mock_mount = MagicMock()
        mock_mount.root = "/srv/rescue/testset0"
        mock_mount.exec.return_value = 0
        mock_manager.mounts.mount.return_value = mock_mount

        args = MockArgs()
        args.name = "testset0"
        args.command = ["true"]

        self.assertEqual(command._exec_cmd(args), 0)
        mock_manager.mounts.umount.assert_not_called()


@unittest.skipIf(not have_root(), "requires root privileges")
class CommandTests(CommandTestsBase):
    """
    Test command interfaces with devices
    """

    volumes = ["root"]
    thin_volumes = ["opt"]
    stratis_volumes = ["fs1"]

    def _get_diff_args(self):
        """Helper to generate default diff args for MockArgs."""
        args = MockArgs()
        defaults = {
            'diff_from': 'a', 'diff_to': 'b', 'output_format': ['diff'],
            'cache_mode': 'auto', 'cache_expires': None, 'pretty': False,
            'desc': 'none', 'stat': False, 'options': None, 'color': 'auto',
            'ignore_timestamps': False, 'ignore_permissions': False,
            'ignore_ownership': False, 'content_only': False,
            'include_system_dirs': False, 'include_content_diffs': True,
            'use_magic_file_type': False, 'follow_symlinks': False,
            'max_file_size': 0, 'max_content_diff_size': 2**20,
            'max_content_hash_size': 2**20, 'file_patterns': None,
            'exclude_patterns': None, 'from_path': None, 'quiet': False
        }
        for k, v in defaults.items():
            setattr(args, k, v)
        return args

    def setUp(self):
        log.debug("Preparing %s", self._testMethodName)
        def cleanup_lvm():
            log.debug("Cleaning up LVM (%s)", self._testMethodName)
            if hasattr(self, "_lvm"):
                self._lvm.destroy()

        def cleanup_stratis():
            log.debug("Cleaning up Stratis (%s)", self._testMethodName)
            if hasattr(self, "_stratis"):
                self._stratis.destroy()

        self.addCleanup(cleanup_lvm)
        self.addCleanup(cleanup_stratis)

        self._lvm = LvmLoopBacked(self.volumes, thin_volumes=self.thin_volumes)
        self._stratis = StratisLoopBacked(self.stratis_volumes)

        self.manager = snapm.manager.Manager()

    def mount_points(self):
        return self._lvm.mount_points() + self._stratis.mount_points()

    def test_print_snapsets(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())
        command.print_snapsets(self.manager)
        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_print_snapshots(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())
        command.print_snapshots(self.manager)
        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_show_snapsets(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())
        command.show_snapsets(self.manager)
        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_show_snapsets_with_members(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())
        command.show_snapsets(self.manager, members=True)
        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_show_snapsets_with_selection(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())
        s = snapm.Selection(name="testset0")
        command.show_snapsets(self.manager, selection=s)
        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_show_snapshots(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())
        command.show_snapshots(self.manager)
        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_show_snapshots_json(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())
        command.show_snapshots(self.manager, json=True)
        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_create_snapset(self):
        sset = command.create_snapset(self.manager, "testset0", self.mount_points())
        self.assertEqual(sset.index, snapm.SNAPSET_INDEX_NONE)
        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_create_snapset_default_size_policy(self):
        command.create_snapset(
            self.manager, "testset0", self.mount_points(), size_policy="10%FREE"
        )
        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_create_snapset_per_mount_size_policy_10_free(self):
        mount_specs = [f"{mp}:10%FREE" for mp in self.mount_points()]
        command.create_snapset(self.manager, "testset0", mount_specs)
        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_create_snapset_per_mount_size_policy_100_size(self):
        mount_specs = [f"{mp}:100%SIZE" for mp in self.mount_points()]
        command.create_snapset(self.manager, "testset0", mount_specs)
        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_create_snapset_autoindex(self):
        one = command.create_snapset(self.manager, "hourly", self.mount_points(), autoindex=True)
        two = command.create_snapset(self.manager, "hourly", self.mount_points(), autoindex=True)
        self.assertEqual(one.index, 0)
        self.assertEqual(two.index, 1)
        self.manager.delete_snapshot_sets(snapm.Selection(basename="hourly"))

    def test_create_delete_snapset(self):
        command.create_snapset(self.manager, "testset0", self.mount_points())
        command.delete_snapset(self.manager, snapm.Selection(name="testset0"))

    def test_delete_snapset_ambiguous(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())
        with self.assertRaises(snapm.SnapmInvalidIdentifierError) as cm:
            command.delete_snapset(self.manager, snapm.Selection(nr_snapshots=2))
        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_rename_snapset(self):
        command.create_snapset(self.manager, "testset0", self.mount_points())
        command.rename_snapset(self.manager, "testset0", "testset1")
        sets = self.manager.find_snapshot_sets(snapm.Selection(name="testset1"))
        self.assertEqual(len(sets), 1)
        self.assertEqual(sets[0].name, "testset1")
        self.manager.delete_snapshot_sets(snapm.Selection(name="testset1"))

    def test_main_snapset_create(self):
        args = self.get_debug_main_args()
        args += ["snapset", "create", "testset0"]
        args.extend(self.mount_points())
        self.assertEqual(command.main(args), 0)

        args = [os.path.join(os.getcwd(), "bin/snapm"), "snapset", "delete", "testset0"]
        self.assertEqual(command.main(args), 0)

    def test_main_snapset_create_autoindex(self):
        args = self.get_debug_main_args()
        args += ["snapset", "create", "--autoindex", "testset0"]
        args.extend(self.mount_points())
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["snapset", "delete", "testset0.0"]
        self.assertEqual(command.main(args), 0)

    def test_main_snapset_create_bad_source(self):
        args = self.get_main_args()
        args += ["snapset", "create", "testset0", "/quux"]
        self.assertEqual(command.main(args), 1)

    def test_main_snapset_delete(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())
        args = self.get_debug_main_args()
        args += ["snapset", "delete", "testset0"]
        self.assertEqual(command.main(args), 0)

    def test_main_snapset_rename(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapset", "rename", "testset0", "testset1"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["snapset", "delete", "testset1"]
        self.assertEqual(command.main(args), 0)

    def test_main_snapset_rename_missing_newname(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapset", "rename", "testset0"]
        with self.assertRaises(SystemExit) as cm:
            command.main(args)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapset_split(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())

        to_split = self.mount_points()[0]

        args = self.get_debug_main_args()
        args += ["snapset", "split", "testset0", "testset1", to_split]
        self.assertEqual(command.main(args), 0)

        # Refresh manager context
        self.manager.discover_snapshot_sets()

        # Verify split
        sets = self.manager.find_snapshot_sets(snapm.Selection(name="testset1"))
        self.assertEqual(len(sets), 1)
        self.assertTrue(to_split in sets[0].sources)

    def test_main_snapset_prune(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())

        to_prune = self.mount_points()[0]

        args = self.get_debug_main_args()
        args += ["snapset", "prune", "testset0", to_prune]
        self.assertEqual(command.main(args), 0)

        # Refresh manager context
        self.manager.discover_snapshot_sets()

        # Verify prune
        pruned = self.manager.find_snapshot_sets(snapm.Selection(name="testset0"))[0]
        self.assertFalse(to_prune in pruned.sources)

    def test_main_snapset_list(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapset", "list"]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapset_list_json(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapset", "list", "--json"]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapset_list_verbose(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())

        args = [os.path.join(os.getcwd(), "bin/snapm"), "-v", "snapset", "list"]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapset_list_very_verbose_debug(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())

        args = [
            os.path.join(os.getcwd(), "bin/snapm"),
            "-vv",
            "--debug=all",
            "snapset",
            "list",
        ]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapset_list_bad_debug(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())
        args = [
            os.path.join(os.getcwd(), "bin/snapm"),
            "-vv",
            "--debug=quux",
            "snapset",
            "list",
        ]
        self.assertEqual(command.main(args), 1)
        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapshot_activate(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapshot", "activate"]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapshot_deactivate(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapshot", "deactivate"]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapshot_autoactivate(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapshot", "autoactivate", "--yes"]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapshot_activate_nosuch(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapshot", "activate", "-N", "nosuch"]
        self.assertEqual(command.main(args), 1)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapshot_deactivate_nosuch(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapshot", "deactivate", "-N", "nosuch"]
        self.assertEqual(command.main(args), 1)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapshot_autoactivate_nosuch(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapshot", "autoactivate", "--yes", "nosuch"]
        self.assertEqual(command.main(args), 1)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapset_show(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapset", "show"]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapset_show_identifier_name(self):
        sset = self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapset", "show", sset.name]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapset_show_identifier_uuid(self):
        sset = self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapset", "show", str(sset.uuid)]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapset_show_arg_name(self):
        sset = self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapset", "show", "--name", sset.name]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapset_show_arg_uuid(self):
        sset = self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapset", "show", "--uuid", str(sset.uuid)]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapset_show_arg_uuid_with_identifier(self):
        sset = self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapset", "show", "--uuid", str(sset.uuid), sset.name]
        with self.assertRaises(SystemExit) as cm:
            command.main(args)
        self.assertEqual(cm.exception.code, 2)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapset_show_arg_name_with_identifier(self):
        sset = self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapset", "show", "--name", sset.name, str(sset.uuid)]
        with self.assertRaises(SystemExit) as cm:
            command.main(args)
        self.assertEqual(cm.exception.code, 2)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapset_show_arg_name_and_arg_uuid(self):
        sset = self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapset", "show", "--name", sset.name, "--uuid", str(sset.uuid)]
        with self.assertRaises(SystemExit) as cm:
            command.main(args)
        self.assertEqual(cm.exception.code, 2)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapshot_list(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapshot", "list"]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapshot_show(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapshot", "show"]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapshot_show_identifier_name(self):
        sset = self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapshot", "show", sset.name]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapshot_show_identifier_uuid(self):
        sset = self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapshot", "show", str(sset.uuid)]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapshot_show_arg_name(self):
        sset = self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapshot", "show", "--name", sset.name]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapshot_show_arg_uuid(self):
        sset = self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapshot", "show", "--uuid", str(sset.uuid)]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapshot_show_arg_uuid_with_identifier(self):
        sset = self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapshot", "show", "--uuid", str(sset.uuid), sset.name]
        with self.assertRaises(SystemExit) as cm:
            command.main(args)
        self.assertEqual(cm.exception.code, 2)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapshot_show_arg_name_with_identifier(self):
        sset = self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapshot", "show", "--name", sset.name, str(sset.uuid)]
        with self.assertRaises(SystemExit) as cm:
            command.main(args)
        self.assertEqual(cm.exception.code, 2)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapshot_show_arg_name_and_arg_uuid(self):
        sset = self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapshot", "show", "--name", sset.name, "--uuid", str(sset.uuid)]
        with self.assertRaises(SystemExit) as cm:
            command.main(args)
        self.assertEqual(cm.exception.code, 2)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapset_activate(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapset", "activate"]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapset_deactivate(self):
        self.manager.create_snapshot_set("testset0", self._lvm.mount_points())

        args = self.get_debug_main_args()
        args += ["snapset", "deactivate"]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapset_autoactivate(self):
        self.manager.create_snapshot_set("testset0", self.mount_points())

        args = self.get_debug_main_args()
        args += ["snapset", "autoactivate", "--yes"]
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))

    def test_main_snapset_resize(self):
        self.manager.create_snapshot_set("testset0", [self.mount_points()[0] + ":10%SIZE"])

        args = self.get_debug_main_args()
        args += ["snapset", "resize", "--size-policy", "100%SIZE", "testset0"]
        self.assertEqual(command.main(args), 0)

    def test_main_snapset_revert(self):
        # Revert is only supported on LVM2: don't include Stratis in the test.
        origin_file = "root/origin"
        snapshot_file = "root/snapshot"
        testset = "testset0"

        # Create files in the origin volume and post-snapshot
        self._lvm.touch_path(origin_file)
        self.manager.create_snapshot_set(testset, self.mount_points())
        self._lvm.touch_path(snapshot_file)

        # Test that the origin and snapshot files both exist
        self.assertEqual(self._lvm.test_path(origin_file), True)
        self.assertEqual(self._lvm.test_path(snapshot_file), True)

        # Start revert the snapshot set
        args = self.get_debug_main_args()
        args += ["snapset", "revert", testset]
        self.assertEqual(command.main(args), 0)

        # Unmount the set, deactivate/reactivate and re-mount
        self._lvm.umount_all()
        self._lvm.deactivate()
        self._lvm.activate()
        self._lvm.mount_all()

        self._stratis.umount_all()
        self._stratis.stop_pool()
        self._stratis.start_pool()
        self._stratis.mount_all()

        # Test that only the origin file exists
        self.assertEqual(self._lvm.test_path(origin_file), True)
        self.assertEqual(self._lvm.test_path(snapshot_file), False)

    def test_main_snapset_revert_by_uuid(self):
        # Revert is only supported on LVM2: don't include Stratis in the test.
        origin_file = "root/origin"
        snapshot_file = "root/snapshot"
        testset = "testset0"

        # Create files in the origin volume and post-snapshot
        self._lvm.touch_path(origin_file)
        sset = self.manager.create_snapshot_set(testset, self.mount_points())
        self._lvm.touch_path(snapshot_file)

        # Test that the origin and snapshot files both exist
        self.assertEqual(self._lvm.test_path(origin_file), True)
        self.assertEqual(self._lvm.test_path(snapshot_file), True)

        # Start revert the snapshot set
        args = self.get_debug_main_args()
        args += ["snapset", "revert", str(sset.uuid)]
        self.assertEqual(command.main(args), 0)

        # Unmount the set, deactivate/reactivate and re-mount
        self._lvm.umount_all()
        self._lvm.deactivate()
        self._lvm.activate()
        self._lvm.mount_all()

        self._stratis.umount_all()
        self._stratis.stop_pool()
        self._stratis.start_pool()
        self._stratis.mount_all()

        # Test that only the origin file exists
        self.assertEqual(self._lvm.test_path(origin_file), True)
        self.assertEqual(self._lvm.test_path(snapshot_file), False)

    def test_main_snapset_revert_no_name_or_uuid(self):
        args = self.get_main_args()
        args += ["snapset", "revert"]
        self.assertEqual(command.main(args), 1)

    def test_main_schedule_create_delete_uppercase_variants(self):
        for p in ["ALL", "COUNT", "AGE", "TIMELINE"]:
            name = f"hourly-{p.lower()}"
            with self.subTest(policy=p):
                args = self.get_debug_main_args()
                args += ["schedule", "create", "--policy-type", p, "--calendarspec", "hourly", name]
                if p == "COUNT":
                    args.extend(["--keep-count", "1"])
                elif p == "AGE":
                    args.extend(["--keep-days", "1"])
                elif p == "TIMELINE":
                    args.extend(["--keep-daily", "1"])
                args.extend(self.mount_points())
                self.assertEqual(command.main(args), 0)

                args = self.get_debug_main_args()
                args += ["schedule", "delete", name]
                self.assertEqual(command.main(args), 0)

    def test_main_schedule_create_show_list_gc_delete_ALL(self):
        args = self.get_debug_main_args()
        args += [
            "schedule",
            "create",
            "--policy-type",
            "all",
            "--calendarspec",
            "hourly",
            "hourly",
        ]
        args.extend(self.mount_points())
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "show", "hourly"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "show", "--json", "hourly"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "list"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "gc", "--config", "hourly"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "delete", "hourly"]
        self.assertEqual(command.main(args), 0)

    def test_main_schedule_create_show_list_gc_delete_COUNT(self):
        args = self.get_debug_main_args()
        args += [
            "schedule",
            "create",
            "--policy-type",
            "count",
            "--keep-count",
            "2",
            "--calendarspec",
            "hourly",
            "hourly",
        ]
        args.extend(self.mount_points())
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "show", "hourly"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "show", "--json", "hourly"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "list"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "gc", "--config", "hourly"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "delete", "hourly"]
        self.assertEqual(command.main(args), 0)

    def test_main_schedule_create_show_list_gc_delete_AGE(self):
        args = self.get_debug_main_args()
        args += [
            "schedule",
            "create",
            "--policy-type",
            "age",
            "--keep-weeks",
            "4",
            "--calendarspec",
            "hourly",
            "hourly",
        ]
        args.extend(self.mount_points())
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "show", "hourly"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "show", "--json", "hourly"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "list"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "gc", "--config", "hourly"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "delete", "hourly"]
        self.assertEqual(command.main(args), 0)

    def test_main_schedule_create_show_list_gc_delete_TIMELINE(self):
        args = self.get_debug_main_args()
        args += [
            "schedule",
            "create",
            "--policy-type",
            "timeline",
            "--keep-monthly",
            "6",
            "--keep-weekly",
            "4",
            "--keep-daily",
            "7",
            "--calendarspec",
            "hourly",
            "hourly",
        ]
        args.extend(self.mount_points())
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "show", "hourly"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "show", "--json", "hourly"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "list"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "gc", "--config", "hourly"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "delete", "hourly"]
        self.assertEqual(command.main(args), 0)

    def test_main_schedule_create_disable_enable_delete(self):
        args = self.get_debug_main_args()
        args += [
            "schedule",
            "create",
            "--policy-type",
            "count",
            "--keep-count",
            "2",
            "--calendarspec",
            "hourly",
            "hourly",
        ]
        args.extend(self.mount_points())
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "disable", "hourly"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "enable", "hourly"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "delete", "hourly"]
        self.assertEqual(command.main(args), 0)

    def test_main_schedule_create_scheduled_delete(self):
        args = self.get_debug_main_args()
        args += [
            "schedule",
            "create",
            "--policy-type",
            "count",
            "--keep-count",
            "2",
            "--calendarspec",
            "hourly",
            "hourly",
        ]
        args.extend(self.mount_points())
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["snapset", "create-scheduled", "--config", "hourly"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["schedule", "delete", "hourly"]
        self.assertEqual(command.main(args), 0)

        args = self.get_debug_main_args()
        args += ["snapset", "delete", "hourly.0"]
        self.assertEqual(command.main(args), 0)

    @unittest.skipIf(in_rh_ci(), "Tests running in RH CI pipeline")
    def test_main_snapset_diff(self):
        """Test 'snapm snapset diff' command."""
        self.manager.create_snapshot_set("testset0", self.mount_points())
        self.manager.create_snapshot_set("testset1", self.mount_points())

        # Diff against self (should fail)
        args = self.get_debug_main_args()
        args += ["snapset", "diff", "testset0", "testset0"]
        self.assertEqual(command.main(args), 1)

        # Diff against running system (valid)
        # Note: This will actually run a diff.
        args = self.get_debug_main_args()
        args += [
            "snapset",
            "diff",
            "--no-content-diff",
            "--cache-mode",
            "never",
            "testset0",
            "testset1",
            "-s",
            "/quux"
        ]

        # We expect 0, but if something changes on the live system it's still 0 (success)
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))
        self.manager.delete_snapshot_sets(snapm.Selection(name="testset1"))

    @unittest.skipIf(in_rh_ci(), "Tests running in RH CI pipeline")
    def test_main_snapset_diffreport(self):
        """Test 'snapm snapset diffreport' command."""
        self.manager.create_snapshot_set("testset0", self.mount_points())
        self.manager.create_snapshot_set("testset1", self.mount_points())

        # Diff against self (should fail)
        args = self.get_debug_main_args()
        args += ["snapset", "diffreport", "testset0", "testset0"]
        self.assertEqual(command.main(args), 1)

        # Diff against running system (valid)
        # Note: This will actually run a diffreport.
        args = self.get_debug_main_args()
        args += [
            "snapset",
            "diffreport",
            "--no-content-diff",
            "--cache-mode",
            "never",
            "testset0",
            "testset1",
            "-s",
            "/quux"
        ]

        # We expect 0, but if something changes on the live system it's still 0 (success)
        self.assertEqual(command.main(args), 0)

        self.manager.delete_snapshot_sets(snapm.Selection(name="testset0"))
        self.manager.delete_snapshot_sets(snapm.Selection(name="testset1"))

    @patch("snapm.command.diff_snapsets")
    def test__diff_cmd_success(self, mock_diff):
        """Test _diff_cmd success path."""
        args = self._get_diff_args()

        # Mock result behavior
        mock_res = MagicMock()
        mock_res.diff.return_value = "diff output"
        mock_diff.return_value = mock_res

        ret = command._diff_cmd(args)
        self.assertEqual(ret, 0)
        mock_diff.assert_called()

    def test__diff_cmd_validation_errors(self):
        """Test _diff_cmd argument validation errors."""
        args = self._get_diff_args()

        # Error: same source and dest
        args.diff_to = "a"
        self.assertEqual(command._diff_cmd(args), 1)
        args.diff_to = "b" # reset

        # Error: pretty without json
        args.pretty = True
        args.output_format = ["tree"]
        self.assertEqual(command._diff_cmd(args), 1)
        args.pretty = False

        # Error: desc without tree
        args.desc = "short"
        args.output_format = ["json"]
        self.assertEqual(command._diff_cmd(args), 1)

    @patch("snapm.command.diff_snapsets")
    def test__diffreport_cmd(self, mock_diff):
        """Test _diffreport_cmd success path."""
        args = self._get_diff_args()
        # Add report specific args
        args.json = False
        args.rows = False
        args.separator = None
        args.name_prefixes = False
        args.no_headings = False
        args.sort = None
        args.debug = None

        mock_diff.return_value = MagicMock(spec=command.FsDiffResults)

        ret = command._diffreport_cmd(args)
        self.assertEqual(ret, 0)

    @patch("snapm.command.edit_schedule")
    def test__schedule_edit_cmd(self, mock_edit):
        """Test _schedule_edit_cmd."""
        args = MockArgs()
        args.schedule_name = "sched1"
        args.sources = ["/mnt"]
        args.size_policy = "10%"
        args.autoindex = True
        args.calendarspec = "daily"
        args.policy_type = "count"
        args.keep_count = 5
        args.bootable = False
        args.revert = False
        args.json = False

        mock_edit.return_value = MagicMock()
        ret = command._schedule_edit_cmd(args)
        self.assertEqual(ret, 0)
        mock_edit.assert_called()
