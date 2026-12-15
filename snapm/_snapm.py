# Copyright Red Hat
#
# snapm/_snapm.py - Snapshot Manager global definitions
#
# This file is part of the snapm project.
#
# SPDX-License-Identifier: Apache-2.0
"""
Global definitions for the top-level snapm package.
"""

from typing import Dict, List, Optional, TextIO, Tuple, Union, TYPE_CHECKING
from abc import ABC, abstractmethod
from uuid import UUID, uuid5
from datetime import datetime
from stat import S_ISBLK, S_ISDIR, S_ISLNK
from enum import Enum
import collections
import subprocess
import logging
import weakref
import string
import json
import math
import sys
import re
import os

if TYPE_CHECKING:
    from .progress import ProgressBase, ThrobberBase

_log = logging.getLogger("snapm")

_log_debug = _log.debug
_log_info = _log.info
_log_warn = _log.warning
_log_error = _log.error

# Snapm debugging subsystem mask (legacy interface)
SNAPM_DEBUG_MANAGER = 1
SNAPM_DEBUG_COMMAND = 2
SNAPM_DEBUG_REPORT = 4
SNAPM_DEBUG_SCHEDULE = 8
SNAPM_DEBUG_MOUNTS = 16
SNAPM_DEBUG_FSDIFF = 32
SNAPM_DEBUG_PLUGIN = 64
SNAPM_DEBUG_ALL = (
    SNAPM_DEBUG_MANAGER
    | SNAPM_DEBUG_COMMAND
    | SNAPM_DEBUG_REPORT
    | SNAPM_DEBUG_SCHEDULE
    | SNAPM_DEBUG_MOUNTS
    | SNAPM_DEBUG_FSDIFF
    | SNAPM_DEBUG_PLUGIN
)

# Snapm debugging subsystem names
SNAPM_SUBSYSTEM_MANAGER = "snapm.manager"
SNAPM_SUBSYSTEM_COMMAND = "snapm.command"
SNAPM_SUBSYSTEM_REPORT = "snapm.report"
SNAPM_SUBSYSTEM_SCHEDULE = "snapm.schedule"
SNAPM_SUBSYSTEM_MOUNTS = "snapm.mounts"
SNAPM_SUBSYSTEM_FSDIFF = "snapm.fsdiff"
SNAPM_SUBSYSTEM_PLUGIN = "snapm.plugin"

_DEBUG_MASK_TO_SUBSYSTEM = {
    SNAPM_DEBUG_MANAGER: SNAPM_SUBSYSTEM_MANAGER,
    SNAPM_DEBUG_COMMAND: SNAPM_SUBSYSTEM_COMMAND,
    SNAPM_DEBUG_REPORT: SNAPM_SUBSYSTEM_REPORT,
    SNAPM_DEBUG_SCHEDULE: SNAPM_SUBSYSTEM_SCHEDULE,
    SNAPM_DEBUG_MOUNTS: SNAPM_SUBSYSTEM_MOUNTS,
    SNAPM_DEBUG_FSDIFF: SNAPM_SUBSYSTEM_FSDIFF,
    SNAPM_DEBUG_PLUGIN: SNAPM_SUBSYSTEM_PLUGIN,
}

_debug_subsystems = set()

# Registry of active progress instances: uses a WeakSet so we don't prevent
# garbage collection.
_active_progress: weakref.WeakSet = weakref.WeakSet()

#: Top-level state directory: managed by systemd/tmpfiles.d/snapm.conf
SNAPM_RUNTIME_DIR = "/run/snapm"

NAMESPACE_SNAPSHOT_SET = UUID("{952f0e38-24a1-406d-adf6-0e9fb3c707d8}")
NAMESPACE_SNAPSHOT = UUID("{c17d07c7-1482-43b7-9b3c-12d490622d93}")

_SIZE_RE = re.compile(r"^(?P<size>[0-9]+)(?P<units>([KMGTPEZkmgtpez]i{,1})?[Bb]{,1})$")

#: All suffixes are expressed in powers of two.
_SIZE_SUFFIXES = {
    "B": 1,
    "K": 2**10,
    "M": 2**20,
    "G": 2**30,
    "T": 2**40,
    "P": 2**50,
    "E": 2**60,
    "Z": 2**70,
}

SECTOR_SIZE = 512

ETC_FSTAB = "/etc/fstab"

#: Path to the mount table for the calling process
PROC_MOUNTINFO = "/proc/self/mountinfo"

#: Path to the userspace mount table maintained by libmount
RUN_MOUNT_UTAB = "/run/mount/utab"

DEFAULT_PERCENT_USED = 200.0
DEFAULT_PERCENT_SIZE = 25.0

# Constants for SnapshotSet property names
SNAPSET_NAME = "SnapsetName"
SNAPSET_BASENAME = "Basename"
SNAPSET_INDEX = "Index"
SNAPSET_SOURCES = "Sources"
SNAPSET_MOUNT_POINTS = "MountPoints"
SNAPSET_DEVICES = "Devices"
SNAPSET_NR_SNAPSHOTS = "NrSnapshots"
SNAPSET_TIME = "Time"
SNAPSET_TIMESTAMP = "Timestamp"
SNAPSET_UUID = "UUID"
SNAPSET_STATUS = "Status"
SNAPSET_AUTOACTIVATE = "Autoactivate"
SNAPSET_MOUNTED = "Mounted"
SNAPSET_ORIGIN_MOUNTED = "OriginMounted"
SNAPSET_MOUNT_ROOT = "MountRoot"
SNAPSET_BOOTABLE = "Bootable"
SNAPSET_BOOT_ENTRIES = "BootEntries"
SNAPSET_SNAPSHOT_ENTRY = "SnapshotEntry"
SNAPSET_REVERT_ENTRY = "RevertEntry"
SNAPSET_CATEGORIES = "Categories"
SNAPSET_SNAPSHOTS = "Snapshots"

# Constants for Snapshot property names
SNAPSHOT_NAME = "Name"
SNAPSHOT_BASENAME = "Basename"
SNAPSHOT_INDEX = "Index"
SNAPSHOT_ORIGIN = "Origin"
SNAPSHOT_SOURCE = "Source"
SNAPSHOT_MOUNT_POINT = "MountPoint"
SNAPSHOT_PROVIDER = "Provider"
SNAPSHOT_UUID = "UUID"
SNAPSHOT_STATUS = "Status"
SNAPSHOT_SIZE = "Size"
SNAPSHOT_FREE = "Free"
SNAPSHOT_SIZE_BYTES = "SizeBytes"
SNAPSHOT_FREE_BYTES = "FreeBytes"
SNAPSHOT_AUTOACTIVATE = "Autoactivate"
SNAPSHOT_DEV_PATH = "DevicePath"

# Constants for Snapshot and SnapshotSet property values
SNAPSET_INDEX_NONE = -1
SNAPSHOT_INDEX_NONE = -1

# Constant for snapshot set time categories
SNAPSET_TIMELINE_CATEGORIES = (
    "yearly",
    "quarterly",
    "monthly",
    "weekly",
    "daily",
    "hourly",
)

_ASCII_LETTERS_AND_DIGITS = (
    string.ascii_lowercase + string.ascii_uppercase + string.digits
)

# Constant for allow-listed name characters
SNAPM_VALID_NAME_CHARS = set(_ASCII_LETTERS_AND_DIGITS + "+_.-")

SNAPM_SCHEDULE_VALID_NAME_CHARS = set(_ASCII_LETTERS_AND_DIGITS + r"\:-_.")

#: Location of the meminfo file in procfs
_PROC_MEMINFO: str = "/proc/meminfo"

#: Location of the self/status file in procfs
_PROC_SELF_STATUS: str = "/proc/self/status"


def get_current_rss() -> int:
    """
    Return the running process's current VmRSS value in bytes.

    :returns: VmRSS read from `/proc/self/status` as an integer byte value,
              or 0 meaning "VmRSS unavailable".
    :type: ``int``
    """
    try:
        with open(_PROC_SELF_STATUS, "r", encoding="utf8") as fp:
            for line in fp.readlines():
                if line.startswith("VmRSS"):
                    try:
                        _, vmrss_str, _ = line.split()
                        return int(vmrss_str) * 2**10
                    except ValueError as err:
                        _log_debug(
                            "Could not parse %s line '%s': %s",
                            _PROC_SELF_STATUS,
                            line,
                            err,
                        )
    except OSError as err:
        _log_warn("Could not read %s: %s", _PROC_SELF_STATUS, err)
    return 0


def get_total_memory() -> int:
    """
    Return the total physical memory available to the system, excluding swap,
    in bytes, or 0 meaning "MemTotal" unavailable.

    :returns: Total physical RAM in bytes.
    :rtype: ``int``
    """
    try:
        with open(_PROC_MEMINFO, "r", encoding="utf8") as fp:
            for line in fp.readlines():
                if line.startswith("MemTotal"):
                    try:
                        _, memtotal_str, _ = line.split()
                        return int(memtotal_str) * 2**10
                    except ValueError as err:
                        _log_debug(
                            "Could not parse %s line '%s': %s", _PROC_MEMINFO, line, err
                        )
    except OSError as err:
        _log_warn("Could not read %s: %s", _PROC_MEMINFO, err)
    return 0


class SubsystemFilter(logging.Filter):
    """
    Filters DEBUG records based on a set of enabled subsystem names.
    Non-DEBUG records or DEBUG records without a 'subsystem' attribute
    are always passed through.
    """

    def __init__(self, name=""):
        super().__init__(name)
        self.enabled_subsystems = set(_debug_subsystems)

    def filter(self, record):
        """
        Filter log records based on subsystem and debug level.

        Always passes non-DEBUG records. DEBUG records are filtered
        based on whether their subsystem is in the enabled subsystems set.

        :param record: The log record to filter.
        :type record: ``logging.LogRecord``
        :returns: ``True`` if the record should be logged, ``False`` otherwise.
        :rtype: ``bool``
        """
        # Always pass non-DEBUG messages.
        if record.levelno != logging.DEBUG:
            return True

        # Always pass DEBUG messages that aren't for a specific subsystem.
        if not hasattr(record, "subsystem"):
            return True

        # For subsystem-specific DEBUG messages, check if the subsystem is enabled.
        return record.subsystem in self.enabled_subsystems

    def set_debug_subsystems(self, subsystems):
        """Sets the collection of subsystems to allow."""
        self.enabled_subsystems = set(subsystems)


def get_debug_mask():
    """
    Return the current debug mask for the ``snapm`` package.

    :returns: The current debug mask value
    :rtype: int
    """
    enabled_subsystems = set(_debug_subsystems)
    snapm_log = logging.getLogger("snapm")

    for handler in snapm_log.handlers:
        for f in handler.filters:
            if isinstance(f, SubsystemFilter):
                enabled_subsystems.update(f.enabled_subsystems)

    mask_map = {v: k for k, v in _DEBUG_MASK_TO_SUBSYSTEM.items()}
    mask = 0
    for subsystem_name in enabled_subsystems:
        mask |= mask_map.get(subsystem_name, 0)
    return mask


def set_debug_mask(mask):
    """
    Set the debug mask for the ``snapm`` package.

    :param mask: the logical OR of the ``SNAPM_DEBUG_*``
                 values to log.
    :rtype: None
    """
    # pylint: disable=global-statement
    global _debug_subsystems

    if mask < 0 or mask > SNAPM_DEBUG_ALL:
        raise ValueError(f"Invalid snapm debug mask: {mask}")

    enabled_subsystems = []
    for flag, subsystem_name in _DEBUG_MASK_TO_SUBSYSTEM.items():
        if mask & flag:
            enabled_subsystems.append(subsystem_name)

    snapm_log = logging.getLogger("snapm")
    for handler in snapm_log.handlers:
        for f in handler.filters:
            if isinstance(f, SubsystemFilter):
                f.set_debug_subsystems(enabled_subsystems)

    _debug_subsystems = set(enabled_subsystems)


def register_progress(progress: Union["ProgressBase", "ThrobberBase"]):
    """Register a progress instance for log coordination."""
    _active_progress.add(progress)
    progress.registered = True


def unregister_progress(progress: Union["ProgressBase", "ThrobberBase"]):
    """Unregister a progress instance."""
    _active_progress.discard(progress)
    progress.registered = False


def notify_log_output(stream: TextIO):
    """
    Notify progress instances that log output is about to occur on ``stream``.

    Called by ``ProgressAwareHandler`` before emitting a record.

    :param stream: The stream that will receive output.
    :type stream: ``TextIO``
    """
    if stream not in (sys.stdout, sys.stderr):
        return
    # Only reset if progress is writing to sys.stdout or sys.stderr
    for progress in list(_active_progress):
        if hasattr(progress, "reset_position"):
            progress.reset_position()


class ProgressAwareHandler(logging.StreamHandler):
    """
    A logging handler that coordinates with active Progress instances.

    After emitting a log record, notifies any Progress instances writing
    to the same stream so they can avoid erasing the log message.
    """

    def __init__(self, stream: Optional[TextIO] = None, **kwargs):
        super().__init__(stream=stream or sys.stderr, **kwargs)

    def emit(self, record):
        """
        Emit a log record with progress coordination.

        Notifies active progress indicators before emitting the record
        so they can update their output to avoid being overwritten.

        :param record: The log record to emit.
        :type record: ``logging.LogRecord``
        :rtype: None
        """
        try:
            # Notify before logging so that the progress subsystem can erase
            # its last output before the logging message is printed.
            notify_log_output(self.stream)
            msg = self.format(record)
            self.stream.write(msg + "\n")
            self.stream.flush()
        except Exception:  # pylint: disable=broad-exception-caught
            self.handleError(record)


#
# Snapm exception types
#


class SnapmError(Exception):
    """
    Base class for snapshot manager errors.
    """


class SnapmSystemError(SnapmError):
    """
    An error when calling the operating system.
    """


class SnapmCalloutError(SnapmError):
    """
    An error calling out to an external program.
    """


class SnapmNoSpaceError(SnapmError):
    """
    Insufficient space is available for the requested operation.
    """


class SnapmNoProviderError(SnapmError):
    """
    No snapshot provider plugin was found.
    """


class SnapmSizePolicyError(SnapmError):
    """
    An invalid size policy was specified.
    """


class SnapmExistsError(SnapmError):
    """Base class for errors raised when a named resource already exists.

    :param name: The name of the conflicting resource.
    :param msg: Optional custom message. When omitted, a default message is
        generated from *name*.
    """

    _default_template = "Resource named {name!r} already exists"

    def __init__(self, name: str, msg: Optional[str] = None) -> None:
        self.name = name
        super().__init__(
            msg if msg is not None else self._default_template.format(name=name)
        )


class SnapmSnapsetExistsError(SnapmExistsError):
    """Raised when a snapshot set with the given name already exists.

    :param name: The snapshot set name that already exists.
    """

    _default_template = "Snapshot set named {name!r} already exists"

    def __init__(self, name: str) -> None:
        self.snapset_name = name
        super().__init__(name)


class SnapmScheduleExistsError(SnapmExistsError):
    """Raised when a schedule with the given name already exists.

    :param name: The schedule name that already exists.
    """

    _default_template = "Schedule named {name!r} already exists"

    def __init__(self, name: str) -> None:
        self.schedule_name = name
        super().__init__(name)


class SnapmBootEntryExistsError(SnapmExistsError):
    """Raised when a boot entry already exists for the given snapshot set.

    :param name: The snapshot set name whose boot entry already exists.
    """

    _default_template = "Boot entry already associated with snapshot set {name!r}"

    def __init__(self, name: str) -> None:
        self.snapset_name = name
        super().__init__(name)


class SnapmRevertEntryExistsError(SnapmExistsError):
    """Raised when a revert entry already exists for the given snapshot set.

    :param name: The snapshot set name whose revert entry already exists.
    """

    _default_template = "Revert entry already associated with snapshot set {name!r}"

    def __init__(self, name: str) -> None:
        self.snapset_name = name
        super().__init__(name)


class SnapmBusyError(SnapmError):
    """
    A resource needed by the current command is already in use: for e.g.
    a snapshot merge is in progress for a previous snapshot set.
    """


class SnapmPathError(SnapmError):
    """
    An invalid path was supplied, for example attempting to snapshot
    something that is not a mount point or block device.
    """


class SnapmNotFoundError(SnapmError):
    """
    The requested object does not exist.
    """


class SnapmInvalidIdentifierError(SnapmError):
    """
    An invalid identifier was given.
    """


class SnapmParseError(SnapmError):
    """
    An error parsing user input.
    """


class SnapmPluginError(SnapmError):
    """
    An error performing an action via a plugin.
    """


class SnapmStateError(SnapmError):
    """
    The status of an object does not allow an operation to proceed.
    """


class SnapmRecursionError(SnapmError):
    """
    A snapshot set source corresponds to a snapshot of another snapshot
    set.
    """


class SnapmArgumentError(SnapmError):
    """
    An invalid argument was passed to a snapshot manager API call.
    """


class SnapmSystemdError(SnapmError):
    """
    An error manipulating systemd units.
    """


class SnapmSystemdPendingError(SnapmSystemdError):
    """
    A systemd job was accepted but its completion could not be confirmed,
    either because the wait for the expected unit state timed out, or because
    the unit state could not be obtained.

    The job remains queued and may complete at any time: callers that need to
    undo the requested state change must do so even though the wait failed.
    """


class SnapmTimerError(SnapmError):
    """
    An error manipulating systemd timers.
    """


class SnapmLimitError(SnapmError):
    """
    A configured resource limit would be exceeded.
    """


class SnapmMountError(SnapmError):
    """
    An error performing a mount operation.
    """

    def __init__(self, what: str, where: str, status: int, stderr: str):
        """
        Initialise a new ``SnapmMountError`` exception.

        :param what: The source for the failed mount operation.
        :param where: The intended mount point of the operation.
        :param status: The exit status of the mount(8) program.
        :param stderr: The error message from mount(8).
        """
        self.what, self.where, self.status, self.stderr = what, where, status, stderr
        msg = f"Failed to mount {what} to {where} (status={status}): {stderr}"
        super().__init__(msg)


class SnapmUmountError(SnapmError):
    """
    An error performing an unmount operation.
    """

    def __init__(self, where: str, status: int, stderr: str):
        """
        Initialise a new ``SnapmUmountError`` exception.

        :param where: The mount point for the failed umount operation.
        :param status: The exit status of the umount(8) program.
        :param stderr: The error message from umount(8).
        """
        self.where, self.status, self.stderr = where, status, stderr
        msg = f"Failed to unmount {where} (status={status}): {stderr}"
        super().__init__(msg)


#
# Selection criteria class
#


# pylint: disable=too-many-instance-attributes
class Selection:
    """
    Selection criteria for snapshot sets and snapshots.
    """

    # Snapshot set fields
    name = None
    uuid = None
    basename = None
    index = None
    timestamp = None
    nr_snapshots = None
    mount_points = None

    # Snapshot fields
    origin = None
    mount_point = None
    snapshot_name = None
    snapshot_uuid = None

    # Schedule fields
    sched_name: Union[None, str] = None
    sched_sources: Union[None, str] = None
    sched_default_size_policy: Union[None, str] = None
    sched_autoindex: Union[None, bool] = None
    sched_gc_type: Union[None, str] = None
    sched_gc_params: Union[None, str] = None
    sched_enabled: Union[None, bool] = None
    sched_running: Union[None, bool] = None
    sched_calendarspec: Union[None, str] = None

    snapshot_set_attrs = [
        "name",
        "uuid",
        "basename",
        "index",
        "timestamp",
        "nr_snapshots",
        "mount_points",
    ]

    snapshot_attrs = [
        "origin",
        "mount_point",
        "snapshot_name",
        "snapshot_uuid",
    ]

    schedule_attrs = [
        "sched_name",
        "sched_sources",
        "sched_default_size_policy",
        "sched_autoindex",
        "sched_gc_type",
        "sched_gc_params",
        "sched_enabled",
        "sched_running",
        "sched_calendarspec",
    ]

    all_attrs = snapshot_set_attrs + snapshot_attrs + schedule_attrs

    def __str__(self):
        """
        Format this ``Selection`` object as a human readable string.

        :returns: A human readable string representation of this
                  Selection object
        :rtype: string
        """
        all_attrs = self.all_attrs
        attrs = [attr for attr in all_attrs if self.__attr_has_value(attr)]
        strval = ""
        tail = ", "
        for attr in sorted(set(attrs)):
            strval += f"{attr}='{getattr(self, attr)}'{tail}"
        return strval.rstrip(tail)

    def __repr__(self):
        """
        Format this ``Selection`` object as a machine readable string.

        The returned string may be passed to the Selection
        initialiser to duplicate the original Selection.

        :returns: A machine readable string representation of this
                  Selection object
        :rtype: string
        """
        return "Selection(" + str(self) + ")"

    # pylint: disable=too-many-arguments,too-many-locals
    def __init__(
        self,
        name=None,
        uuid=None,
        basename=None,
        index=None,
        timestamp=None,
        nr_snapshots=None,
        mount_points=None,
        origin=None,
        mount_point=None,
        snapshot_name=None,
        snapshot_uuid=None,
        sched_name: Union[None, str] = None,
        sched_sources: Union[None, str] = None,
        sched_default_size_policy: Union[None, str] = None,
        sched_autoindex: Union[None, bool] = None,
        sched_gc_type: Union[None, str] = None,
        sched_gc_params: Union[None, str] = None,
        sched_enabled: Union[None, bool] = None,
        sched_running: Union[None, bool] = None,
        sched_calendarspec: Union[None, str] = None,
    ):
        self.name = name
        self.uuid = uuid
        self.basename = basename
        self.index = index
        self.timestamp = timestamp
        self.nr_snapshots = nr_snapshots
        self.mount_points = mount_points
        self.origin = origin
        self.mount_point = mount_point
        self.snapshot_name = snapshot_name
        self.snapshot_uuid = snapshot_uuid
        self.sched_name = sched_name
        self.sched_sources = sched_sources
        self.sched_default_size_policy = sched_default_size_policy
        self.sched_autoindex = sched_autoindex
        self.sched_gc_type = sched_gc_type
        self.sched_gc_params = sched_gc_params
        self.sched_enabled = sched_enabled
        self.sched_running = sched_running
        self.sched_calendarspec = sched_calendarspec

    @classmethod
    def from_cmd_args(cls, cmd_args):
        """
        Initialise Selection from command line arguments.

        Construct a new ``Selection`` object from the command line
        arguments in ``cmd_args``. Each set selection attribute from
        ``cmd_args`` is copied into the Selection. The resulting
        object may be passed to either the ``SnapshotSet`` or
        ``Snapshot`` search functions.
        (``find_snapshot_sets``, ``find_snapshots``, as well as
        the ``snapm.command`` calls that accept a selection argument.

        :param cmd_args: The command line selection arguments.
        :returns: A new Selection instance
        :rtype: Selection
        """
        name = None
        uuid = None
        snapshot_name = None
        snapshot_uuid = None
        sched_name = None

        if getattr(cmd_args, "name", None):
            name = cmd_args.name
        elif getattr(cmd_args, "uuid", None):
            uuid = cmd_args.uuid
        elif getattr(cmd_args, "identifier", None):
            try:
                uuid = UUID(cmd_args.identifier)
            except (TypeError, ValueError):
                name = cmd_args.identifier

        if hasattr(cmd_args, "snapshot_name"):
            snapshot_name = cmd_args.snapshot_name
        if hasattr(cmd_args, "snapshot_uuid"):
            snapshot_uuid = cmd_args.snapshot_uuid

        if hasattr(cmd_args, "schedule_name"):
            sched_name = cmd_args.schedule_name

        select = Selection(
            name=name,
            uuid=uuid,
            snapshot_name=snapshot_name,
            snapshot_uuid=snapshot_uuid,
            sched_name=sched_name,
        )

        _log_debug("Initialised %s from arguments", repr(select))
        return select

    def __attr_has_value(self, attr):
        """
        Test whether an attribute is defined.

        Return ``True`` if the specified attribute name is currently
        defined, or ``False`` otherwise.

        :param attr: The name of the attribute to test
        :returns: ``True`` if ``attr`` is set or ``False`` otherwise
        :rtype: bool
        """
        return hasattr(self, attr) and getattr(self, attr) is not None

    def check_valid_selection(self, snapshot_set=False, snapshot=False, schedule=False):
        """
        Check a Selection for valid criteria.

        Check this ``Selection`` object to ensure it contains only
        criteria that are valid for the specified object type(s).

        Returns ``None`` if the object passes the check, or raise
        ``ValueError`` if invalid criteria exist.

        :param snapshot_set: ``Selection`` may include SnapshotSet data
        :param snapshot: ``Selection`` may include Snapshot data
        :param schedule: ``Selection`` may include Schedule data
        :returns: ``None`` on success
        :rtype: ``NoneType``
        :raises: ``ValueError`` if excluded criteria are present
        """
        valid_attrs = []
        invalid_attrs = []

        if snapshot_set:
            valid_attrs += self.snapshot_set_attrs
        if snapshot:
            valid_attrs += self.snapshot_attrs
        if schedule:
            valid_attrs += self.schedule_attrs

        for attr in self.all_attrs:
            if self.__attr_has_value(attr) and attr not in valid_attrs:
                invalid_attrs.append(attr)

        if invalid_attrs:
            invalid = ", ".join(invalid_attrs)
            raise ValueError(f"Invalid criteria for selection type: {invalid}")

    def is_null(self):
        """
        Test this Selection object for null selection criteria.

        Return ``True`` if this ``Selection`` object matches all
        objects, or ``False`` otherwise.

        :returns: ``True`` if this Selection is null
        :rtype: bool
        """
        all_attrs = self.all_attrs
        attrs = [attr for attr in all_attrs if self.__attr_has_value(attr)]
        return not any(attrs)

    def is_single(self):
        """
        Test this Selection object for single item selection criteria.

        Returns ``True`` if this ``Selection`` object matches a single
        object or ``False`` otherwise.

        A ``Selection`` object matches a single object if either the
        ``name`` or ``uuid`` fields is specified.

        :returns: ``True`` if this selection is single or ``False``
                  otherwise.
        :rtype: bool
        """
        return self.name is not None or self.uuid is not None


def size_fmt(value):
    """
    Format a size in bytes as a human readable string.

    :param value: The integer value to format.
    :returns: A human readable string reflecting value.
    """
    suffixes = ["B", "KiB", "MiB", "GiB", "TiB", "PiB", "EiB", "ZiB"]
    if value == 0:
        return "0B"
    magnitude = math.floor(math.log(abs(value), 1024))
    val = value / math.pow(1024, magnitude)
    if magnitude > 7:
        return f"{val:.1f}YiB"
    return f"{val:3.1f}{suffixes[magnitude]}"


def parse_size_with_units(value):
    """
    Parse a size string with optional unit suffix and return a value in bytes,

    :param size: The size string to parse.
    :returns: an integer size in bytes.
    :raises: ``ValueError`` if the string could not be parsed as a valid size
             value.
    """
    match = _SIZE_RE.search(value)
    if match is None:
        raise SnapmSizePolicyError(f"Malformed size expression: '{value}'")
    size, unit = (match.group("size"), match.group("units").upper())
    size_bytes = int(size)
    if unit:
        size_bytes *= _SIZE_SUFFIXES[unit[0]]
    return size_bytes


def bool_to_yes_no(value):
    """
    Convert boolean-like to yes/no string.

    Return the string "yes" if ``value`` evaluates to ``True``, or "no"
    otherwise.

    :param value: A boolean value to interpret.
    :returns: A string value that is "yes" if ``value`` is ``True``, or "no"
              otherwise.
    """
    return "yes" if bool(value) is True else "no"


def is_size_policy(policy):
    """
    Test whether a string is a valid size policy

    :param policy: A possible policy string to test.
    :returns: ``True`` if ``policy`` is a valid size policy string or
              ``False`` otherwise.
    """
    try:
        _ = SizePolicy("/", "/", 0, 0, 0, policy)
        return True
    except SnapmSizePolicyError:
        return False


class SizePolicyType(Enum):
    """
    Enum class representing the possible snapshot size policies.
    """

    FIXED = "FIXED"
    PERCENT_FREE = "FREE"
    PERCENT_USED = "USED"
    PERCENT_SIZE = "SIZE"


class SizePolicy:
    """
    Class representing a configured instance of a size policy.
    """

    def _parse_size_policy(self, policy):
        """
        Parse a string representation of a size policy.
        """
        if policy is None:
            if self._mount:
                self._percent = DEFAULT_PERCENT_USED
                return SizePolicyType.PERCENT_USED
            self._percent = DEFAULT_PERCENT_SIZE
            return SizePolicyType.PERCENT_SIZE
        if "%" not in policy:
            self._size = parse_size_with_units(policy)
            return SizePolicyType.FIXED
        percent, policy_type = policy.rsplit("%", maxsplit=1)
        self._percent = float(percent)
        cap_percent = (SizePolicyType.PERCENT_SIZE, SizePolicyType.PERCENT_FREE)
        for ptype in SizePolicyType:
            if ptype.value == policy_type:
                if ptype == SizePolicyType.PERCENT_USED and not self._mount:
                    raise SnapmSizePolicyError(
                        f"Cannot apply %USED size policy to unmounted block device {self._source}"
                    )
                if ptype in cap_percent and self._percent > 100.0:
                    raise SnapmSizePolicyError(
                        f"Size {self._mount}:{self._percent}%{ptype.value} "
                        "cannot be greater than 100%"
                    )
                return ptype
        raise SnapmSizePolicyError(f"Could not parse size policy: {policy}")

    def __init__(self, source, mount, free_space, fs_used, dev_size, policy):
        """
        Initialise a new ``SizePolicy`` object using the supplied parameters.

        :param source: The source for this SizePolicy: a mount point or block
                       device path.
        :param mount: The mount point path if mounted.
        :param free_space: The free space available to provision the snapshot
                           in bytes.
        :param fs_used: The current file system occupancy in bytes.
        :param dev_size: The origin device size in bytes.
        :param policy: A size policy string.
        :returns: A ``SizePolicy`` object configured for the specified size.
        """
        self._source = source
        self._mount = mount
        self._free_space = free_space
        self._fs_used = fs_used
        self._dev_size = dev_size
        self._percent = 0
        self._size = 0
        self.type = self._parse_size_policy(policy)

    @property
    def size(self):
        """
        Return the backing store size for a snapshot based on the policy
        configuration.
        """

        def percent_of_sectors(percent, value):
            size = int(math.ceil((percent * value) / 100))
            return SECTOR_SIZE * math.ceil(size / SECTOR_SIZE)

        if self.type == SizePolicyType.FIXED:
            return self._size
        if self.type == SizePolicyType.PERCENT_FREE:
            return percent_of_sectors(self._percent, self._free_space)
        if self.type == SizePolicyType.PERCENT_USED:
            return percent_of_sectors(self._percent, self._fs_used)
        if self.type == SizePolicyType.PERCENT_SIZE:
            return percent_of_sectors(self._percent, self._dev_size)
        raise SnapmParseError(
            f"Invalid size policy type: {self.type}"
        )  # pragma: no cover


class SnapStatus(Enum):
    """
    Enum class representing snapshot status: Active, Inactive, Invalid or
    Reverting.
    """

    ACTIVE = 1
    INACTIVE = 2
    INVALID = 3
    REVERTING = 4

    def __str__(self):
        """
        Return a string representation of this ``SnapStatus`` object.

        :returns: "Active", "Inactive", "Invalid", or "Reverting".
        """
        if self == SnapStatus.ACTIVE:
            return "Active"
        if self == SnapStatus.INACTIVE:
            return "Inactive"
        if self == SnapStatus.REVERTING:
            return "Reverting"
        return "Invalid"


def unescape_mounts(escaped: str) -> str:
    r"""
    Unescape octal escapes in values read from ``/proc/*mounts``

    The kernel escapes a fixed set of characters when writing mount table
    fields. From ``fs/proc_namespace.c``::

        static inline void mangle(struct seq_file *m, const char *s)
        {
                seq_escape(m, s, " \t\n\\#");
        }

    Giving five sequences that may appear in a field:

    - ``\040`` represents a space
    - ``\011`` represents a tab
    - ``\012`` represents a newline
    - ``\043`` represents a hash
    - ``\134`` represents a backslash

    No other character is escaped, so every remaining byte - including
    multi-byte UTF-8 sequences - passes through unmodified.

    Note: some systemd units (like systemd-cryptsetup credential mounts) have
    literal escape sequence characters in their directory names (e.g. ``\x2d``).
    The kernel escapes only the leading backslash, so these appear as
    ``\134x2d`` in /proc/mounts and decode back to a literal ``\x2d`` here.

    :param escaped: The string to unescape.
    :type escaped: str
    :returns: The unescaped string with octal values replaced by literal
              character values.
    :rtype: str
    """
    # The backslash substitution must come last: it is the only replacement
    # that can introduce a backslash into the result, so performing it earlier
    # would allow a path containing a literal "\040" (escaped by the kernel as
    # "\134040") to be decoded a second time and become a space.
    return (
        escaped.replace("\\040", " ")
        .replace("\\011", "\t")
        .replace("\\012", "\n")
        .replace("\\043", "#")
        .replace("\\134", "\\")
    )


def _split_name(name):
    return name.rsplit(".", maxsplit=1)


def _has_index(name):
    if "." in name:
        return (_split_name(name)[1]).isdigit()
    return False


def _parse_basename(name):
    if "." in name:
        return _split_name(name)[0]
    return name  # pragma: no cover


def _parse_index(name):
    if "." in name:
        index_str = _split_name(name)[1]
        if not index_str.isdigit():
            return name
        return int(index_str)
    return name


# pylint: disable=too-many-public-methods
class SnapshotSet:
    """
    Representation of a set of snapshots taken at the same point
    in time and managed as a group.
    """

    def _link_snapshots(self):
        self._by_mount_point = {}
        self._by_origin = {}
        for snapshot in self._snapshots:
            snapshot.snapshot_set = self
            if snapshot.mount_point:
                self._by_mount_point[snapshot.mount_point] = snapshot
            self._by_origin[snapshot.origin] = snapshot

    def __init__(self, name, timestamp, snapshots):
        """
        Initialise a new ``SnapshotSet`` object.

        :param name: The name of this ``SnapshotSet``.
        :param timestamp: The creation timestamp of this ``SnapshotSet``.
        :param snapshots: A list of ``Snapshot`` objects to be included in this set.
        """
        self._name = name
        self._uuid = uuid5(NAMESPACE_SNAPSHOT_SET, name + str(timestamp))
        self._timestamp = timestamp
        self._snapshots = snapshots
        self._link_snapshots()
        self.boot_entry = None
        self.revert_entry = None
        self.mount_root = ""
        self._categories = []

        if _has_index(name):
            self._basename = _parse_basename(name)
            self._index = _parse_index(name)
        else:
            self._basename = name
            self._index = SNAPSET_INDEX_NONE

    def __str__(self):
        """
        Return a string representation of this ``SnapshotSet``.

        :returns: A multi-line string describing this snapshot set.
        """
        snapset_str = (
            f"{SNAPSET_NAME}:      {self.name}\n"
            f"{SNAPSET_SOURCES}:          {', '.join(self.sources)}\n"
        )

        if len(self.mount_points) > 0 and len(self.devices) > 0:
            snapset_str += (
                f"  {SNAPSET_MOUNT_POINTS}:    {', '.join(self.mount_points)}\n"
                f"  {SNAPSET_DEVICES}:        {', '.join(self.devices)}\n"
            )

        snapset_str += (
            f"{SNAPSET_NR_SNAPSHOTS}:      {self.nr_snapshots}\n"
            f"{SNAPSET_TIME}:             {datetime.fromtimestamp(self.timestamp)}\n"
            f"{SNAPSET_UUID}:             {self.uuid}\n"
            f"{SNAPSET_STATUS}:           {str(self.status)}\n"
            f"{SNAPSET_CATEGORIES}:       {', '.join(self.categories)}\n"
            f"{SNAPSET_AUTOACTIVATE}:     {bool_to_yes_no(self.autoactivate)}\n"
            f"{SNAPSET_ORIGIN_MOUNTED}:    {bool_to_yes_no(self.origin_mounted)}\n"
            f"{SNAPSET_MOUNTED}:          {bool_to_yes_no(self.snapshot_mounted)}\n"
        )

        if self.snapshot_mounted:
            snapset_str += f"  {SNAPSET_MOUNT_ROOT}:      {self.mount_root}\n"

        snapset_str += f"{SNAPSET_BOOTABLE}:         {bool_to_yes_no(self.boot_entry)}"
        if self.boot_entry or self.revert_entry:
            snapset_str += f"\n{SNAPSET_BOOT_ENTRIES}:"
        if self.boot_entry:
            snapset_str += (
                f"\n  {SNAPSET_SNAPSHOT_ENTRY}:  {self.boot_entry.disp_boot_id}"
            )
        if self.revert_entry:
            snapset_str += (
                f"\n  {SNAPSET_REVERT_ENTRY}:    {self.revert_entry.disp_boot_id}"
            )
        return snapset_str

    def to_dict(self, members=False):
        """
        Return a representation of this ``SnapshotSet`` as a dictionary.
        """
        pmap = {}
        pmap[SNAPSET_NAME] = self.name
        pmap[SNAPSET_SOURCES] = self.sources
        pmap[SNAPSET_MOUNT_POINTS] = self.mount_points
        pmap[SNAPSET_DEVICES] = self.devices
        pmap[SNAPSET_NR_SNAPSHOTS] = self.nr_snapshots
        pmap[SNAPSET_TIMESTAMP] = self.timestamp
        pmap[SNAPSET_TIME] = self.time
        pmap[SNAPSET_UUID] = str(self.uuid)
        pmap[SNAPSET_STATUS] = str(self.status)
        pmap[SNAPSET_CATEGORIES] = self.categories
        pmap[SNAPSET_AUTOACTIVATE] = self.autoactivate
        pmap[SNAPSET_ORIGIN_MOUNTED] = self.origin_mounted
        pmap[SNAPSET_MOUNTED] = self.snapshot_mounted
        if pmap[SNAPSET_MOUNTED]:
            pmap[SNAPSET_MOUNT_ROOT] = self.mount_root
        pmap[SNAPSET_BOOTABLE] = self.boot_entry is not None

        if self.boot_entry or self.revert_entry:
            pmap[SNAPSET_BOOT_ENTRIES] = {}
        if self.boot_entry:
            pmap[SNAPSET_BOOT_ENTRIES][
                SNAPSET_SNAPSHOT_ENTRY
            ] = self.boot_entry.disp_boot_id
        if self.revert_entry:
            pmap[SNAPSET_BOOT_ENTRIES][
                SNAPSET_REVERT_ENTRY
            ] = self.revert_entry.disp_boot_id

        if members:
            pmap[SNAPSET_SNAPSHOTS] = []
            for snapshot in self.snapshots:
                pmap[SNAPSET_SNAPSHOTS].append(snapshot.to_dict())

        return pmap

    #: Backwards compatibility
    as_dict = to_dict

    def json(self, members=False, pretty=False):
        """
        Return a string representation of this ``SnapshotSet`` in JSON notation.
        """
        return json.dumps(self.to_dict(members=members), indent=4 if pretty else None)

    @property
    def name(self):
        """
        The name of this snapshot set.
        """
        return self._name

    @property
    def basename(self):
        """
        The basename of this snapshot set, minus any index.
        """
        return self._basename

    @property
    def index(self):
        """
        The index of this snapshot set, if set, or the special value
        ``snapm.SNAPSET_INDEX_NONE`` otherwise.
        """
        return self._index

    @property
    def uuid(self):
        """
        The UUID of this snapshot set.
        """
        return self._uuid

    @property
    def timestamp(self):
        """
        The numerical timestamp of this snapshot set.
        """
        return self._timestamp

    @property
    def datetime(self):
        """
        The timestamp of this snapshot set as a ``datetime.datetime`` object.
        """
        return datetime.fromtimestamp(self.timestamp)

    @property
    def time(self):
        """
        The human readable timestamp of this snapshot set.
        """
        return str(self.datetime)

    @property
    def snapshots(self):
        """
        The list of snapshots in this snapshot set.
        """
        return self._snapshots

    @property
    def nr_snapshots(self):
        """
        The number of snapshots in this snapshot set.
        """
        return len(self._snapshots)

    @property
    def sources(self):
        """
        The list of source mount points and block devices in this snapshot set.
        """
        return [s.source for s in self.snapshots]

    @property
    def mount_points(self):
        """
        The list of mount points in this snapshot set.
        """
        return [s.mount_point for s in self.snapshots if s.mount_point]

    @property
    def devices(self):
        """
        The list of block devices in this snapshot set.
        """
        return [s.source for s in self.snapshots if s.source not in self.mount_points]

    @property
    def status(self):
        """
        The overall status of this snapshot set. Returns ``SnapStatus.ACTIVE``
        if all members of the set are valid and active, ``SnapStatus.INACTIVE``
        if any members are inactive, or ``SnapStatus.INVALID`` if any member
        of the set is invalid.
        """
        if any(s.status == SnapStatus.INVALID for s in self.snapshots):
            return SnapStatus.INVALID
        if any(s.status == SnapStatus.REVERTING for s in self.snapshots):
            return SnapStatus.REVERTING
        if any(s.status == SnapStatus.INACTIVE for s in self.snapshots):
            return SnapStatus.INACTIVE
        return SnapStatus.ACTIVE

    @property
    def autoactivate(self):
        """
        The overall autoactivation status of this snapshot set. Returns ``True``
        if all snapshots within the set have autoactivate enabled or ``False``
        otherwise.
        """
        return all(s.autoactivate for s in self.snapshots)

    @autoactivate.setter
    def autoactivate(self, value):
        """
        Set the autoactivation status for all snapshots in this snapshot set.
        """
        for snapshot in self.snapshots:
            try:
                snapshot.autoactivate = value
            except SnapmError as err:  # pragma: no cover
                _log_error(
                    "Failed to set autoactivation for snapshot set member '%s': %s",
                    snapshot.name,
                    err,
                )

    @property
    def origin_mounted(self):
        """
        Test whether the origin volumes for this ``SnapshotSet`` are currently
        mounted and in use.

        :returns: ``True`` if any of the snapshots belonging to this
                  ``SnapshotSet`` are currently mounted, or ``False``
                  otherwise.
        """
        # Read the mount table once for the whole set.
        mountinfo = MountInfoReader()
        return any(s.is_origin_mounted(mountinfo) for s in self.snapshots)

    @property
    def snapshot_mounted(self):
        """
        Test whether the snapshot volumes for this ``SnapshotSet`` are currently
        mounted and in use.

        :returns: ``True`` if any of the snapshots belonging to this
                  ``SnapshotSet`` are currently mounted, or ``False``
                  otherwise.
        """
        # Read the mount table once for the whole set.
        mountinfo = MountInfoReader()
        return any(s.is_snapshot_mounted(mountinfo) for s in self.snapshots)

    @property
    def mounted(self):
        """
        Test whether the either the origin or snapshot volumes for this
        ``SnapshotSet`` are currently mounted and in use.

        :returns: ``True`` if any of the snapshots belonging to this
                  ``SnapshotSet`` are currently mounted, or ``False``
                  otherwise.
        """
        return self.snapshot_mounted or self.origin_mounted

    @property
    def categories(self) -> List[str]:
        """
        Return the time categories to which this ``SnapshotSet`` belongs as a
        list of strings.

        :returns: A list of human readable time category strings.
        :rtype: ``List[str]``
        """
        return list(self._categories)

    def set_categories(self, categories: List[str]):
        """
        Set the time categories to which this ``SnapshotSet`` belongs as a
        list of strings. This should only be called by the ``Manager`` class
        after running snapshot set recategorization: it is not intended to
        be called from client code.

        :param categories: The list of categories to set for this
                           ``SnapshotSet``.
        :type categories: ``List[str]``
        """
        self._categories = list(categories)

    def snapshot_by_mount_point(self, mount_point):
        """
        Return the snapshot corresponding to ``mount_point``.

        :param mount_point: The mount point path to search for.
        :returns: A ``Snapshot`` object for the given mount point.
        :raises: ``SnapmNotFoundError`` if the specified mount point
                 is not present in this ``SnapshotSet``.
        """
        if mount_point in self._by_mount_point:
            return self._by_mount_point[mount_point]
        raise SnapmNotFoundError(
            f"Mount point {mount_point} not found in snapset {self.name}"
        )

    def snapshot_by_source(self, source):
        """
        Return the snapshot corresponding to ``source``.

        :param source: The block device or mount point path to search for.
        :returns: A ``Snapshot`` object for the given source path.
        :raises: ``SnapmNotFoundError`` if the specified source path
                 is not present in this ``SnapshotSet``.
        """
        if source in self._by_mount_point:
            return self._by_mount_point[source]
        if source in self._by_origin:
            return self._by_origin[source]
        raise SnapmNotFoundError(
            f"Source path {source} not found in snapset {self.name}"
        )

    def rename(self, new_name):
        """
        Rename this ``SnapshotSet`` to ``new_name``.

        :raises: ``SnapmBusyError`` if the snapshot set is mounted, or
                 ``SnapmError`` if a call to rename any member of the snapshot
                 set fails.
        """
        _log_info(
            "Attempting rename for snapshot set '%s' to '%s'", self.name, new_name
        )
        # Renaming the set members out from under a live mount tree orphans
        # it: mount point paths embed the snapshot set name, and renaming
        # the set changes the UUID that its mount provenance record is
        # keyed on, so the mount stops being attributable to any set.
        if self.snapshot_mounted:
            raise SnapmBusyError(
                f"Snapshots from snapshot set {self.name} are mounted: cannot rename"
            )

        old_name = self.name
        snapshots = self.snapshots
        new_snapshots = []

        for snapshot in snapshots.copy():
            snapshots.remove(snapshot)
            try:
                _log_debug("Renaming snapshot set member '%s'", snapshot.name)
                new_snapshot = snapshot.rename(new_name)
                new_snapshots.append(new_snapshot)
            except SnapmError as err:
                _log_error("Failed to rename snapshot %s: %s", snapshot.name, err)
                rollback_snapshots = []
                for new_snapshot in new_snapshots:
                    try:
                        rollback_snapshot = snapshot.rename(old_name)
                        rollback_snapshots.append(rollback_snapshot)
                    except SnapmError as err2:
                        _log_error(
                            "Failed to rollback snapshot rename on %s: %s",
                            snapshot.name,
                            err2,
                        )
                self._snapshots = snapshots + rollback_snapshots
                raise SnapmPluginError(
                    f"Could not rename all snapshots for set {old_name}"
                ) from err

        self._name = new_name
        self._uuid = uuid5(NAMESPACE_SNAPSHOT_SET, self.name + str(self.timestamp))
        self._snapshots = new_snapshots
        self._link_snapshots()

    def delete(self):
        """
        Delete the on-disk representation of this ``SnapshotSet``.

        :raises: ``SnapmBusyError`` if the snapshot set is in use.
                 ``SnapmPluginError`` if an error occurs deleting snapshot
                 set members.
        """
        _log_info("Attempting delete for snapshot set '%s'", self.name)
        if self.snapshot_mounted:
            raise SnapmBusyError(
                f"Snapshots from snapshot set {self.name} are mounted: cannot delete"
            )
        if self.status == SnapStatus.REVERTING:
            _log_error("Cannot operate on reverting snapshot set '%s'", self.name)
            raise SnapmBusyError(f"Failed to delete snapshot set {self.name}")
        for snapshot in self.snapshots.copy():
            _log_debug("Deleting snapshot set member '%s'", snapshot.name)
            try:
                snapshot.delete()
                self.snapshots.remove(snapshot)
                if snapshot.mount_point:
                    self._by_mount_point.pop(snapshot.mount_point)
                self._by_origin.pop(snapshot.origin)
            except SnapmError as err:
                _log_error(
                    "Failed to delete snapshot set member '%s': %s",
                    snapshot.name,
                    err,
                )
                raise SnapmPluginError(
                    f"Could not delete all snapshots for set {self.name}"
                ) from err

    def resize(self, sources, size_policies):
        """
        Attempt to resize the ``SnapshotSet`` according to the list of
        ``sources`` and corresponding ``size_policy`` strings.

        :raises: ``SnapmNoSpaceError`` if there is insufficient space available
                 for the requested operation.
        """
        _log_info("Attempting resize for snapshot set '%s'", self.name)
        for source in sources:
            try:
                _ = self.snapshot_by_source(source)
            except SnapmNotFoundError as err:
                _log_error(
                    "Cannot resize %s: source path not a member of snapset %s",
                    source,
                    self.name,
                )
                raise err

        providers = set(snapshot.provider for snapshot in self.snapshots)
        for provider in providers:
            provider.start_transaction()

        for source in sources:
            snapshot = self.snapshot_by_source(source)
            size_policy = size_policies[source]
            try:
                snapshot.check_resize(size_policy)
            except SnapmNoSpaceError as err:
                _log_error("Cannot resize %s snapshot: %s", snapshot.name, err)
                raise SnapmNoSpaceError(
                    f"Insufficient free space to resize snapshot set {self.name}"
                ) from err

        for provider in providers:
            _log_debug("%s transaction size map: %s", provider.name, provider.size_map)

        for source in sources:
            snapshot = self.snapshot_by_source(source)
            size_policy = size_policies[source]
            _log_debug("Resizing snapshot set member '%s'", snapshot.name)
            try:
                snapshot.resize(size_policy)
            except SnapmNoSpaceError as err:  # pragma: no cover
                _log_error("Cannot resize %s snapshot: %s", snapshot.name, err)
                raise SnapmNoSpaceError(
                    f"Insufficient free space to resize snapshot set {self.name}"
                ) from err

        for provider in providers:
            provider.end_transaction()

    def revert(self):
        """
        Initiate a revert operation on this ``SnapshotSet``.

        :raises: ``SnapmPluginError`` if a plugin fails to perform the
                 requested operation.
        """
        _log_info("Attempting revert for snapshot set '%s'", self.name)
        revert_entry = self.revert_entry
        mounted = self.mounted
        name = self.name

        # Perform revert operation on all snapshots
        for snapshot in self.snapshots:
            try:
                _log_debug("Reverting snapshot set member '%s'", snapshot.name)
                snapshot.revert()
            except SnapmError as err:  # pragma: no cover
                _log_error(
                    "Failed to revert snapshot set member '%s': %s",
                    snapshot.name,
                    err,
                )
                raise SnapmPluginError(
                    f"Could not revert all snapshots for set {self.name}"
                ) from err
        if mounted:
            _log_warn(
                "Snapshot set %s is in use: reboot required to complete revert",
                name,
            )
            if revert_entry:
                _log_warn(
                    "Boot into '%s' to continue",
                    revert_entry.title,
                )

    def activate(self):
        """
        Attempt to activate all members of this ``SnapshotSet``.

        :raises: ``SnapmPluginError`` if a plugin fails to perform the
                 requested operation.
        """
        _log_info("Attempting to activate snapshot set '%s'", self.name)
        for snapshot in self.snapshots:
            try:
                _log_debug("Activating snapshot set member '%s'", snapshot.name)
                snapshot.activate()
            except SnapmError as err:  # pragma: no cover
                _log_error(
                    "Failed to activate snapshot set member '%s': %s",
                    snapshot.name,
                    err,
                )
                raise SnapmPluginError(
                    f"Could not activate all snapshots for set {self.name}"
                ) from err

    def deactivate(self):
        """
        Attempt to deactivate all members of this ``SnapshotSet``.

        :raises: ``SnapmPluginError`` if a plugin fails to perform the
                 requested operation.
        """
        _log_info("Attempting to deactivate snapshot set '%s'", self.name)
        for snapshot in self.snapshots:
            try:
                _log_debug("Deactivating snapshot set member '%s'", snapshot.name)
                snapshot.deactivate()
            except SnapmError as err:  # pragma: no cover
                _log_error(
                    "Failed to deactivate snapshot set member '%s': %s",
                    snapshot.name,
                    err,
                )
                raise SnapmPluginError(
                    f"Could not deactivate all snapshots for set {self.name}"
                ) from err


# pylint: disable=too-many-instance-attributes,too-many-public-methods
class Snapshot(ABC):
    """
    Abstract base class for individual snapshots. Each snapshot plugin should
    subclass ``Snapshot`` to provide a specific implementation.
    """

    # pylint: disable=too-many-arguments
    def __init__(self, name, snapset_name, origin, timestamp, mount_point, provider):
        """
        Initialise a new ``Snapshot`` object.

        :param name: The name of the snapshot.
        :param snapset_name: The name of the ``SnapshotSet`` this snapshot is a part of.
        :param origin: The origin volume of the snapshot.
        :param timestamp: The creation timestamp of the snapshot set.
        :param mount_point: The mount point path this snapshot refers to.
        :param provider: The plugin providing this snapshot.
        """
        self._name = name
        self._uuid = uuid5(NAMESPACE_SNAPSHOT, name)
        self._snapset_name = snapset_name
        self._origin = origin
        self._timestamp = timestamp
        self._mount_point = mount_point
        self._snapshot_set = None

        if _has_index(snapset_name):
            self._basename = _parse_basename(snapset_name)
            self._index = _parse_index(snapset_name)
        else:
            self._basename = snapset_name
            self._index = SNAPSHOT_INDEX_NONE

        self.provider = provider

    def __str__(self):
        """
        Return a string representation of this ``Snapshot`` object.

        :returns: A multi-line string describing this snapshot.
        """
        return (
            f"{SNAPSHOT_NAME}:           {self.name}\n"
            f"{SNAPSET_NAME}:    {self.snapset_name}\n"
            f"{SNAPSHOT_ORIGIN}:         {self.origin}\n"
            f"{SNAPSET_TIME}:           {datetime.fromtimestamp(self.timestamp)}\n"
            f"{SNAPSHOT_SOURCE}:         {self.source}\n"
            f"{SNAPSHOT_MOUNT_POINT}:     {self.mount_point}\n"
            f"{SNAPSHOT_PROVIDER}:       {self.provider.name}\n"
            f"{SNAPSHOT_UUID}:           {self.uuid}\n"
            f"{SNAPSHOT_STATUS}:         {str(self.status)}\n"
            f"{SNAPSHOT_SIZE}:           {size_fmt(self.size)}\n"
            f"{SNAPSHOT_FREE}:           {size_fmt(self.free)}\n"
            f"{SNAPSHOT_AUTOACTIVATE}:   {'yes' if self.autoactivate else 'no'}\n"
            f"{SNAPSHOT_DEV_PATH}:     {self.devpath}"
        )

    def to_dict(self):
        """
        Return a representation of this ``Snapshot`` as a dictionary.
        """
        pmap = {}
        pmap[SNAPSHOT_NAME] = self.name
        pmap[SNAPSET_NAME] = self.snapset_name
        pmap[SNAPSHOT_ORIGIN] = self.origin
        pmap[SNAPSET_TIMESTAMP] = self.timestamp
        pmap[SNAPSET_TIME] = self.time
        pmap[SNAPSHOT_SOURCE] = self.source
        pmap[SNAPSHOT_MOUNT_POINT] = self.mount_point
        pmap[SNAPSHOT_PROVIDER] = self.provider.name
        pmap[SNAPSHOT_UUID] = str(self.uuid)
        pmap[SNAPSHOT_STATUS] = str(self.status)
        pmap[SNAPSHOT_SIZE] = size_fmt(self.size)
        pmap[SNAPSHOT_FREE] = size_fmt(self.free)
        pmap[SNAPSHOT_SIZE_BYTES] = self.size
        pmap[SNAPSHOT_FREE_BYTES] = self.free
        pmap[SNAPSHOT_AUTOACTIVATE] = self.autoactivate
        pmap[SNAPSHOT_DEV_PATH] = self.devpath
        return pmap

    # Backwards compatibility
    as_dict = to_dict

    def json(self, pretty=False):
        """
        Return a string representation of this ``Snapshot`` in JSON notation.
        """
        return json.dumps(self.to_dict(), indent=4 if pretty else None)

    @property
    def name(self):
        """
        The name of this snapshot.
        """
        return self._name

    @property
    def uuid(self):
        """
        The UUID of this snapshot.
        """
        return self._uuid

    @property
    def snapset_name(self):
        """
        The name of the snapshot set this snapshot belongs to.
        """
        return self._snapset_name

    @property
    def snapset_basename(self):
        """
        The basename of the snapshot set this snapshot belongs to,
        minus any index.
        """
        return self._basename

    @property
    def index(self):
        """
        The index of this snapshot, if set, or the special value
        ``snapm.SNAPSHOT_INDEX_NONE`` otherwise.
        """
        return self._index

    @property
    @abstractmethod
    def origin(self):
        """
        The origin of this snapshot.
        """

    @property
    @abstractmethod
    def origin_options(self):
        """
        File system options needed to specify the origin of this snapshot.
        """

    @property
    def timestamp(self):
        """
        The numerical timestamp of this snapshot.
        """
        return self._timestamp

    @property
    def time(self):
        """
        The human readable timestamp of this snapshot.
        """
        return str(datetime.fromtimestamp(self.timestamp))

    @property
    def mount_point(self):
        """
        The mount point of this snapshot.
        """
        return self._mount_point

    @property
    def source(self):
        """
        The block device or mount point from which this ``Snapshot``
        was created.
        """
        return self.mount_point if self.mount_point else self.origin

    @property
    def snapshot_set(self):
        """
        The ``SnapshotSet`` this snapshot belongs to.
        """
        return self._snapshot_set

    @snapshot_set.setter
    def snapshot_set(self, value):
        """
        Set the ``SnapshotSet`` this snapshot belongs to.
        """
        self._snapshot_set = value

    @property
    @abstractmethod
    def devpath(self):
        """
        The device path for this snapshot.
        """

    @property
    @abstractmethod
    def status(self):
        """
        The status of this snapshot. Returns a ``SnapStatus`` enum
        value representing the current state of the snapshot.
        """

    @property
    @abstractmethod
    def size(self):
        """
        The size of this snapshot in bytes. For snapshots with fixed-size
        backstores this reflects the size of the backstore. For snapshots
        that dynamically allocate space to the snapshot it reflects the
        device or volume size.
        """

    @property
    @abstractmethod
    def free(self):
        """
        The space available to this snapshot in bytes. For snapshots with
        fixed-size backstores this reflects the space remaining in the
        current backstore. For snapshots that dynamically allocate space
        to the snapshot it indicates the pooled space available.
        """

    @property
    @abstractmethod
    def autoactivate(self):
        """
        The autoactivation status of this snapshot. Returns ``True`` if the
        snapshot is automatically activated or ``False`` otherwise.
        """

    @autoactivate.setter
    def autoactivate(self, value):
        """
        Set the autoactivation state of this snapshot.

        :param value: ``True`` to enable autoactivation or ``False`` otherwise.
        """
        self.provider.set_autoactivate(self.name, auto=value)
        self.invalidate_cache()

    def is_origin_mounted(self, mountinfo: "MountInfoReader") -> bool:
        """
        Test whether the origin volume for this ``Snapshot`` is mounted at
        the snapshot's mount point according to ``mountinfo``.

        :param mountinfo: The mount table to test against.
        :type mountinfo: ``MountInfoReader``
        :returns: ``True`` if this snapshot's origin is currently mounted
                  or ``False`` otherwise.
        :rtype: ``bool``
        """
        if not self.mount_point:
            return False
        devno = device_number(self.origin)
        if devno is None:
            return False
        return mountinfo.devno_mounted_at(devno, self.mount_point)

    def is_snapshot_mounted(self, mountinfo: "MountInfoReader") -> bool:
        """
        Test whether the snapshot volume for this ``Snapshot`` is mounted
        anywhere according to ``mountinfo``.

        :param mountinfo: The mount table to test against.
        :type mountinfo: ``MountInfoReader``
        :returns: ``True`` if this snapshot is currently mounted or ``False``
                  otherwise.
        :rtype: ``bool``
        """
        if self.status != SnapStatus.ACTIVE:
            return False
        if not self.mount_point:
            return False
        return mountinfo.device_mounted(self.devpath)

    @property
    def origin_mounted(self):
        """
        Test whether the origin volume for this ``Snapshot`` is currently
        mounted and in use.

        :returns: ``True`` if this snapshot's origin is currently mounted
                  or ``False`` otherwise.
        """
        return self.is_origin_mounted(MountInfoReader())

    @property
    def snapshot_mounted(self):
        """
        Test whether the snapshot volume for this ``Snapshot`` is currently
        mounted and in use.

        :returns: ``True`` if this snapshot is currently mounted or ``False``
                  otherwise.
        """
        return self.is_snapshot_mounted(MountInfoReader())

    @property
    def mounted(self):
        """
        Test whether either the snapshot or origin volume for this ``Snapshot``
        is currently mounted and in use.

        :returns: ``True`` if this snapshot or its origin is currently mounted
                  or ``False`` otherwise.
        """
        return self.snapshot_mounted or self.origin_mounted

    def delete(self):
        """
        Delete this snapshot.
        """
        self.provider.delete_snapshot(self.name)

    def rename(self, new_name):
        """
        Rename a snapshot within a snapshot set.

        :param new_name: The new name for the snapshot.
        """
        return self.provider.rename_snapshot(
            self.name, self.origin, new_name, self.timestamp, self.mount_point
        )

    def check_resize(self, size_policy):
        """
        Check whether this snapshot can be resized or not by calling the
        provider plugin with the updated ``size_policy``.
        """
        self.invalidate_cache()
        self.provider.check_resize_snapshot(
            self.name, self.origin, self.mount_point, size_policy
        )

    def resize(self, size_policy):
        """
        Attempt to resize this snapshot according to the updated
        ``size_policy``.
        """
        self.invalidate_cache()
        self.provider.resize_snapshot(
            self.name, self.origin, self.mount_point, size_policy
        )

    def check_revert(self):
        """
        Check whether this snapshot can be reverted or not by calling the
        provider plugin to verify the state of the snapshot.
        """
        self.provider.check_revert_snapshot(self.name, self.origin)

    def revert(self):
        """
        Request to revert a snapshot and revert the content of the origin
        volume to its state at the time of the snapshot.

        This may be deferred until the next device activation or mount
        operation for the respective volume.
        """
        self.invalidate_cache()
        self.provider.revert_snapshot(self.name)

    @abstractmethod
    def invalidate_cache(self):
        """
        Invalidate any cached data describing this snapshot.
        """

    def activate(self):
        """
        Activate this snapshot.
        """
        self.provider.activate_snapshot(self.name)
        self.invalidate_cache()

    def deactivate(self):
        """
        Deactivate this snapshot.
        """
        self.provider.deactivate_snapshot(self.name)
        self.invalidate_cache()


# pylint: disable=too-many-return-statements
def select_snapshot_set(select, snapshot_set):
    """
    Test SnapshotSet against Selection criteria.

    Test the supplied ``SnapshotSet`` against the selection criteria
    in ``select`` and return ``True`` if it passes, or ``False``
    otherwise.

    :param select: The selection criteria
    :param snapshot_set: The SnapshotSet to test
    :rtype: bool
    :returns: True if SnapshotSet passes selection or ``False``
              otherwise.
    """
    if select.name and select.name != snapshot_set.name:
        return False
    if select.uuid and select.uuid != snapshot_set.uuid:
        return False
    if select.basename and select.basename != snapshot_set.basename:
        return False
    if select.index is not None and select.index != snapshot_set.index:
        return False
    if select.timestamp and select.timestamp != snapshot_set.timestamp:
        return False
    if (
        select.nr_snapshots is not None
        and select.nr_snapshots != snapshot_set.nr_snapshots
    ):
        return False
    if select.mount_points:
        s_mount_points = sorted(select.mount_points)
        mount_points = sorted(snapshot_set.mount_points)
        if s_mount_points != mount_points:
            return False

    return True


def select_snapshot(select, snapshot):
    """
    Test SnapshotSet against Selection criteria.

    Test the supplied ``Snapshot`` against the selection criteria
    in ``select`` and return ``True`` if it passes, or ``False``
    otherwise.

    :param select: The selection criteria
    :param snapshot: The Snapshot to test
    :rtype: bool
    :returns: True if Snapshot passes selection or ``False``
              otherwise.
    """
    if not select_snapshot_set(select, snapshot.snapshot_set):
        return False
    if select.snapshot_uuid and select.snapshot_uuid != snapshot.uuid:
        return False
    if select.snapshot_name and select.snapshot_name != snapshot.name:
        return False

    return True


class FsTabReader:
    """
    A class to read and query data from an fstab file.

    This class reads an fstab-like file and provides methods to iterate
    over its entries and look up specific entries based on their properties.

    """

    # Define a named tuple to give structure to each fstab entry.
    FsTabEntry = collections.namedtuple(
        "FsTabEntry", ["what", "where", "fstype", "options", "freq", "passno"]
    )

    def __init__(self, path=ETC_FSTAB):
        """
        Initializes the FsTabReader object by reading and parsing the file.

        :param path: The path to the fstab file. Defaults to '/etc/fstab'.
        :type path: str
        :raises SnapmNotFoundError: If the specified fstab file does not exist.
        :raises SnapmSystemError: If there is an error reading the fstab file.

        """
        self.path = path
        self.entries = []
        self._read_fstab()

    def _read_fstab(self):
        """
        Private method to read and parse the fstab file.
        It populates the self.entries list.
        """
        try:
            with open(self.path, "r", encoding="utf8") as f:
                for line in f:
                    # 1. Remove end-of-line comments and trim; ignore empties.
                    line = line.split("#", 1)[0].strip()
                    if not line:
                        continue

                    # 2. Split the line into parts.
                    parts = line.split()

                    # 3. An fstab entry must have 6 fields.
                    if len(parts) != 6:
                        _log_warn("Skipping malformed %s entry: %s", self.path, line)
                        continue

                    # 4. Create a named tuple and append it to our list.
                    what, where, fstype, options, freq, passno = parts
                    try:
                        entry = self.FsTabEntry(
                            unescape_mounts(what),
                            unescape_mounts(where),
                            fstype,
                            unescape_mounts(options),
                            int(freq),
                            int(passno),
                        )
                    except ValueError:
                        # Keep as strings if non-numeric (defensive)
                        entry = self.FsTabEntry(*parts)
                    self.entries.append(entry)

        except FileNotFoundError as exc:
            _log_error("Error: The file '%s' was not found.", self.path)
            raise SnapmNotFoundError(f"FsTab file not found: {self.path}") from exc
        except IOError as e:
            _log_error("Error: Could not read the file '%s': %s", self.path, e)
            raise SnapmSystemError(f"Error reading fstab file: {self.path}") from e

    def __iter__(self):
        """
        Allows iteration over the fstab entries.

        :yields:
            A 6-tuple for each entry in the fstab file:
            (what, where, fstype, options, freq, passno)
        """
        yield from self.entries

    def lookup(self, key, value):
        """
        Finds and generates all entries matching a specific key-value pair.

        :param key: The field to search by. Must be one of 'what', 'where',
                    'fstype', 'options', 'freq', or 'passno'.
        :type key: str
        :param value: The value to match for the given key.
        :type value: str|int
        :yields: A 6-tuple for each matching fstab entry.

        :raises KeyError: If the provided key is not a valid fstab field name.
        """
        if key not in self.FsTabEntry._fields:
            raise KeyError(
                f"Invalid lookup key: '{key}'. "
                f"Valid keys are: {self.FsTabEntry._fields}"
            )

        for entry in self.entries:
            # getattr() allows us to get an attribute by its string name.
            if getattr(entry, key) == value:
                yield entry

    def __repr__(self):
        """
        Return a machine readable string representation of this FsTabReader.
        """
        return f"FsTabReader(path='{self.path}')"


def device_number(devpath: str) -> Optional[int]:
    """
    Return the device number of the block device at ``devpath``.

    :param devpath: The path to the block device to stat.
    :type devpath: ``str``
    :returns: The device number of ``devpath``, or ``None`` if it does not
              exist or is not a block device.
    :rtype: ``Optional[int]``
    """
    try:
        st = os.stat(devpath)
    except OSError as err:
        _log_debug("Cannot stat device %s: %s", devpath, err)
        return None
    if not S_ISBLK(st.st_mode):
        _log_debug("Path %s is not a block device", devpath)
        return None
    return st.st_rdev


class MountInfoReader:
    """
    A class to read and query the mount table of the calling process.

    Mounts are indexed by device number rather than by the device name
    recorded at mount time: a logical volume renamed after it was mounted
    keeps its old name in the mount table for as long as it stays mounted,
    and matching on the name then reports it as unmounted (#1030).

    ``/proc/self/mountinfo`` is read rather than ``/proc/self/mounts``
    because it reports the device number of each mount directly, so finding
    the mounts of a device costs one ``stat()`` of that device instead of
    one ``stat()`` for every entry in the table.

    The device number the kernel reports for a mount is that of the mounted
    file system, which is the ``st_rdev`` of the backing device only for a
    file system backed by a single block device. A file system with an
    anonymous superblock (btrfs, overlay) is given a device number with a
    major of zero that matches no block device at all, so those mounts are
    additionally indexed by the device named in the mount table: see
    ``_index_entry()``. That name is the one recorded at mount time, so for
    an anonymous superblock a device renamed after it was mounted is still
    reported as unmounted.
    """

    #: One parsed mount table entry. ``devno`` is the device number of the
    #: file system mounted at ``where``, in the form returned by
    #: ``os.stat().st_dev``, which is the ``st_rdev`` of the backing device
    #: for a file system backed by a single block device and an anonymous
    #: device number otherwise; ``root`` is the directory within that file
    #: system that is mounted, which is '/' for anything but a bind mount.
    MountInfoEntry = collections.namedtuple(
        "MountInfoEntry",
        [
            "mount_id",
            "parent_id",
            "devno",
            "root",
            "where",
            "options",
            "fstype",
            "what",
            "super_options",
        ],
    )

    def __init__(self, path: str = PROC_MOUNTINFO):
        """
        Initialise a ``MountInfoReader`` by reading and parsing ``path``.

        :param path: The path to the mountinfo file to read. Defaults to
                     '/proc/self/mountinfo'.
        :type path: ``str``
        :raises SnapmSystemError: If the mountinfo file cannot be read.
        """
        self.path = path
        self.entries: List["MountInfoReader.MountInfoEntry"] = []
        self._by_devno: Dict[int, List["MountInfoReader.MountInfoEntry"]] = {}
        self._read_mountinfo()

    def _parse_line(self, line: str) -> Optional["MountInfoReader.MountInfoEntry"]:
        """
        Parse one line of mountinfo data.

        The format is documented in the kernel's
        ``Documentation/filesystems/proc.rst``::

            36 35 98:0 /mnt1 /mnt2 rw,noatime - ext3 /dev/root rw,errors=continue

        A variable number of optional fields appears between the mount
        options and the '-' separator, so the fixed fields that follow are
        located relative to the separator rather than by position. No field
        before the separator can be a bare '-': the kernel escapes the
        space, tab, newline, hash and backslash characters in the path
        fields, and the optional fields are all 'tag[:value]' forms.

        :param line: The line to parse.
        :type line: ``str``
        :returns: A ``MountInfoEntry``, or ``None`` if ``line`` is malformed.
        :rtype: ``Optional[MountInfoReader.MountInfoEntry]``
        """
        fields = line.split()
        try:
            sep = fields.index("-")
        except ValueError:
            _log_warn("Skipping malformed %s line: %s", self.path, line)
            return None

        # Six fixed fields before the separator and three after it.
        if sep < 6 or len(fields) < sep + 4:
            _log_warn("Skipping malformed %s line: %s", self.path, line)
            return None

        try:
            mount_id = int(fields[0])
            parent_id = int(fields[1])
            major, minor = (int(part) for part in fields[2].split(":", maxsplit=1))
        except ValueError:
            _log_warn("Skipping malformed %s line: %s", self.path, line)
            return None

        return self.MountInfoEntry(
            mount_id,
            parent_id,
            os.makedev(major, minor),
            unescape_mounts(fields[3]),
            unescape_mounts(fields[4]),
            fields[5],
            fields[sep + 1],
            unescape_mounts(fields[sep + 2]),
            fields[sep + 3],
        )

    def _index_entry(self, entry: "MountInfoReader.MountInfoEntry"):
        """
        Add ``entry`` to the device number index.

        The index is keyed by the device numbers a caller can arrive with,
        which are the ``st_rdev`` of a block device it holds a path to. A
        file system with an anonymous superblock reports a device number
        with a major of zero that is not the ``st_rdev`` of anything, so
        such an entry is indexed under the device number of the device
        named in the mount table as well, and is found by both.

        The two sets of keys cannot collide: an anonymous device number has
        a major of zero and the device number of a block device does not.

        :param entry: The parsed mount table entry to index.
        :type entry: ``MountInfoReader.MountInfoEntry``
        """
        self._by_devno.setdefault(entry.devno, []).append(entry)

        if os.major(entry.devno) != 0 or not entry.what.startswith("/dev/"):
            return

        devno = device_number(entry.what)
        if devno is not None:
            self._by_devno.setdefault(devno, []).append(entry)

    def _read_mountinfo(self):
        """
        Read and parse the mountinfo file, populating ``self.entries`` and
        the device number index.

        :raises SnapmSystemError: If the mountinfo file cannot be read.
        """
        try:
            with open(self.path, "r", encoding="utf8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    entry = self._parse_line(line)
                    if entry is None:
                        continue
                    self.entries.append(entry)
                    self._index_entry(entry)
        except OSError as err:
            _log_error("Could not read the file '%s': %s", self.path, err)
            raise SnapmSystemError(
                f"Error reading mountinfo file: {self.path}"
            ) from err

    def __iter__(self):
        """
        Allow iteration over the parsed mount table entries.

        :yields: A ``MountInfoEntry`` for each mount.
        """
        yield from self.entries

    def lookup_device(self, devpath: str) -> List["MountInfoReader.MountInfoEntry"]:
        """
        Return the mounts of the block device at ``devpath``.

        :param devpath: The path to the block device to look up.
        :type devpath: ``str``
        :returns: The mounts of ``devpath``, in mount table order, or an
                  empty list if it is not mounted, does not exist, or is
                  not a block device.
        :rtype: ``List[MountInfoReader.MountInfoEntry]``
        """
        devno = device_number(devpath)
        if devno is None:
            return []
        return self.lookup_devno(devno)

    def lookup_devno(self, devno: int) -> List["MountInfoReader.MountInfoEntry"]:
        """
        Return the mounts of the device with device number ``devno``.

        Mounts of a file system with an anonymous superblock are returned
        for the device they were mounted by: the index carries them under
        that device as well as under the device number the kernel reports.

        :param devno: The device number of a block device to look up, in
                      the form returned by ``os.stat().st_rdev``.
        :type devno: ``int``
        :returns: The mounts of ``devno``, in mount table order, or an empty
                  list if the device is not mounted.
        :rtype: ``List[MountInfoReader.MountInfoEntry]``
        """
        return list(self._by_devno.get(devno, []))

    def lookup_mount_point(
        self, path: str
    ) -> Optional["MountInfoReader.MountInfoEntry"]:
        """
        Return the mount at ``path``, or ``None`` if nothing is mounted
        there.

        A path may appear more than once in the mount table when one mount
        is stacked over another: the last entry is the one in effect.

        :param path: The mount point to look up.
        :type path: ``str``
        :returns: The ``MountInfoEntry`` mounted at ``path``, or ``None``.
        :rtype: ``Optional[MountInfoReader.MountInfoEntry]``
        """
        found = None
        for entry in self.entries:
            if entry.where == path:
                found = entry
        return found

    def devno_mounted_at(self, devno: int, path: str) -> bool:
        """
        Test whether the device with device number ``devno`` is the device
        mounted at ``path``.

        The device number the kernel reports for a mount is not the
        ``st_rdev`` of the device it was mounted from when the file system
        has an anonymous superblock, so the two cannot be compared
        directly: this goes through the index, which resolves a device to
        its mounts either way. Call this rather than comparing
        ``entry.devno`` with a device number of your own (#1030).

        :param devno: The device number of a block device to test, in the
                      form returned by ``os.stat().st_rdev``.
        :type devno: ``int``
        :param path: The mount point to test.
        :type path: ``str``
        :returns: ``True`` if ``devno`` is mounted at ``path``, or
                  ``False`` otherwise.
        :rtype: ``bool``
        """
        entry = self.lookup_mount_point(path)
        return entry is not None and entry in self.lookup_devno(devno)

    def device_mounted(self, devpath: str) -> bool:
        """
        Test whether the block device at ``devpath`` is mounted.

        :param devpath: The path to the block device to test.
        :type devpath: ``str``
        :returns: ``True`` if ``devpath`` is mounted, or ``False`` otherwise.
        :rtype: ``bool``
        """
        return bool(self.lookup_device(devpath))

    def __repr__(self):
        """
        Return a machine readable string representation of this
        ``MountInfoReader``.
        """
        return f"MountInfoReader(path='{self.path}')"


class UtabReader:
    """
    A class to read and query the userspace mount table.

    The kernel never sees a mount option in the "x-" namespace, so
    mount(8) keeps those options in a table of its own, and umount(8)
    removes the entry for a mount point as it unmounts it. An entry
    therefore belongs to one mount: it appears when that mount is made
    and goes when it is unmounted, where the kernel's own device numbers
    and mount IDs describe a file system and are both reused by a later
    mount of the same file system at the same path.

    The table is maintained by libmount and its format is private to it,
    so only the fields this needs are read and the rest of each entry is
    passed over. A table that is not there is an empty one: nothing calls
    this to find out what is mounted, only to ask whether a mount it has
    already found carries an option, and on a system where no mount
    carries one there is no table at all.

    A table that is there and cannot be read is a different answer, and
    ``readable`` tells the two apart. Without it a transient read error
    would read as "this mount carries no option", which is the answer
    that makes a caller act.
    """

    #: One parsed userspace mount table entry.
    UtabEntry = collections.namedtuple("UtabEntry", ["what", "where", "options"])

    def __init__(self, path: str = RUN_MOUNT_UTAB):
        """
        Initialise a ``UtabReader`` by reading and parsing ``path``.

        :param path: The path to the userspace mount table to read.
                     Defaults to '/run/mount/utab'.
        :type path: ``str``
        """
        self.path = path
        self.entries: List["UtabReader.UtabEntry"] = []

        #: Whether the table was read. A table that is not there is
        #: readable and empty; one that exists and could not be read is
        #: neither, and what it would have said is unknown.
        self.readable = True

        self._read_utab()

    def _parse_line(self, line: str) -> Optional["UtabReader.UtabEntry"]:
        """
        Parse one line of userspace mount table data.

        A line is a series of space separated 'KEY=value' fields, with the
        paths escaped as they are in fstab(5)::

            SRC=/dev/vg/lv TARGET=/mnt ROOT=/ OPTS=x-snapm.managed=<uuid>

        Which keys are present depends on the mount: a bind mount carries
        a 'BINDSRC' as well, and a mount made with no userspace options
        has no 'OPTS'. Anything but the mount point and the options is
        ignored.

        :param line: The line to parse.
        :type line: ``str``
        :returns: A ``UtabEntry``, or ``None`` if ``line`` names no mount
                  point.
        :rtype: ``Optional[UtabReader.UtabEntry]``
        """
        fields = {}
        for field in line.split():
            key, _, value = field.partition("=")
            fields[key] = value

        where = fields.get("TARGET")
        if where is None:
            _log_warn("Skipping malformed %s line: %s", self.path, line)
            return None

        return self.UtabEntry(
            unescape_mounts(fields.get("SRC", "")),
            unescape_mounts(where),
            fields.get("OPTS", ""),
        )

    def _read_utab(self):
        """
        Read and parse the userspace mount table, populating
        ``self.entries``.

        A table that is not there describes no mounts, which is the answer
        on a system where nothing is mounted with a userspace option at
        all. It is not an error: the caller asks this whether a mount
        carries an option, and the answer in that case is that it does
        not.

        Any other error leaves the table unread and ``readable`` false.
        The entries stay empty so that nothing here has to cope with a
        half-read table, and a caller that would act on a mount carrying
        no option has to ask whether the table was read before believing
        it.
        """
        try:
            with open(self.path, "r", encoding="utf8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    entry = self._parse_line(line)
                    if entry is not None:
                        self.entries.append(entry)
        except FileNotFoundError as err:
            _log_debug("No userspace mount table at '%s': %s", self.path, err)
        except OSError as err:
            self.readable = False
            self.entries = []
            _log_warn("Could not read the file '%s': %s", self.path, err)

    def __iter__(self):
        """
        Allow iteration over the parsed userspace mount table entries.

        :yields: A ``UtabEntry`` for each entry.
        """
        yield from self.entries

    def lookup_mount_point(self, path: str) -> Optional["UtabReader.UtabEntry"]:
        """
        Return the userspace mount table entry for ``path``, or ``None``
        if there is none.

        The last entry for a path wins, as it does in
        ``MountInfoReader.lookup_mount_point()``. The two are asked about
        the same path and their answers are compared, so they have to
        agree about which mount a path names when one is stacked over
        another.

        :param path: The mount point to look up.
        :type path: ``str``
        :returns: The ``UtabEntry`` for ``path``, or ``None``.
        :rtype: ``Optional[UtabReader.UtabEntry]``
        """
        found = None
        for entry in self.entries:
            if entry.where == path:
                found = entry
        return found

    def has_option(self, path: str, option: str) -> bool:
        """
        Test whether the mount at ``path`` carries the mount option
        ``option``.

        :param path: The mount point to test.
        :type path: ``str``
        :param option: The option to test for, including its value.
        :type option: ``str``
        :returns: ``True`` if the mount at ``path`` carries ``option``, or
                  ``False`` otherwise.
        :rtype: ``bool``
        """
        entry = self.lookup_mount_point(path)
        if entry is None:
            return False
        return option in entry.options.split(",")

    def __repr__(self):
        """
        Return a machine readable string representation of this
        ``UtabReader``.
        """
        return f"UtabReader(path='{self.path}')"


def get_device_path(by_type: str, identifier: str) -> Optional[str]:
    """
    Translates a filesystem UUID or label to its corresponding device path
    using the blkid command.

    :param by_type: The type of identifier to search for.
    :param identifier: The UUID or label of the filesystem.

    :returns: The device path if found, otherwise None.
    :rtype: Optional[str]

    :raises ValueError: If 'identifier' is empty or 'by_type' is not 'uuid' or 'label'.
    :raises SnapmNotFoundError: If the 'blkid' command is not found on the system.
    :raises SnapmSystemError: If the 'blkid' command exits with a non-zero status
                              due to reasons other than the identifier not being found
                              (e.g., permission issues).
    :raises SnapmCalloutError: For any other unexpected errors during command execution
                               or parsing.
    """
    if by_type not in ["uuid", "label"]:
        raise ValueError("Invalid 'by_type'. Must be 'uuid' or 'label'.")
    if not identifier:
        raise ValueError("Identifier cannot be an empty string.")

    env = dict(os.environ, LC_ALL="C", LANG="C")
    try:
        command = ["blkid"]

        if by_type == "uuid":
            command.extend(["--uuid", identifier])
        else:  # by_type == "label"
            command.extend(["--label", identifier])

        # Execute the command
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
            env=env,
        )

        # The output of 'blkid --uuid <UUID>' or 'blkid --label <LABEL>' is simply the device path
        # if found. If not found, it returns a non-zero exit code, which
        # 'check=True' converts into a CalledProcessError.
        device_path = result.stdout.strip()

        if device_path:
            return device_path

        # This case should ideally not be reached if check=True is working as expected
        # for "not found" scenarios, but it's a safeguard.
        return None

    except FileNotFoundError as exc:
        _log_error(
            "Error: 'blkid' command not found. Please ensure it is installed and in your PATH."
        )
        raise SnapmNotFoundError("blkid command not found.") from exc
    except subprocess.CalledProcessError as e:
        # blkid returns 2 if the specified UUID/label is not found.
        if e.returncode == 2:
            # This is the expected behavior when the identifier is not found.
            _log_debug(
                "Identifier '%s' (%s) not found by blkid.",
                identifier,
                by_type,
            )
            return None

        # Other errors (e.g., permission denied) should still be raised.
        _log_error(
            "Error executing blkid command (return code %d): %s", e.returncode, e
        )
        _log_error("Stdout: %s", e.stdout.strip())
        _log_error("Stderr: %s", e.stderr.strip())
        raise SnapmSystemError(f"Error executing blkid command: {e}") from e
    except Exception as e:
        _log_error("An unexpected error occurred while executing blkid: %s", str(e))
        raise SnapmCalloutError(
            f"An unexpected error occurred while executing blkid: {e}"
        ) from e


def get_device_fstype(devpath: str) -> str:
    """
    Determine the file system type for the device at `devpath`.

    :param devpath: The path to the device.
    :returns: The file system type, 'xfs', 'ext4', 'swap', etc.
    :rtype: str

    :raises SnapmNotFoundError: If the device is not found.
    :raises SnapmSystemError: If the 'blkid' command exits with a non-zero status
                              due to reasons other than the identifier not being found
                              (e.g., permission issues).
    :raises SnapmCalloutError: For any other unexpected errors during command execution
                               or parsing.
    """
    if not devpath:
        raise ValueError("Device path cannot be an empty string.")
    if not os.path.exists(devpath):
        raise SnapmNotFoundError(f"Unknown device path: {devpath}")
    if not S_ISBLK(os.stat(devpath).st_mode):
        raise SnapmPathError(f"Path {devpath} is not a block device.")

    env = dict(os.environ, LC_ALL="C", LANG="C")
    try:
        command = ["blkid", "--match-tag=TYPE", "--output=value", devpath]

        # Execute the command
        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
            env=env,
        )

        # The output of 'blkid --match-tag=TYPE --output=value /path/to/dev' is simply
        # the value of the requested tag, e.g.:
        # # blkid --match-tag=TYPE --output=value /dev/fedora/root
        # xfs
        # if found. If not found, it returns a non-zero exit code, which
        # 'check=True' converts into a CalledProcessError.
        return result.stdout.strip()

    except FileNotFoundError as exc:
        _log_error(
            "Error: 'blkid' command not found. Please ensure it is installed and in your PATH."
        )
        raise SnapmNotFoundError("blkid command not found.") from exc
    except subprocess.CalledProcessError as e:
        # blkid returns 2 if the specified device path does not exist, is not a
        # block device, or if the specified tag is undefined.
        if e.returncode == 2:
            _log_debug("blkid: no TYPE for %s", devpath)
            return ""

        # Other errors (e.g., permission denied) should still be raised.
        _log_error(
            "Error executing blkid command (return code %d): %s", e.returncode, e
        )
        _log_error("Stdout: %s", e.stdout.strip())
        _log_error("Stderr: %s", e.stderr.strip())
        raise SnapmSystemError(f"Error executing blkid command: {e}") from e
    except Exception as e:
        _log_error("An unexpected error occurred while executing blkid: %s", str(e))
        raise SnapmCalloutError(
            f"An unexpected error occurred while executing blkid: {e}"
        ) from e


def resolve_device_spec(
    device_spec: str, raise_on_error: bool = False
) -> Optional[str]:
    """
    Resolve a device specification to a device path.

    Handles device specifications in the form of:
    - UUID=<uuid> - filesystem UUID
    - LABEL=<label> - filesystem label
    - PARTUUID=<partuuid> - partition UUID
    - PARTLABEL=<partlabel> - partition label
    - /dev/... - device path (returned as-is)

    Uses get_device_path() for UUID and LABEL resolution, and symlinks
    in /dev/disk/by-partuuid/ and /dev/disk/by-partlabel/ for partition
    identifiers.

    :param device_spec: The device specification to resolve.
    :type device_spec: str
    :param raise_on_error: If True, raise SnapmNotFoundError when device is not found.
                          If False, return None when device is not found.
    :type raise_on_error: bool
    :returns: The resolved device path, or None if not found and raise_on_error is False.
    :rtype: Optional[str]
    :raises SnapmNotFoundError: If the device is not found and raise_on_error is True.
    """
    if device_spec.startswith("UUID="):
        uuid = device_spec.split("=", maxsplit=1)[1]
        resolved = get_device_path("uuid", uuid)
        if resolved is None and raise_on_error:
            raise SnapmNotFoundError(f"Device with UUID '{uuid}' not found")
        return resolved
    if device_spec.startswith("LABEL="):
        label = device_spec.split("=", maxsplit=1)[1]
        resolved = get_device_path("label", label)
        if resolved is None and raise_on_error:
            raise SnapmNotFoundError(f"Device with label '{label}' not found")
        return resolved
    if device_spec.startswith("PARTUUID="):
        ident = device_spec.split("=", maxsplit=1)[1]
        cand = f"/dev/disk/by-partuuid/{ident}"
        if os.path.exists(cand):
            return cand
        if raise_on_error:
            raise SnapmNotFoundError(f"Device with PARTUUID '{ident}' not found")
        return None
    if device_spec.startswith("PARTLABEL="):
        ident = device_spec.split("=", maxsplit=1)[1]
        cand = f"/dev/disk/by-partlabel/{ident}"
        if os.path.exists(cand):
            return cand
        if raise_on_error:
            raise SnapmNotFoundError(f"Device with PARTLABEL '{ident}' not found")
        return None
    # Return the device spec as-is if it doesn't match any known prefix
    return device_spec


def find_snapset_root(snapset, fstab: FsTabReader, origin: bool = False):
    """
    Find the device that backs the root filesystem for snapshot set ``snapset``.

    If the snapset does not include the root volume look the device up via the
    fstab.

    :param snapset: The ``SnapshotSet`` to check.
    :type snapset: SnapshotSet
    :param fstab: An ``FsTabReader`` instance to use.
    :type fstab: FsTabReader
    :param origin: Always return the origin device, even if a snapshot exists
                   for the root mount point.
    :type origin: bool
    :returns: The device path for the root filesystem.
    :rtype: str
    :raises SnapmNotFoundError: If no root device can be found in the snapshot set
                                or fstab.
    """
    for snapshot in snapset.snapshots:
        if snapshot.mount_point == "/":
            if origin:
                return snapshot.origin
            return snapshot.devpath
    dev_path = None

    for entry in fstab.lookup("where", "/"):
        if not entry.what.startswith(
            ("/dev/", "UUID=", "LABEL=", "PARTUUID=", "PARTLABEL=")
        ):
            _log_warn("Ignoring unknown root device reference: %s", entry.what)
            continue
        dev_path = resolve_device_spec(entry.what, raise_on_error=False)
        if dev_path is not None:
            break

    if dev_path:
        return dev_path

    raise SnapmNotFoundError(f"Could not find root device for snapset {snapset.name}")


def normalize_mount_point(mount_point: str) -> str:
    """
    Return ``mount_point`` in the canonical form used to compare mount
    points with one another.

    A mount point written with a trailing slash, with a redundant "." or
    with repeated slashes names the same directory as its canonical form,
    and /etc/fstab accepts all of them: comparing the forms as written
    makes two names for one directory look like two mount points (#1081).

    Only the components that path resolution discards whatever they follow
    are removed, so the result names the same directory as the original on
    any file system. A ".." component is not one of them, and a path
    holding one is returned exactly as written: ".." is applied to what
    the preceding component resolves to, so collapsing it lexically
    renames the path when a symbolic link precedes it. With "/srv/link"
    pointing at "../mnt/tree", "/srv/link/../data" is "/mnt/data", and
    rewriting it to "/srv/data" would mount at a different directory
    wherever both exist. Such a path is left for mount(8) to resolve, and
    is matched against a member only when the member names it the same
    way.

    A relative path is returned unchanged: /etc/fstab mount points are
    absolute, and "none" is what a swap entry carries.

    :param mount_point: The mount point path to normalise.
    :type mount_point: ``str``
    :returns: The normalised mount point path.
    :rtype: ``str``
    """
    if not mount_point.startswith(os.sep):
        return mount_point
    components = mount_point.split(os.sep)
    if ".." in components:
        return mount_point
    # Dropping the empty components collapses repeated slashes, including
    # a leading "//". POSIX reserves that for implementation defined
    # behaviour, but Linux gives it no special meaning, and nothing here
    # treats "//opt" as a mount point distinct from "/opt".
    return os.sep + os.sep.join(c for c in components if c and c != ".")


def _snapshot_fstype(snapshot: Snapshot):
    """
    Return the file system type of the snapshot volume for ``snapshot``.

    Used for a snapshot set member with no /etc/fstab entry to take a type
    from. The type is probed from the snapshot volume itself, and is
    reported as "auto" when it cannot be: a member whose volume is
    inactive, or that holds a file system blkid does not recognise, is
    still better described by a mount that works out its own type than by
    no mount at all.

    :param snapshot: The ``Snapshot`` to probe.
    :type snapshot: Snapshot
    :returns: The file system type of the snapshot volume, or "auto".
    :rtype: str
    """
    try:
        # An unrecognised file system reads back as the empty string.
        fstype = get_device_fstype(snapshot.devpath)
    except (SnapmError, ValueError, OSError) as err:
        _log_warn(
            "Could not determine file system type of %s for mount point %s: %s",
            snapshot.devpath,
            snapshot.mount_point,
            err,
        )
        fstype = ""
    return fstype or "auto"


def _insert_mount(
    mounts: List[Tuple[str, str, str, str]], mount: Tuple[str, str, str, str]
):
    """
    Insert ``mount`` into the mount list ``mounts``, keeping each mount
    point ahead of the mount points nested beneath it.

    The entries taken from /etc/fstab are kept in the order the file gives
    them, which already mounts a parent before its children: an entry with
    no fstab line of its own has to be placed rather than appended, or a
    mount point that other entries nest within would be mounted over the
    top of them.

    :param mounts: The mount list to insert into, modified in place.
    :type mounts: List[Tuple[str, str, str, str]]
    :param mount: The ``(what, where, fstype, options)`` tuple to insert.
    :type mount: Tuple[str, str, str, str]
    """
    prefix = mount[1].rstrip("/") + "/"
    for index, entry in enumerate(mounts):
        if entry[1].startswith(prefix):
            mounts.insert(index, mount)
            return
    mounts.append(mount)


def build_snapset_mount_list(snapset: SnapshotSet, fstab: FsTabReader):
    """
    Build a list of command line mount unit definitions for the snapshot set
    ``snapset``. Mount points that are not part of the snapset are substituted
    from /etc/fstab.

    Nothing requires a snapshot set member to be listed in /etc/fstab: a
    member with a mount point that the file does not mention is included
    with the file system type probed from the snapshot volume and default
    mount options, so that mounting the set mounts all of it (#1078).

    :param snapset: The snapshot set to build a mount list for.
    :type snapset: SnapshotSet
    :param fstab: An ``FsTabReader`` instance to use.
    :type fstab: FsTabReader
    :returns: A list of 4-tuples, each containing (device_path, mount_point,
              filesystem_type, mount_options) for auxiliary mounts. The root
              filesystem ("/") and swap entries are excluded from the list.
    :rtype: List[Tuple[str, str, str, str]]
    """
    mounts = []

    # Match the fstab against the members on normalised paths. A mount
    # point written with a trailing slash names the same directory but does
    # not compare equal, and an entry that fails to match its member keeps
    # the origin device and is mounted over the snapshot that is added for
    # the member it was not recognised as (#1081).
    members = {
        normalize_mount_point(mp): snapset.snapshot_by_mount_point(mp)
        for mp in snapset.mount_points
    }

    for entry in fstab:
        what, where, fstype, options, _, _ = entry
        where = normalize_mount_point(where)
        if where == "/" or fstype == "swap":
            continue
        if where in members:
            mounts.append((members[where].devpath, where, fstype, options))
        else:
            mounts.append((what, where, fstype, options))

    # Add the members the fstab did not account for. The root file system is
    # not one of them: it is mounted by find_snapset_root(), from the set
    # when the set includes it. Sorting puts a nested mount point after the
    # mount point it nests within, so that each is placed into a list that
    # already holds its parent.
    listed = {where for _, where, _, _ in mounts}
    for mount_point in sorted(set(members) - listed):
        if mount_point == "/":
            continue
        snapshot = members[mount_point]
        _log_debug(
            "Mount point %s of snapshot set %s has no %s entry: mounting %s",
            mount_point,
            snapset.name,
            fstab.path,
            snapshot.devpath,
        )
        _insert_mount(
            mounts,
            (snapshot.devpath, mount_point, _snapshot_fstype(snapshot), "defaults"),
        )
    return mounts


def _check_snapm_dir(dirpath: str, mode: int, name: str) -> str:
    """
    Check for the presence of a snapm runtime directory and create
    it if necessary.

    :param dirpath: Path to the directory
    :param mode: Permissions mode for the directory
    :param name: Human-readable name for error messages
    :returns: The directory path
    """
    # Check if path exists and validate it's a proper directory
    existed = os.path.exists(dirpath)
    if existed:
        try:
            st = os.lstat(dirpath)
            if S_ISLNK(st.st_mode):
                raise SnapmSystemError(f"{name} {dirpath} is a symlink (not secure)")
            if not S_ISDIR(st.st_mode):
                raise SnapmSystemError(
                    f"{name} {dirpath} exists but is not a directory"
                )
        except OSError as err:
            raise SnapmSystemError(f"Failed to stat {name} {dirpath}: {err}") from err

    # Create directory if it doesn't exist
    try:
        os.makedirs(dirpath, mode=mode, exist_ok=True)
    except OSError as err:
        raise SnapmSystemError(f"Failed to create {name} {dirpath}: {err}") from err

    # Ensure correct permissions (only if directory already existed and differs)
    if existed:
        try:
            st = os.stat(dirpath)
            if (st.st_mode & 0o777) != mode:
                os.chmod(dirpath, mode)
        except OSError as err:
            raise SnapmSystemError(
                f"Failed to set permissions on {name} {dirpath}: {err}"
            ) from err

    # Validate final permissions
    try:
        st = os.stat(dirpath)
        if (st.st_mode & 0o777) != mode:
            raise SnapmSystemError(
                f"{name} {dirpath} has incorrect permissions: "
                f"{st.st_mode & 0o777:04o} (expected {mode:04o})"
            )
    except OSError as err:
        raise SnapmSystemError(f"Failed to verify {name} {dirpath}: {err}") from err

    return dirpath


__all__ = [
    "ETC_FSTAB",
    "SNAPSET_NAME",
    "SNAPSET_BASENAME",
    "SNAPSET_INDEX",
    "SNAPSET_SOURCES",
    "SNAPSET_MOUNT_POINTS",
    "SNAPSET_DEVICES",
    "SNAPSET_NR_SNAPSHOTS",
    "SNAPSET_TIME",
    "SNAPSET_TIMESTAMP",
    "SNAPSET_UUID",
    "SNAPSET_STATUS",
    "SNAPSET_AUTOACTIVATE",
    "SNAPSET_MOUNTED",
    "SNAPSET_ORIGIN_MOUNTED",
    "SNAPSET_MOUNT_ROOT",
    "SNAPSET_BOOTABLE",
    "SNAPSET_BOOT_ENTRIES",
    "SNAPSET_SNAPSHOT_ENTRY",
    "SNAPSET_REVERT_ENTRY",
    "SNAPSET_CATEGORIES",
    "SNAPSET_SNAPSHOTS",
    "SNAPSHOT_NAME",
    "SNAPSHOT_BASENAME",
    "SNAPSHOT_INDEX",
    "SNAPSHOT_ORIGIN",
    "SNAPSHOT_SOURCE",
    "SNAPSHOT_MOUNT_POINT",
    "SNAPSHOT_PROVIDER",
    "SNAPSHOT_UUID",
    "SNAPSHOT_STATUS",
    "SNAPSHOT_SIZE",
    "SNAPSHOT_FREE",
    "SNAPSHOT_SIZE_BYTES",
    "SNAPSHOT_FREE_BYTES",
    "SNAPSHOT_AUTOACTIVATE",
    "SNAPSHOT_DEV_PATH",
    "SNAPSET_INDEX_NONE",
    "SNAPSET_TIMELINE_CATEGORIES",
    "SNAPSHOT_INDEX_NONE",
    "SNAPM_VALID_NAME_CHARS",
    "SNAPM_SCHEDULE_VALID_NAME_CHARS",
    "SNAPM_DEBUG_MANAGER",
    "SNAPM_DEBUG_COMMAND",
    "SNAPM_DEBUG_REPORT",
    "SNAPM_DEBUG_SCHEDULE",
    "SNAPM_DEBUG_MOUNTS",
    "SNAPM_DEBUG_FSDIFF",
    "SNAPM_DEBUG_PLUGIN",
    "SNAPM_DEBUG_ALL",
    # Path to runtime directory
    "SNAPM_RUNTIME_DIR",
    "NAMESPACE_SNAPSHOT_SET",
    # Memory usage
    "get_current_rss",
    "get_total_memory",
    # Debug logging - subsystem name interface
    "SubsystemFilter",
    "SNAPM_SUBSYSTEM_MANAGER",
    "SNAPM_SUBSYSTEM_COMMAND",
    "SNAPM_SUBSYSTEM_REPORT",
    "SNAPM_SUBSYSTEM_SCHEDULE",
    "SNAPM_SUBSYSTEM_MOUNTS",
    "SNAPM_SUBSYSTEM_FSDIFF",
    "SNAPM_SUBSYSTEM_PLUGIN",
    # Debug logging - legacy interface
    "set_debug_mask",
    "get_debug_mask",
    # Progress log callbacks
    "register_progress",
    "unregister_progress",
    "notify_log_output",
    "ProgressAwareHandler",
    "SnapmError",
    "SnapmSystemError",
    "SnapmCalloutError",
    "SnapmNoSpaceError",
    "SnapmNoProviderError",
    "SnapmSizePolicyError",
    "SnapmExistsError",
    "SnapmSnapsetExistsError",
    "SnapmScheduleExistsError",
    "SnapmBootEntryExistsError",
    "SnapmRevertEntryExistsError",
    "SnapmBusyError",
    "SnapmPathError",
    "SnapmNotFoundError",
    "SnapmInvalidIdentifierError",
    "SnapmParseError",
    "SnapmPluginError",
    "SnapmStateError",
    "SnapmRecursionError",
    "SnapmArgumentError",
    "SnapmSystemdError",
    "SnapmSystemdPendingError",
    "SnapmTimerError",
    "SnapmLimitError",
    "SnapmMountError",
    "SnapmUmountError",
    "Selection",
    "size_fmt",
    "is_size_policy",
    "parse_size_with_units",
    "bool_to_yes_no",
    "SizePolicyType",
    "SizePolicy",
    "SnapStatus",
    "SnapshotSet",
    "Snapshot",
    "select_snapshot_set",
    "select_snapshot",
    "FsTabReader",
    "MountInfoReader",
    "UtabReader",
    "PROC_MOUNTINFO",
    "RUN_MOUNT_UTAB",
    "device_number",
    "unescape_mounts",
    "get_device_path",
    "get_device_fstype",
    "resolve_device_spec",
    "find_snapset_root",
    "build_snapset_mount_list",
    "normalize_mount_point",
]
