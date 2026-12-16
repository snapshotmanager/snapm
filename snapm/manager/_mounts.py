# Copyright Red Hat
#
# snapm/manager/_mounts.py - Snapshot Manager mount support
#
# This file is part of the snapm project.
#
# SPDX-License-Identifier: Apache-2.0
"""
Mount integration for snapshot manager
"""

from subprocess import run, CalledProcessError, TimeoutExpired
from typing import Dict, Iterable, List, Optional, Union
from abc import ABC, abstractmethod
from stat import S_ISDIR, S_ISLNK, S_IWGRP, S_IWOTH
import collections
import logging
import shlex
import os.path
import os

from snapm import (
    SNAPM_SUBSYSTEM_MOUNTS,
    SnapmError,
    SnapmNotFoundError,
    SnapmCalloutError,
    SnapmPathError,
    SnapmSystemError,
    SnapmArgumentError,
    SnapmMountError,
    SnapmUmountError,
    Selection,
    SnapshotSet,
    MountInfoReader,
    UtabReader,
    select_snapshot_set,
    device_number,
    FsTabReader,
    unescape_mounts,
    get_device_fstype,
    resolve_device_spec,
    find_snapset_root,
    build_snapset_mount_list,
    normalize_mount_point,
)

from ._mountstate import (
    MOUNT_STATE_LOCK_TIMEOUT,
    MountStateDir,
    MountStateRecord,
    mount_state_lock,
)

_log = logging.getLogger(__name__)

_log_debug = _log.debug
_log_info = _log.info
_log_warn = _log.warning
_log_error = _log.error


def _log_debug_mounts(msg, *args, **kwargs):
    """A wrapper for mounts subsystem debug logs."""
    _log.debug(msg, *args, extra={"subsystem": SNAPM_SUBSYSTEM_MOUNTS}, **kwargs)


#: Path to /proc/self/mounts
PROC_MOUNTS = "/proc/self/mounts"

#: List of API file systems to rbind if present and a mount point.
_BIND_MOUNTS: List[str] = [
    "/dev",
    "/proc",
    "/run",
    "/sys",
]

#: Timeout for mount helper programs
_SNAPM_MOUNT_HELPER_TIMEOUT = int(os.getenv("SNAPM_MOUNT_TIMEOUT", "60"))

#: Path to container overlay bind mount
_CONTAINERS_OVERLAY = "/var/lib/containers/storage/overlay"

#: Mount option marking a mount as one snapm made (#1027)
_SNAPM_MANAGED_OPTION = "x-snapm.managed"

#: Taken from kernel source: fs/xfs/libxfs/xfs_log_format.h:
_XFS_UQUOTA_ACCT = 0x0001  # user quota accounting ON
_XFS_UQUOTA_ENFD = 0x0002  # user quota limits enforced
_XFS_GQUOTA_ACCT = 0x0040  # group quota accounting ON
_XFS_GQUOTA_ENFD = 0x0080  # group quota limits enforced
_XFS_PQUOTA_ACCT = 0x0008  # project quota accounting ON
_XFS_PQUOTA_ENFD = 0x0200  # project quota limits enforced

#: Prefix for the output of the "print qflags" command.
_QFLAGS_PREFIX = "qflags = "


def _sanitize_environment():
    """
    Sanitize the environment for callouts.

    :returns: An environment dictionary stripped of locale related keys
              and with "LC_ALL=C".
    :rtype: ``Dict[str, str]``
    """
    _env_filter_keys = (
        "LANG",
        "LC_CTYPE",
        "LC_NUMERIC",
        "LC_TIME",
        "LC_COLLATE",
        "LC_MONETARY",
        "LC_MESSAGES",
        "LC_PAPER",
        "LC_NAME",
        "LC_ADDRESS",
        "LC_TELEPHONE",
        "LC_MEASUREMENT",
        "LC_IDENTIFICATION",
        "LC_ALL",
    )
    return {"LC_ALL": "C"} | {
        k: v for k, v in os.environ.items() if k not in _env_filter_keys
    }


#: Environment for mount callouts
_CALLOUT_ENV = _sanitize_environment()


# pylint: disable=too-many-branches
def _get_xfs_quota_options(devpath: str) -> str:
    """
    Return appropriate XFS quota mount options for the file system contained
    on the block device at `devpath`.

    These must be passed to avoid destroying any existing quota information:

        https://github.com/lvmteam/lvm2/issues/182
        https://github.com/storaged-project/libblockdev/pull/1132

    :param devpath: The path to the block device to examine.
    :returns: A comma-separated string list of mount options.
    :rtype: ``str``
    """
    xfs_db_cmd = ["xfs_db", "-r", devpath, "-c", "sb 0", "-c", "print qflags"]
    try:
        result = run(
            xfs_db_cmd,
            env=_CALLOUT_ENV,
            check=True,
            capture_output=True,
            encoding="utf8",
            timeout=_SNAPM_MOUNT_HELPER_TIMEOUT,
        )
    except FileNotFoundError as err:
        raise SnapmCalloutError(
            f"xfs_db not found while examining '{devpath}': {err}"
        ) from err
    except TimeoutExpired as err:
        raise SnapmCalloutError(
            f"Timed out obtaining XFS quota flags for '{devpath}': {err}"
        ) from err
    except CalledProcessError as err:
        raise SnapmCalloutError(
            f"Failed to obtain XFS quota flags value for '{devpath}': {err.stderr}"
        ) from err

    qflags_str = result.stdout.strip()

    def _malformed_qflags():
        return SnapmCalloutError(
            f"Malformed qflags value from xfs_db for '{devpath}': {qflags_str}"
        )

    if not qflags_str.startswith(_QFLAGS_PREFIX):
        raise _malformed_qflags()

    try:
        qflags = int(qflags_str.removeprefix(_QFLAGS_PREFIX), 0)
    except ValueError as err:
        raise _malformed_qflags() from err

    options = []

    if qflags & _XFS_UQUOTA_ACCT:
        if qflags & _XFS_UQUOTA_ENFD:
            options.append("uquota")
        else:
            options.append("uqnoenforce")
    if qflags & _XFS_GQUOTA_ACCT:
        if qflags & _XFS_GQUOTA_ENFD:
            options.append("gquota")
        else:
            options.append("gqnoenforce")
    if qflags & _XFS_PQUOTA_ACCT:
        if qflags & _XFS_PQUOTA_ENFD:
            options.append("pquota")
        else:
            options.append("pqnoenforce")
    return ",".join(options)


def _path_within(path: str, prefix: str) -> bool:
    """
    Test whether ``path`` is ``prefix`` or lies beneath it.

    The comparison is made on whole path components, so that a path that
    merely shares a textual prefix, such as "/run-data" against "/run",
    is not taken to be beneath it.

    :param path: The path to test.
    :type path: ``str``
    :param prefix: The ancestor path to test against.
    :type prefix: ``str``
    :returns: ``True`` if ``path`` is ``prefix`` or lies beneath it.
    :rtype: ``bool``
    """
    return path == prefix or path.startswith(prefix.rstrip("/") + "/")


def _under_api_bind(mount_point: str, api_binds: Iterable[str]) -> bool:
    """
    Test whether ``mount_point`` is one of the API file systems in
    ``api_binds``, or lies beneath one.

    :param mount_point: The mount point path to test.
    :type mount_point: ``str``
    :param api_binds: The API file system paths that were bind mounted.
    :type api_binds: ``Iterable[str]``
    :returns: ``True`` if the path is at or beneath an API bind mount.
    :rtype: ``bool``
    """
    return any(_path_within(mount_point, api) for api in api_binds)


def _supplied_by_api_bind(
    mount_point: str, snapset_mounts: Iterable[str], api_binds: Iterable[str]
) -> bool:
    """
    Test whether the mount at ``mount_point`` is already supplied by one of
    the API file system bind mounts taken from the host.

    A bind mount carries the host's mounts in recursively, so everything
    beneath it is already there, up to the point where a snapshot set
    member is mounted over the top of it. A path at or beneath such a
    member is no longer supplied by the bind: the member occludes it, and
    whatever belongs there has to be mounted again on top of the member
    (#1080).

    Only a member that is itself beneath an API bind can occlude one. The
    root member is mounted before the binds are made, so it lies beneath
    them rather than over them, and must not be read as covering the whole
    tree.

    ``api_binds`` is the set of binds that were made, not the set that was
    wanted: a bind that was passed over, because the host path is not a
    mount point or the snapshot root has no directory to mount it on,
    supplies nothing, and what belongs beneath it has to be mounted here.

    :param mount_point: The mount point path to test.
    :type mount_point: ``str``
    :param snapset_mounts: The mount points of the snapshot set members.
    :type snapset_mounts: ``Iterable[str]``
    :param api_binds: The API file system paths that were bind mounted.
    :type api_binds: ``Iterable[str]``
    :returns: ``True`` if an API bind mount already supplies the path.
    :rtype: ``bool``
    """
    if not _under_api_bind(mount_point, api_binds):
        return False
    # A member covers itself, so this also declines to skip a member.
    return not any(
        _path_within(mount_point, mp)
        for mp in snapset_mounts
        if _under_api_bind(mp, api_binds)
    )


def managed_option(snapset_uuid: str) -> str:
    """
    Return the mount option marking a mount as made by snapm for the
    snapshot set with UUID ``snapset_uuid``.

    The option is in the "x-" namespace, so the kernel never sees it:
    mount(8) keeps it in /run/mount/utab and findmnt(8) reports it
    alongside the kernel's own options. It names the snapshot set that is
    mounted, and makes every mount snapm made findable wherever it is::

        # findmnt -m -o TARGET,OPTIONS -O x-snapm.managed

    The set is named by UUID rather than by ``SnapshotSet`` because a
    mount provenance record has only the UUID to hand.

    :param snapset_uuid: The UUID of the snapshot set being mounted.
    :type snapset_uuid: ``str``
    :returns: The mount option marking a mount of that snapshot set.
    :rtype: ``str``
    """
    return f"{_SNAPM_MANAGED_OPTION}={snapset_uuid}"


def _merge_options(opts_a, opts_b):
    """
    Merge two comma-separated mount options strings.

    :param opts_a: The first set of options.
    :param opts_b: The second set of options.
    :returns: Merged "opts_a,opts_b"
    :rtype: ``str``
    """
    return ",".join(filter(None, [opts_a, opts_b]))


def _get_xfs_options(devpath: str) -> str:
    """
    Return appropriate options for mounting an XFS file system, including
    specifying "nouuid" to avoid UUID clashes, and appropriate quota flags
    for the current file system state.

    :param devpath: The path to the block device to examine.
    :returns: A comma-separated string list of mount options.
    :rtype: ``str``
    """

    # Always use "nouuid" when mounting XFS.
    options = "nouuid"

    return _merge_options(options, _get_xfs_quota_options(devpath))


def _mount(
    what: str,
    where: str,
    fstype: Optional[str] = None,
    options: str = "defaults",
    readonly: bool = False,
    rbind: bool = False,
    rprivate: bool = False,
    unbindable: bool = False,
):
    """
    Call the mount program to mount a file system.

    :param what: The source for the mount operation.
    :param where: The path to the mount point.
    :param fstype: An optional file system type.
    :param options: Options to pass to the mount program.
    :param readonly: Mount the filesystem read-only.
    :param rbind: Perform a recursive bind mount.
    :param rprivate: Make the mount point private recursively.
    :param unbindable: Make the mount point unbindable.
    """
    mount_cmd = ["mount"]

    if readonly:
        if options in ("defaults", ""):
            options = "ro"
        else:
            options = _merge_options(options, "ro")

    what = resolve_device_spec(what, raise_on_error=True)

    if not rbind and not fstype:
        fstype = get_device_fstype(what)
    elif not rbind and fstype == "auto":
        # "auto" is not a file system type: it is a request that one be
        # worked out. Work it out here rather than leaving it to the
        # kernel, so that an XFS file system gets the nouuid and quota options
        # it has to be mounted with whether or not its type was named (#1078).
        # Unlike an unspecified type this is only an improvement on what
        # was asked for: leave the request as it stands if the source
        # cannot be probed, since mount(8) handles types this cannot, such
        # as a network file system with no block device to probe.
        try:
            fstype = get_device_fstype(what)
        except (SnapmError, ValueError, OSError) as err:
            _log_debug_mounts(
                "Could not determine file system type of %s: %s", what, err
            )

    if fstype and fstype == "xfs":
        options = ",".join(filter(None, [options, _get_xfs_options(what)]))
    if fstype:
        mount_cmd.extend(["--type", fstype])
    if rbind:
        mount_cmd.append("--rbind")

    mount_cmd.extend(["--options", options, what, where])
    _run_mount(mount_cmd, what, where)

    # Change the propagation type with a second call to mount(8). Given on
    # the same command line as the mount, a "--make-*" flag is applied by a
    # second mount(2) that rewrites the userspace mount table entry, taking
    # the "x-" options recorded with the mount out with it (#1027).
    for flag in filter(
        None,
        [
            "--make-rprivate" if rprivate else None,
            "--make-unbindable" if unbindable else None,
        ],
    ):
        _run_mount(["mount", flag, where], what, where)


def _run_mount(mount_cmd: List[str], what: str, where: str):
    """
    Call the mount program and turn its failures into snapm exceptions.

    :param mount_cmd: The mount command line to run.
    :param what: The source of the mount operation, for error reporting.
    :param where: The mount point, for error reporting.
    """
    _log_debug_mounts("Calling %s", " ".join(mount_cmd))
    try:
        run(
            mount_cmd,
            env=_CALLOUT_ENV,
            check=True,
            capture_output=True,
            encoding="utf8",
            timeout=_SNAPM_MOUNT_HELPER_TIMEOUT,
        )
    except TimeoutExpired as err:
        raise SnapmCalloutError(
            f"Timed out calling mount for {what} -> {where}: {err}"
        ) from err
    except CalledProcessError as err:
        raise SnapmMountError(what, where, err.returncode, err.stderr.strip()) from err


def _umount(where: str):
    """
    Call the umount program to unmount a file system.

    :param where: The mount point to be unmounted.
    """
    umount_cmd = ["umount", where]
    _log_debug_mounts("Calling %s", " ".join(umount_cmd))
    try:
        run(
            umount_cmd,
            env=_CALLOUT_ENV,
            check=True,
            capture_output=True,
            encoding="utf8",
            timeout=_SNAPM_MOUNT_HELPER_TIMEOUT,
        )
    except TimeoutExpired as err:
        raise SnapmCalloutError(f"Timed out calling umount for {where}: {err}") from err
    except CalledProcessError as err:
        raise SnapmUmountError(where, err.returncode, err.stderr.strip()) from err


class ProcMountsReader:
    """Reader for /proc/mounts format files."""

    # Define a named tuple to give structure to each /proc/mounts entry.
    MountsEntry = collections.namedtuple(
        "MountsEntry", ["what", "where", "fstype", "options", "freq", "passno"]
    )

    def __init__(self, path=PROC_MOUNTS):
        """Initialize with the path to a mounts file.

        :param path: Path to the mounts file (e.g., '/proc/mounts')
        """
        self.path = path

    @property
    def entries(self):
        """Iterate over all entries in the mounts file.

        :returns: Yields ``MountsEntry`` objects for each well-formed line.
        """
        with open(self.path, "r", encoding="utf8") as fp:
            for line in fp:
                line = line.strip()
                if not line:
                    continue

                parts = line.split()
                if len(parts) == 6:
                    # Unescape the device and mount point paths
                    # /proc/mounts uses octal escape sequences for special characters
                    what = unescape_mounts(parts[0])
                    where = unescape_mounts(parts[1])

                    # Create entry with unescaped paths
                    yield self.MountsEntry(what, where, *parts[2:])
                else:
                    _log_warn("Skipping malformed %s line: %s", self.path, line)

    def lookup(self, key, value):
        """
        Find and generate all entries matching a specific key-value pair.

        :param key: The field to search by. Must be one of 'what', 'where',
                    'fstype', 'options', 'freq', or 'passno'.
        :type key: str
        :param value: The value to match for the given key.
        :type value: str|int
        :yields: A ``MountsEntry`` for each matching mounts entry.

        :raises KeyError: If the provided key is not a valid mounts field name.
        """
        if key not in self.MountsEntry._fields:
            raise KeyError(
                f"Invalid lookup key: '{key}'. "
                f"Valid keys are: {self.MountsEntry._fields}"
            )

        for entry in self.entries:
            if getattr(entry, key) == value:
                yield entry

    def submounts(self, root):
        """Iterate over submounts under the given mount point root.

        :param root: The mount point root (e.g., '/run/snapm/mounts/before-upgrade')
        :returns: Yields ``MountsEntry`` objects for submounts under root.
        """
        root_prefix = root.rstrip("/") + "/"
        for entry in self.entries:
            if entry.where.startswith(root_prefix):
                yield entry


class MountBase(ABC):
    """
    An abstract base class representing a file system mount.
    """

    TYPE = "Base"  #: Description of the type of mount object.

    def __init__(self, mount_root: str, name: str):
        """
        Initialise base mount state.

        :param mount_root: The absolute path to the root directory of this
                           mount.
        :type mount_root: ``str``
        :raises SnapmPathError: If mount_root is not a directory.
        """
        if not os.path.isdir(mount_root):
            raise SnapmPathError(f"Mount path {mount_root} is not a directory.")

        self.root: str = mount_root
        self.name: str = name
        self.snapset: Optional[SnapshotSet] = None

    def _check_submounts(
        self,
        mount_points: Iterable[str],
        submounts: List[str],
        name_map: Optional[Dict[str, str]] = None,
    ):
        """
        Verify that the expected submounts (both device file systems and API
        file system mounts) are present under ``self.root``.

        :param mount_points: The list of expected device mount points to check.
        :type mount_points: ``Iterable[str]``
        :param submounts: A list of present submounts for this mount to be
                          checked against the expected device and API file
                          system mount points.
        :type submounts: ``List[str]``
        :param name_map: A map of mount points to device names for logging.
        :type name_map: ``Dict[str, str]``
        """
        # Check device and API file system submounts
        checked = {mp: False for mp in mount_points if mp != "/"}
        bind_checked = {mp: False for mp in _BIND_MOUNTS}

        # Don't try to check the overlay bind mount
        checked.pop(_CONTAINERS_OVERLAY, None)

        for abs_mount_path in submounts:
            rel_mount_path = (
                abs_mount_path.removeprefix(self.root)
                if self.root != "/"
                else abs_mount_path
            )
            path_is_mount = os.path.ismount(abs_mount_path)
            if rel_mount_path in checked:
                checked[rel_mount_path] = path_is_mount
            elif rel_mount_path in bind_checked:
                bind_checked[rel_mount_path] = path_is_mount

        if not all(checked.values()):
            _log_warn("Missing snapshot set submounts for %s:", self.name)
            for mount_point in [mp for mp in checked if not checked[mp]]:
                _log_warn(
                    "  Missing: %s (%s)",
                    mount_point,
                    name_map.get(mount_point, "??") if name_map else "??",
                )

        if not all(bind_checked.values()):
            _log_warn("Missing API file system submounts for %s:", self.name)
            for mount_point in [mp for mp in bind_checked if not bind_checked[mp]]:
                _log_warn("  Missing: %s", mount_point)

    @property
    def mounted(self):
        """
        Determine whether this snapshot set mount is currently mounted.
        """
        return os.path.ismount(self.root)

    def mount(self):
        """
        Mount the configured file system and its submounts at `self.root`.
        """
        if self.mounted:
            _log_info("%s %s already mounted at '%s'", self.TYPE, self.name, self.root)
            return
        self._do_mount()

    @abstractmethod
    def _do_mount(self):
        """
        Hook invoked to mount a tree.

        Subclasses implement mount behaviour such as mounting snapshots and
        bind mounting API and runtime file systems.
        """

    def umount(self):
        """
        Unmount the configured file system and its submounts from `self.root`.
        """
        if not self.mounted:
            _log_warn("%s mount at '%s' is not mounted", self.TYPE, self.root)
            return
        self._do_umount()

    @abstractmethod
    def _do_umount(self):
        """
        Hook invoked to unmount a tree.

        Subclasses implement unmount behaviour such as umounting snapshots and
        umounting API and runtime file systems.
        """

    @abstractmethod
    def _chroot(self):
        """
        Hook invoked to obtain an appropriate chroot command list for this
        mount.

        :returns: A command list including an appropriate chroot invocation
                  if necessary.
        :rtype: ``List[str]``
        """

    def exec(self, command: Union[str, Iterable[str]]) -> int:
        """
        Execute a ``command`` chrooted inside this mount namespace.

        We explicitly trust the caller-provided command since snapm requires
        root privileges for all operations.

        :param command: A command and its arguments, suitable for passing to
                        ``shlex.split()``.
        """
        if not self.mounted:
            raise SnapmPathError(
                f"{self.TYPE} {self.name} is not mounted at {self.root}"
            )
        if isinstance(command, str):
            try:
                cmd_args = shlex.split(command)
            except ValueError as err:
                raise SnapmArgumentError(
                    f"Cannot parse command string: {command}"
                ) from err
        else:
            cmd_args = list(command)

        chroot_cmd = list(self._chroot())

        chroot_cmd.extend(cmd_args)
        _log_debug_mounts(
            "Invoking snapshot set chroot command: %s", " ".join(chroot_cmd)
        )
        try:
            status = run(chroot_cmd, check=False)
        except FileNotFoundError as err:  # pragma: no cover
            _log_error("Failed to execute chroot command: %s", err)
            return 127
        return status.returncode


class Mount(MountBase):
    """
    Representation of a mounted snapshot set, including snapshot set mounts,
    non-snapshot mounts from /etc/fstab, and bind mounts for API file systems.
    """

    TYPE = "Snapshot set"

    def __init__(
        self,
        snapset: SnapshotSet,
        mount_root: str,
        discover: bool = False,
        root_device: Optional[str] = None,
    ):
        """
        Initialize a new Mount instance for the given snapshot set. If ``discover``
        is ``True`` validate that the ``mount_root`` is an existing mount point for
        the snapshot set and check for the presence of expected submounts.

        :param snapset: The snapshot set to mount or represent.
        :type snapset: ``SnapshotSet``
        :param mount_root: The absolute path to the root directory where the snapshot
                           set will be mounted or is already mounted.
        :type mount_root: ``str``
        :param discover: If True, validate that mount_root is an existing mount point
                         and discover its submounts. If False, prepare a new mount
                         object without validation.
        :type discover: ``bool``
        :param root_device: The device to mount at ``mount_root``. One is
                            looked up with ``find_snapset_root()`` when it is
                            ``None``.
        :type root_device: ``Optional[str]``
        :raises SnapmPathError: If mount_root is not a directory, or if discover is True
                                and mount_root is not a mount point.
        """
        super().__init__(mount_root, snapset.name)

        _log_debug("Building snapshot set Mount instance for %s", snapset.name)

        # The snapshot set that this mount belongs to.
        self.snapset: Optional[SnapshotSet] = snapset

        # The device to mount at self.root.
        self.root_device: Optional[str] = root_device

        if discover:
            if not os.path.ismount(mount_root):
                raise SnapmPathError(f"Mount path {mount_root} is not a mount point.")
            pmr = ProcMountsReader()
            submounts = [mnt.where for mnt in pmr.submounts(self.root)]
            submounts.sort(key=lambda mnt: mnt.count("/"), reverse=True)
            _log_debug_mounts("Submounts by depth (%s)", self.snapset.name)
            for submount in submounts:
                _log_debug_mounts(submount)

            name_map = {
                mp: self.snapset.snapshot_by_source(mp).name
                for mp in self.snapset.mount_points
            }
            self._check_submounts(
                self.snapset.mount_points, submounts, name_map=name_map
            )

    def _bind_api_filesystems(self, options: str) -> List[str]:
        """
        Recursively bind mount the host's API file systems into this mount.

        Not every API file system is necessarily mounted: one that the host
        does not have mounted, or that the snapshot root has no directory
        to receive, is passed over. The caller decides what the mount tree
        already holds from what was mounted here, so the paths that were
        bound are returned rather than assumed (#1080).

        :param options: Mount options to apply to each bind mount.
        :type options: ``str``
        :returns: The API file system paths that were bind mounted.
        :rtype: ``List[str]``
        """
        bound = []
        for what in _BIND_MOUNTS:
            if not os.path.exists(what) or not os.path.ismount(what):
                continue
            where = os.path.join(self.root, what.lstrip("/"))
            if not os.path.isdir(where):
                _log_warn(
                    "Bind mount point %s does not exist in snapshot set %s, skipping mount",
                    where,
                    self.snapset.name,
                )
                continue
            _mount(what, where, options=options, rbind=True, rprivate=True)
            bound.append(what)
        return bound

    def _rollback_mount(self, err: Exception):
        """
        Unmount whatever a failed mount operation left behind.

        :param err: The error that failed the mount operation.
        :type err: ``Exception``
        """
        _log_warn(
            "Mount operation failed for %s at %s: %s. Rolling back.",
            self.snapset.name,
            self.root,
            err,
        )
        # Discover all submounts and unmount in depth-first order.
        pmr = ProcMountsReader()
        rollback_mounts = [submount.where for submount in pmr.submounts(self.root)]
        rollback_mounts.append(self.root)  # Include root itself
        rollback_mounts.sort(key=lambda mp: mp.count("/"), reverse=True)

        for mount_path in rollback_mounts:
            if not os.path.ismount(mount_path):
                continue
            try:
                _umount(mount_path)
            except SnapmUmountError as cleanup_err:
                _log_warn("Failed to roll back mount '%s': %s", mount_path, cleanup_err)

    def _do_mount(self):
        """
        Mount the configured snapshot set and its submounts at `self.root`.
        """
        # Tag every mount in the tree so that an administrator can list the
        # mounts snapm made, wherever they are, with
        # "findmnt -O x-snapm.managed" (#1027).
        managed = managed_option(str(self.snapset.uuid))

        try:
            # 0. Initialise FsTabReader
            fstab = FsTabReader()

            # 1. Find and mount the snapshot set root filesystem and make it
            #    unbindable. The caller settles the root device when there is
            #    a provenance record to agree with (#1031).
            root_device = self.root_device or find_snapset_root(self.snapset, fstab)
            try:
                root_opts = next(fstab.lookup("where", "/")).options
            except StopIteration:
                _log_warn("No entry matching mount point '/' found in fstab")
                root_opts = "defaults"
            _mount(
                root_device,
                self.root,
                options=_merge_options(root_opts, managed),
                unbindable=True,
            )

            # 2. Recursively bind mount API file systems from the host. This
            #    must happen straight after mounting '/', so that any auxiliary
            #    mount points beneath an API bind mount are not shadowed.
            api_binds = self._bind_api_filesystems(managed)

            # 3. Build an auxiliary mount list from the SnapshotSet/FsTabReader.
            mount_list = build_snapset_mount_list(self.snapset, fstab)

            # 4. Mount the discovered auxiliary mount points, skipping the
            #    ones an API bind mount already supplies. A bind carries the
            #    host's mounts in recursively, including the ones an
            #    administrator overrode (/dev/hugepages, /dev/mqueue,
            #    /dev/shm), so an fstab entry nested in one is already
            #    there. That stops where a snapshot set member is mounted
            #    over the bind: the member and anything beneath it have to
            #    be mounted here (#1080).
            # The mount list carries normalised mount points, so compare
            # the members in the same form (#1081).
            snapset_mounts = {
                normalize_mount_point(mp) for mp in self.snapset.mount_points
            }
            for mount_spec in mount_list:
                what, where, fstype, options = mount_spec
                if _supplied_by_api_bind(where, snapset_mounts, api_binds):
                    _log_debug_mounts(
                        "Mount point %s is provided by an API file system "
                        "bind mount, skipping mount",
                        where,
                    )
                    continue
                where = os.path.join(self.root, where.lstrip("/"))
                if not os.path.isdir(where):
                    _log_warn(
                        "Mount point %s does not exist in snapshot set %s, skipping mount",
                        where,
                        self.snapset.name,
                    )
                    continue
                _mount(
                    what, where, fstype=fstype, options=_merge_options(options, managed)
                )

        except (ValueError, SnapmError, StopIteration) as err:
            self._rollback_mount(err)
            raise

    def _do_umount(self):
        """
        Unmount the configured snapshot set and its submounts from `self.root`.
        """
        # 1. Discover and unmount each submount under self.root
        pmr = ProcMountsReader()
        submounts = [mnt.where for mnt in pmr.submounts(self.root)]
        submounts.sort(key=lambda mnt: mnt.count("/"), reverse=True)

        # Work around #586
        failed_netns_mounts = []

        for submount in submounts:
            _log_debug_mounts(
                "Attempting to unmount %s (%s)", submount, self.snapset.name
            )
            try:
                if submount == os.path.join(self.root, "run") and failed_netns_mounts:
                    for netns_mount in failed_netns_mounts.copy():
                        try:
                            _umount(netns_mount)
                            failed_netns_mounts.remove(netns_mount)
                        except SnapmUmountError as err:
                            _log_warn(
                                "Unable to unmount %s after retry: %s", netns_mount, err
                            )
                _umount(submount)
            except SnapmUmountError as err:
                if "/run/netns/netns-" in submount and "not mounted" in err.stderr:
                    failed_netns_mounts.append(submount)
                else:
                    raise

        # 1b. Warn if any netns submounts failed to unmount
        if failed_netns_mounts:
            _log_warn(
                "Failed to remove all netns submounts, manual cleanup required: %s",
                ", ".join(failed_netns_mounts),
            )  # pragma: no cover

        # 2. Unmount the root mount at self.root
        _log_debug_mounts("Attempting to unmount snapshot set root: %s", self.root)
        _umount(self.root)

    def _chroot(self):
        """
        Return a chrooted command list for this snapshot set mount.

        :returns: A command list including an appropriate chroot invocation
                  if necessary.
        :rtype: ``List[str]``
        """
        return ["chroot", self.root]


class SysMount(MountBase):
    """
    A class representing the system root file system tree mounted at '/'.
    """

    TYPE = "System root"

    def __init__(self):
        """
        Initialize a new SysMount instance for the root file system.

        :raises SnapmPathError: If root is not a directory, or not a mount
                                point. This should never happen for the root
                                file system.
        """
        super().__init__("/", "System Root")
        self.snapset: Optional[SnapshotSet] = None

        _log_debug("Building SysMount instance")

        if not os.path.ismount(self.root):
            raise SnapmPathError(f"Mount path {self.root} is not a mount point.")
        pmr = ProcMountsReader()
        submounts = [mnt.where for mnt in pmr.submounts(self.root)]
        submounts.sort(key=lambda mnt: mnt.count("/"), reverse=True)
        _log_debug_mounts("Submounts by depth (%s)", self.name)
        for submount in submounts:
            _log_debug_mounts(submount)
        name_map = {
            mnt.where: os.path.basename(mnt.what)
            for mnt in pmr.submounts("/")
            if mnt.what.startswith(os.sep)
        }
        mount_points = name_map.keys()
        self._check_submounts(mount_points, submounts, name_map=name_map)

    def _do_mount(self):
        """
        Dummy template mount method hook for the system root file system.
        """
        # Unreachable sanity check: ``MountBase.mount()`` will already reject
        # an attempt to mount a mounted file system.
        raise SnapmPathError("Root file system is already mounted")

    def _do_umount(self):
        """
        Template unmount method hook. Always rejects attempts to unmount
        the root file system.
        """
        raise SnapmPathError("Root file system cannot be unmounted")

    def _chroot(self):
        """
        Return a non-chrooted command list for the root file system mount.

        :returns: A command list including an appropriate chroot invocation
                  if necessary.
        :rtype: ``List[str]``
        """
        return []


class Mounts:
    """
    A high-level interface for mounting, unmounting and enumerating snapshot
    set mounts in the snapm runtime directory (normally /run/snapm/mounts).
    """

    def __init__(self, manager, mounts_dir: str, state_dir: str, lock_dir: str):
        """
        Initialise a new ``Mounts`` object.

        :param manager: The ``Manager`` object that this instance belongs to.
        :param mounts_dir: The directory under which mounts are managed.
        :param state_dir: The directory holding the mount provenance
                          records (#1025).
        :param lock_dir: The directory holding the lock that serialises
                         changes to the mount state.
        """
        self._manager = manager
        self._lock_dir = lock_dir
        #: How long to wait for the mount state lock. Overridden by the
        #: tests, which have no reason to wait out the default.
        self._lock_timeout = MOUNT_STATE_LOCK_TIMEOUT
        # Every mount lookup is a string comparison against a path the
        # kernel reported, and the kernel reports resolved paths: canonicalise
        # the base once here so that the paths built from it match (#1029).
        self._root = os.path.realpath(mounts_dir)
        self._state = MountStateDir(state_dir)
        self._mounts = []
        self._sys_mount = SysMount()
        self.discover_mounts()

    def _snapset_mounts(self, snapset: SnapshotSet) -> List[Mount]:
        """
        Return the mounts for ``snapset``, in discovery order.

        :param snapset: The snapshot set to look up.
        :returns: A list of ``Mount`` objects, empty if the set is not mounted.
        """
        return [mount for mount in self._mounts if mount.snapset.name == snapset.name]

    def _canonical_mount(self, snapset: SnapshotSet) -> Optional[Mount]:
        """
        Return the canonical mount for ``snapset``.

        A snapshot set may be mounted at more than one path at a time: the
        canonical mount is the first one discovered or created, and is the
        mount reported as the set's mount root. Entries describing a path
        that is no longer mounted, or one the records no longer account
        for, are dropped by ``_forget_stale_mounts()`` and
        ``_recorded_mounts()``, which every caller runs first.

        :param snapset: The snapshot set to look up.
        :returns: A ``Mount`` object, or ``None`` if the set is not mounted.
        """
        candidates = self._snapset_mounts(snapset)
        return candidates[0] if candidates else None

    def _default_mount_path(self, snapset: SnapshotSet) -> str:
        """
        Return the path at which ``snapset`` is mounted beneath the default
        mounts directory.

        :param snapset: The snapshot set to build a mount path for.
        :returns: The absolute mount path for the snapshot set.
        :raises SnapmPathError: If the set name does not name a path directly
                                beneath the mounts directory.
        """
        # The mounts directory is already canonical, and the final component
        # is deliberately left unresolved: it is the path to be created, and
        # a symbolic link planted there is refused by the mount point checks
        # in mount(), not treated as a malformed set name.
        path = os.path.normpath(os.path.join(self._root, snapset.name))

        # The set name has to contribute exactly one path component: '..' and
        # the empty name both resolve back to the base or above it (#1026).
        if os.path.dirname(path) != self._root:
            raise SnapmPathError(
                f"Snapshot set name '{snapset.name}' does not name a mount "
                f"point beneath {self._root}"
            )
        return path

    def _check_mounts_dir(self) -> None:
        """
        Check the mounts directory before creating a mount point in it.

        Mount points created here are verified by name and then mounted by
        name, so the directory holding them has to be one that no other
        user can write to.

        :raises SnapmPathError: If the mounts directory is not a directory
                                owned by this process and writable by its
                                owner alone.
        """
        # stat(), not lstat(): the mounts directory was resolved with
        # realpath() when this object was built, so there is no final symbolic
        # link left here for lstat() to catch (#1029). A symbolic link planted
        # in place of the mounts directory itself is refused by
        # _check_snapm_dir(), before the Manager creates this object.
        try:
            st = os.stat(self._root)
        except OSError as err:
            raise SnapmPathError(
                f"Mounts directory is not accessible: {self._root}"
            ) from err
        if not S_ISDIR(st.st_mode):
            raise SnapmPathError(f"Mounts directory is not a directory: {self._root}")
        if st.st_uid != os.geteuid():
            raise SnapmPathError(
                f"Mounts directory is not owned by uid {os.geteuid()}: {self._root}"
            )
        if st.st_mode & (S_IWGRP | S_IWOTH):
            raise SnapmPathError(
                f"Mounts directory is writable by other users: {self._root}"
            )

    def _owns_mount_point(self, path: str) -> bool:
        """
        Test whether ``path`` is a mount point snapm created, and may
        therefore remove.

        The answer is the one recorded when the set was mounted there: a
        default mount point in the mounts directory is snapm's to remove,
        and a mount point nominated with ``--mount-root`` belongs to
        whoever made it. A path with no record is not snapm's at all.

        :param path: The mount point to test.
        :returns: ``True`` if snapm created ``path``, or ``False`` otherwise.
        """
        record = self._state.get(path)
        return record is not None and record.created_mount_point

    def _check_mount_point(self, path: str) -> str:
        """
        Validate a mount point nominated in place of the default and return
        the resolved path to mount the snapshot set at.

        A symbolic link in a leading component is resolved: mount(8) follows
        it, and the kernel then reports the resolved path, so a mount rooted
        at an unresolved one can never be found again (#1029). A link as the
        final component is refused rather than resolved, since that is the
        component nominating the mount point.

        :param path: The mount point to validate.
        :returns: The resolved mount point path.
        :raises SnapmPathError: If ``path`` is within the mounts directory,
                                is not an existing directory, or is a
                                symbolic link.
        """
        real_path = os.path.realpath(path)

        # Mount points in the mounts directory are snapm's own, created and
        # removed with the mount: a nominated one is neither, and one
        # planted there would collide with the default mount point of a set
        # named for it. The test is made against the resolved path so that a
        # link to a path in the mounts directory does not slip past it.
        if real_path == self._root or real_path.startswith(self._root + os.sep):
            raise SnapmPathError(
                f"Mount point is within the snapm mounts directory "
                f"{self._root}: omit --mount-root to mount there"
            )
        try:
            st = os.lstat(path)
        except OSError as err:
            raise SnapmPathError(f"Mount point does not exist: {path}") from err
        if S_ISLNK(st.st_mode):
            raise SnapmPathError(f"Mount point is a symbolic link: {path}")
        if not S_ISDIR(st.st_mode):
            raise SnapmPathError(f"Mount point is not a directory: {path}")
        return real_path

    @staticmethod
    def _reusable_mount_point(path: str) -> bool:
        """
        Test whether ``path`` is a leftover mount point that snapm may
        re-use: an empty directory, with nothing mounted on it, that is not
        a symbolic link.

        :param path: The path to test.
        :returns: ``True`` if ``path`` may be re-used as a mount point, or
                  ``False`` otherwise.
        """
        # One lstat() answers both questions: a symbolic link is not
        # S_ISDIR, so it is refused without following it.
        try:
            st = os.lstat(path)
        except OSError:  # pragma: no cover
            return False
        if not S_ISDIR(st.st_mode):
            return False
        # An empty file system mounted here reads as an empty directory.
        if os.path.ismount(path):
            return False
        return not os.listdir(path)

    def _update_mount_root(self, snapset: SnapshotSet) -> None:
        """
        Point the snapshot set's reported mount root at its canonical mount,
        or clear it if the set is no longer mounted anywhere.

        :param snapset: The snapshot set to update.
        """
        canonical = self._canonical_mount(snapset)
        snapset.mount_root = canonical.root if canonical is not None else ""

    def _forget_mounts(self, mounts: List[Mount]) -> None:
        """
        Drop ``mounts`` from the mount table in memory and recompute the
        mount root reported for each set that loses one.

        This is the whole of forgetting a mount: an entry removed without
        the second step leaves its set reported as mounted at a path the
        object no longer believes in. Both notions of a mount worth
        forgetting, one with nothing mounted at it and one the records no
        longer account for, come through here so that the two steps
        cannot come apart.

        Nothing here leaves this object. Removing what a dropped entry
        left on disk is ``_remove_stale_mounts()``'s to do, and needs the
        lock.

        :param mounts: The entries to drop. Each must be in the mount
                       table: a caller selects them from it.
        """
        for mount in mounts:
            _log_debug_mounts(
                "Discarding mount for %s at '%s'", mount.snapset.name, mount.root
            )
            self._mounts.remove(mount)
            # The discarded entry may have been the one reported for the set.
            self._update_mount_root(mount.snapset)

    def _forget_stale_mounts(
        self, snapset: Optional[SnapshotSet] = None
    ) -> List[Mount]:
        """
        Drop the mount table entries that no longer describe a mount, and
        return them.

        A snapshot set unmounted outside snapm, or one whose mount point
        could not be removed when it was unmounted, leaves an entry naming a
        path with nothing mounted on it. Until it is dropped the set looks
        mounted there: the path is reported as the set's mount root, it
        blocks mounting the set there again, and it counts towards the
        ambiguity check in ``umount()``.

        Nothing here leaves this object: the entries are forgotten in
        memory, which follows from the mount table as it is now. Removing
        what the dropped entries left on disk is
        ``_remove_stale_mounts()``'s to do, and needs the lock.

        :param snapset: Optional snapshot set to limit this to. All
                        snapshot sets are considered when it is ``None``.
        :returns: The entries that were dropped, in mount table order.
        """
        stale = [
            mount
            for mount in self._mounts
            if not mount.mounted
            and (snapset is None or mount.snapset.name == snapset.name)
        ]
        self._forget_mounts(stale)
        return stale

    def _remove_stale_mounts(self, stale: List[Mount]) -> None:
        """
        Remove what the mounts dropped by ``_forget_stale_mounts()`` left
        behind: the record of each, and the mount point when snapm made it.

        A nominated mount root is left alone: it belongs to whoever made
        it.

        This writes to the mount state, so the caller holds the mount
        state lock.

        :param stale: The dropped entries, as returned by
                      ``_forget_stale_mounts()``.
        """
        for mount in stale:
            if self._owns_mount_point(mount.root):
                try:
                    os.rmdir(mount.root)
                except OSError as err:
                    _log_warn(
                        "Could not remove stale mount point '%s': %s", mount.root, err
                    )
            self._state.discard(mount.root)

    @staticmethod
    def _device_matches(
        record: MountStateRecord,
        entry: MountInfoReader.MountInfoEntry,
        mountinfo: MountInfoReader,
    ) -> bool:
        """
        Test whether the mount ``entry`` is a mount of the device that
        ``record`` was written for.

        The device number recorded once the mount was made is the one the
        kernel reports for the mount, so it is compared with the mount
        table directly. A record with none was written by a command that
        never reached the end of its mount, and names only the device it
        set out to mount: ask the mount table whether that device is the
        one mounted there, which it answers through its index whether or
        not the file system has an anonymous superblock.

        :param record: The mount provenance record to verify.
        :param entry: The mount table entry for the recorded path.
        :param mountinfo: A ``MountInfoReader`` instance to use.
        :returns: ``True`` if the recorded device is the one mounted.
        """
        if record.mount_devno is not None:
            matched = entry.devno == record.mount_devno
        else:
            matched = mountinfo.devno_mounted_at(record.root_devno, record.mount_path)
        if not matched:
            _log_debug_mounts(
                "Mount at '%s' is not the recorded device %s (%d:%d)",
                record.mount_path,
                record.root_device,
                os.major(record.root_devno),
                os.minor(record.root_devno),
            )
            return False
        return True

    @staticmethod
    def _option_matches(record: MountStateRecord, utab: UtabReader) -> bool:
        """
        Test whether the mount at the path ``record`` names still carries
        the option marking it as the mount snapm made.

        A device number identifies a file system, not one mount of it. A
        record outlives a mount taken down outside snapm until the next
        command that writes reaps it, so an administrator who mounts the
        same snapshot device at the same path in the meantime makes a
        mount that answers to the recorded device. The option tells the
        two apart: mount(8) records it with the mount and umount(8) takes
        it away with it, where the kernel's mount ID is reused by the next
        mount at the same path.

        :param record: The mount provenance record to verify.
        :param utab: A ``UtabReader`` instance to use.
        :returns: ``True`` if the mount carries the recorded option.
        """
        option = managed_option(record.snapset_uuid)
        if utab.has_option(record.mount_path, option):
            return True
        _log_debug_mounts(
            "Mount at '%s' is not the recorded mount: it does not carry %s",
            record.mount_path,
            option,
        )
        return False

    @staticmethod
    def _record_is_live(
        record: MountStateRecord, mountinfo: MountInfoReader, utab: UtabReader
    ) -> bool:
        """
        Test whether the mount described by ``record`` is still mounted.

        The recorded mount path has to still be a mount point, the device
        mounted there has to still be the one recorded, and the mount has
        to still carry the option marking it as snapm's. Checking more
        than the path distinguishes a snapshot set that is still mounted
        from a mount point that snapm's mount was taken off and something
        else was then mounted on: unmounting the latter would take out a
        mount that is not snapm's (#1025).

        Each check demands what the record carries and no more. A record
        written by a command that did not reach the end of its mount has
        no mount device number, and one written on a system whose mount(8)
        keeps no userspace mount table has no option: requiring either of
        those unconditionally would make a mount that is really there
        unrecognisable to the next command, and orphan it.

        :param record: The mount provenance record to verify.
        :param mountinfo: A ``MountInfoReader`` instance to use.
        :param utab: A ``UtabReader`` instance to use.
        :returns: ``True`` if the recorded mount is still present.
        """
        entry = mountinfo.lookup_mount_point(record.mount_path)
        if entry is None:
            _log_debug_mounts(
                "Nothing is mounted at recorded mount path '%s'", record.mount_path
            )
            return False
        if not Mounts._device_matches(record, entry, mountinfo):
            return False
        if record.managed_option and not Mounts._option_matches(record, utab):
            return False
        return True

    @staticmethod
    def _mounted_devno(mount_path: str) -> Optional[int]:
        """
        Return the device number the kernel reports for the file system
        mounted at ``mount_path``.

        :param mount_path: The mount point to read the device number of.
        :returns: The device number of the mount at ``mount_path``, or
                  ``None`` if nothing is mounted there.
        """
        entry = MountInfoReader().lookup_mount_point(mount_path)
        if entry is None:  # pragma: no cover
            _log_warn("Nothing is mounted at '%s' after mounting it", mount_path)
            return None
        return entry.devno

    @staticmethod
    def _mount_is_marked(mount_path: str, snapset: SnapshotSet) -> bool:
        """
        Test whether the mount just made at ``mount_path`` carries the
        option marking it as a mount of ``snapset`` made by snapm.

        The option is passed to every mount in the tree, so a mount that
        does not have it is one whose userspace mount table entry was
        never written: mount(8) keeps no such table on this system, or
        could not write to it. Verification notes the difference rather
        than insisting, since requiring an option that is never recorded
        would make every mount here unrecognisable to the next command.

        A table that could not be read says nothing either way, and what
        it would have said cannot be recovered later: the answer is what
        the record carries for the rest of its life. Fail rather than
        write the weaker form into it.

        :param mount_path: The mount point to read the options of.
        :param snapset: The snapshot set mounted there.
        :returns: ``True`` if the mount is marked as snapm's.
        :raises SnapmSystemError: If the userspace mount table exists and
                                  cannot be read.
        """
        utab = UtabReader()
        if utab.has_option(mount_path, managed_option(str(snapset.uuid))):
            return True
        if not utab.readable:
            raise SnapmSystemError(
                f"Could not read the userspace mount table {utab.path}: "
                f"cannot tell whether the mount of snapshot set "
                f"{snapset.name} at '{mount_path}' is marked"
            )
        _log_warn(
            "Mount of snapshot set %s at '%s' is not marked with %s: it can "
            "only be told from another mount of the same device there by "
            "the device itself",
            snapset.name,
            mount_path,
            _SNAPM_MANAGED_OPTION,
        )
        return False

    def _discard_record(self, record: MountStateRecord) -> None:
        """
        Discard the record for a mount that is no longer present, removing
        the mount point with it if it was snapm's to remove.

        :param record: The mount provenance record to discard.
        """
        _log_debug_mounts(
            "Discarding stale mount state record for %s at '%s'",
            record.snapset_name,
            record.mount_path,
        )
        if record.created_mount_point:
            try:
                os.rmdir(record.mount_path)
            except OSError as err:
                _log_warn(
                    "Could not remove stale mount point '%s': %s",
                    record.mount_path,
                    err,
                )
        self._state.discard(record.mount_path)

    def _refresh_state(self) -> None:
        """
        Re-read the mount state records.

        The copy in memory was read when this object was built, which may
        be a long time ago for a caller that keeps a ``Manager`` around,
        and another command may have mounted or unmounted something
        since. What follows has to be decided from the records as they
        are now rather than as they were at discovery.

        A command that is about to change the mount state does this with
        the lock held, so that what it read stays true for as long as it
        acts on it. A command that only reports does it without, and
        answers with what was true when it looked.

        :raises SnapmPathError: If the record directory cannot be read.
        """
        self._state.load()

    def _recorded_mounts(self, mounts: List[Mount]) -> List[Mount]:
        """
        Return those of ``mounts`` the records still account for.

        An entry says what was mounted at a path when it was discovered,
        and nothing but the record says what is mounted there now: the
        path being a mount point only says that something is. By the time
        the entry is used another command may have unmounted it, and an
        administrator or another command may have mounted something else
        there, including a different snapshot set.

        An entry is kept only when a record for its path exists, names
        the same snapshot set, and still describes what is mounted there.
        Anything else is a mount this object no longer knows the truth
        about: acting on one would unmount a file system that is not the
        one asked for, and reporting one would name a mount as a set's
        that it is not (#1025).

        An entry that is not kept is forgotten, as one with nothing
        mounted at it is. Filtering only the result would leave the set
        reported as mounted at a path that ``umount()`` then declines to
        act on, which is the same mount state described two ways. Nothing
        here leaves this object or touches the records, so this is as
        true of a command that only reports as of one holding the lock.

        :param mounts: The candidate mounts to filter.
        :returns: Those of ``mounts`` the records account for, in order.
        """
        mountinfo = MountInfoReader()
        utab = UtabReader()
        recorded = []
        unrecorded = []
        for mount in mounts:
            if self._mount_is_recorded(mount, mountinfo, utab):
                recorded.append(mount)
            else:
                unrecorded.append(mount)

        # The partition is made before anything is dropped: ``mounts`` is
        # the mount table itself when ``find_mounts()`` is the caller, and
        # forgetting an entry as it is iterated would skip the next one.
        self._forget_mounts(unrecorded)
        return recorded

    def _mount_is_recorded(
        self, mount: Mount, mountinfo: MountInfoReader, utab: UtabReader
    ) -> bool:
        """
        Test whether the records still account for ``mount``, logging the
        reason when they do not.

        :param mount: The candidate mount to test.
        :param mountinfo: A ``MountInfoReader`` instance to use.
        :param utab: A ``UtabReader`` instance to use.
        :returns: ``True`` if the records account for ``mount``.
        """
        record = self._state.get(mount.root)
        if record is None:
            _log_warn(
                "Ignoring mount at '%s': it is no longer recorded as a "
                "mount of snapshot set %s",
                mount.root,
                mount.snapset.name,
            )
            return False
        if record.snapset_uuid != str(mount.snapset.uuid):
            _log_warn(
                "Ignoring mount at '%s': it is now recorded as a mount "
                "of snapshot set %s, not %s",
                mount.root,
                record.snapset_name,
                mount.snapset.name,
            )
            return False
        if not self._record_is_live(record, mountinfo, utab):
            _log_warn(
                "Ignoring mount at '%s': its record no longer describes "
                "what is mounted there",
                mount.root,
            )
            return False
        return True

    def _reap_stale_records(self) -> None:
        """
        Remove the mount state records that no longer describe a mount,
        along with the mount points snapm created for them.

        Discovery leaves them alone, so this is where they go. A record is
        written before the mount it describes is made, which means a
        record for a path with nothing mounted on it is as likely to
        belong to a mount another process is making right now as to one
        that is over. Reaping from the commands that mount and unmount,
        rather than from discovery, keeps every read-only command out of
        the way of a mount in progress: a 'snapset list' or a scheduled
        garbage collection can no longer unlink the record of a mount
        that is halfway made, nor remove the directory it is about to be
        mounted on.

        The caller holds the mount state lock, so no other command is
        mounting or unmounting while this runs.

        :raises SnapmSystemError: If a record is verified by its mount
                                  mark and the userspace mount table
                                  exists and cannot be read.
        """
        self._state.reap_partial_records()
        mountinfo = MountInfoReader()
        utab = UtabReader()

        # A record verified by its mark cannot be judged against a table
        # that could not be read: every such record would look like a
        # mount that had lost its mark, and reaping would unlink the
        # record of a mount that is still up. Stop instead, and leave the
        # records as they are.
        if not utab.readable and any(
            record.managed_option for record in self._state.records
        ):
            raise SnapmSystemError(
                f"Could not read the userspace mount table {utab.path}: "
                "refusing to discard mount state records"
            )

        for record in self._state.records:
            if not self._record_is_live(record, mountinfo, utab):
                self._discard_record(record)

    def discover_mounts(self):
        """
        Discover and validate existing snapshot set mounts.

        Mounts are found from the provenance records snapm writes as it
        mounts a snapshot set, so a set mounted at a custom mount root is
        found again without the path having to be derived from the mount
        table, and a snapshot that an administrator mounted by hand is not
        mistaken for a mount of snapm's (#1025).

        Nothing here writes. A record describing a mount that is no longer
        present is passed over rather than discarded: discovery runs for
        every command, including those that only report, and removing a
        record is ``_reap_stale_records()``'s to do.
        """
        _log_info("Discovering snapshot set mounts")
        self._mounts.clear()
        self._state.load()
        mountinfo = MountInfoReader()
        utab = UtabReader()

        by_uuid = {str(s.uuid): s for s in self._manager.snapshot_sets}

        for record in self._state.records:
            if not self._record_is_live(record, mountinfo, utab):
                _log_debug_mounts(
                    "Ignoring mount state record for '%s': not a managed"
                    " mount point",
                    record.mount_path,
                )
                continue

            # A set is identified by the UUID the record was written with,
            # and by nothing else. The name is recorded to make the record
            # readable: matching on it would attach the mount to whichever
            # set holds the name now, which need not be the set that was
            # mounted.
            snapset = by_uuid.get(record.snapset_uuid)
            if snapset is None:
                # The mount is still up but the set it belongs to is gone,
                # so there is nothing to attach the mount to. The record is
                # kept: it is the only description of a mount that still
                # needs tearing down.
                _log_warn(
                    "Snapshot set %s (%s) is mounted at '%s' but is no longer "
                    "known: unmount it by hand",
                    record.snapset_name,
                    record.snapset_uuid,
                    record.mount_path,
                )
                continue

            try:
                mount = Mount(snapset, record.mount_path, discover=True)
            except SnapmPathError as err:  # pragma: no cover
                # The recorded path was a mount point a moment ago, so this
                # is only reached if it is unmounted while discovery runs.
                _log_info(
                    "Ignoring invalid mount path: '%s' (%s)", record.mount_path, err
                )
                continue
            self._mounts.append(mount)
            _log_info(
                "Found snapshot set mount at '%s' (mounted=%s)",
                mount.root,
                mount.mounted,
            )

        for snapset in self._manager.snapshot_sets:
            roots = [mount.root for mount in self._snapset_mounts(snapset)]
            if len(roots) > 1:
                _log_warn(
                    "Snapshot set %s is mounted at multiple paths: %s",
                    snapset.name,
                    ", ".join(roots),
                )
            self._update_mount_root(snapset)

        _log_info("Found %d snapshot set mounts", len(self._mounts))

    def mount(
        self,
        snapset: SnapshotSet,
        mount_root: Optional[str] = None,
    ) -> Mount:
        """
        Mount the snapshot set `snapset`.

        The mount state lock is held for the whole operation, so that the
        record written before the mount and the update written after it
        are one change as far as any other command is concerned.

        :param snapset: The snapshot set to operate on.
        :param mount_root: Optional path to mount the snapshot set at, in
                           place of the default mount point beneath the
                           mounts directory. The directory must already
                           exist: snapm neither creates it nor removes it
                           when the set is unmounted.
        """
        with mount_state_lock(self._lock_dir, timeout=self._lock_timeout):
            return self._locked_mount(snapset, mount_root=mount_root)

    # pylint: disable=too-many-statements
    def _locked_mount(
        self,
        snapset: SnapshotSet,
        mount_root: Optional[str] = None,
    ) -> Mount:
        """
        Mount the snapshot set ``snapset`` with the mount state lock held.

        :param snapset: The snapshot set to operate on.
        :param mount_root: Optional path to mount the snapshot set at.
        """
        self._refresh_state()

        if mount_root is None:
            self._check_mounts_dir()
            mount_path = self._default_mount_path(snapset)
        else:
            mount_path = self._check_mount_point(os.path.abspath(mount_root))

        # Discard any entry for a path that is no longer mounted, along with
        # the mount point it names, so that the set can be mounted there
        # again. This command writes to the record directory, so it is also
        # the point at which the records discovery passed over are tidied
        # up.
        self._remove_stale_mounts(self._forget_stale_mounts(snapset))
        self._reap_stale_records()

        # A snapshot set may be mounted at more than one path at a time. An
        # explicit mount root asks for a mount at a specific path, so only a
        # mount already rooted there will do: with no mount root any mount of
        # the set is acceptable. Only a path that still has a record is
        # one of snapm's mounts.
        candidates = self._recorded_mounts(self._snapset_mounts(snapset))
        if mount_root is not None:
            candidates = [mount for mount in candidates if mount.root == mount_path]
        if candidates:
            existing = candidates[0]
            _log_info(
                "Snapshot set %s already mounted at %s", snapset.name, existing.root
            )
            return existing

        if mount_root is not None and os.path.ismount(mount_path):
            raise SnapmPathError(f"Mount point is already mounted: {mount_path}")

        # Ensure the snapshot set's volumes are active
        snapset.activate()

        # Create the default mount point. An unmount performed outside snapm
        # leaves it behind with nothing mounted on it and no entry in the
        # mount table to prune, so re-use an empty directory found here
        # rather than refusing to mount the set ever again. A symbolic link
        # is refused, which stops one planted here in advance from
        # redirecting the mount; a link swapped in after this check still
        # wins, since mount(8) resolves the path again.
        #
        # A mount point in the mounts directory is snapm's to remove when
        # the set is unmounted whether it was made here or left behind by an
        # earlier mount; a nominated one never is.
        created = mount_root is None
        if mount_root is None:
            try:
                os.mkdir(mount_path)
            except FileExistsError as err:
                if not self._reusable_mount_point(mount_path):
                    raise SnapmPathError(
                        f"Mount point {mount_path} is not an empty directory"
                    ) from err
                _log_info("Re-using leftover mount point '%s'", mount_path)
            except OSError as err:
                raise SnapmPathError(
                    f"Could not create mount point {mount_path}: {err}"
                ) from err

        try:
            # Settle the root device here and hand it to both the mount and
            # the record, so that discovery verifies the device that was
            # actually mounted rather than deriving a second answer that can
            # differ from it (#1031).
            root_device = find_snapset_root(snapset, FsTabReader())
            root_devno = device_number(root_device)
            if root_devno is None:
                raise SnapmPathError(
                    f"Root device for snapshot set {snapset.name} is not a "
                    f"block device: {root_device}"
                )

            # The mark is read back once the mount is up, and a record
            # written without it is verified by its device alone for the
            # rest of its life. A table that cannot be read now will not
            # answer then either, so fail here, with nothing mounted and
            # no record written, rather than later with both.
            utab = UtabReader()
            if not utab.readable:
                raise SnapmSystemError(
                    f"Could not read the userspace mount table {utab.path}: "
                    f"refusing to mount snapshot set {snapset.name} with no "
                    f"way to mark the mount"
                )

            # Record the mount before making it. A record left behind by a
            # mount that never happened is discarded by the next discovery
            # pass, which verifies every record against the mount table; a
            # mount made with no record is one snapm can never claim again.
            record = MountStateRecord(
                mount_path=mount_path,
                snapset_name=snapset.name,
                snapset_uuid=str(snapset.uuid),
                root_device=root_device,
                root_devno=root_devno,
                created_mount_point=created,
            )
            self._state.add(record)

            mount = Mount(snapset, mount_path, root_device=root_device)
            mount.mount()

            # The mount is up: note the device number the kernel gave it,
            # which is the one the mount table carries and is the only
            # value that can be compared with it for a file system whose
            # superblock is anonymous. Until this is written the record
            # describes an intention; afterwards it describes a mount.
            # A failure here would leave the tree up behind a record that
            # is verified by its device alone: take the tree down first.
            try:
                record.mount_devno = self._mounted_devno(mount_path)
                record.managed_option = self._mount_is_marked(mount_path, snapset)
                self._state.add(record)
            except (SnapmError, ValueError) as err:
                mount._rollback_mount(err)  # pylint: disable=protected-access
                raise
        except (SnapmError, ValueError):
            # A rollback that cannot unmount what it mounted logs and
            # carries on, so the tree may still be up at this point. The
            # record is its only description: discard it only once nothing
            # is mounted at the path, or the mount is left with nothing to
            # find it by and has to be taken down by hand.
            if os.path.ismount(mount_path):
                _log_warn(
                    "Snapshot set %s is still mounted at '%s' after a failed "
                    "mount: keeping its mount state record",
                    snapset.name,
                    mount_path,
                )
            else:
                self._state.discard(mount_path)
                if created:
                    try:
                        os.rmdir(mount_path)
                    except OSError:
                        pass  # pragma: no cover
            raise

        self._mounts.append(mount)

        # Report the canonical mount for the set: this is the new mount
        # unless the set was already mounted at another path.
        self._update_mount_root(snapset)

        return mount

    def umount(self, snapset: SnapshotSet, mount_root: Optional[str] = None):
        """
        Unmount the snapshot set `snapset`.

        The mount state lock is held for the whole operation, so that the
        unmount and the discarding of the record that describes it are one
        change as far as any other command is concerned.

        :param snapset: The snapshot set to operate on.
        :param mount_root: Optional mount point selecting the mount to
                           unmount. Only required when ``snapset`` is mounted
                           at more than one path.
        :raises SnapmNotFoundError: If no matching mount is found.
        :raises SnapmArgumentError: If ``snapset`` is mounted at more than one
                                    path and ``mount_root`` does not select
                                    exactly one of them.
        """
        with mount_state_lock(self._lock_dir, timeout=self._lock_timeout):
            self._locked_umount(snapset, mount_root=mount_root)

    def _locked_umount(self, snapset: SnapshotSet, mount_root: Optional[str] = None):
        """
        Unmount the snapshot set ``snapset`` with the mount state lock held.

        :param snapset: The snapshot set to operate on.
        :param mount_root: Optional mount point selecting the mount to
                           unmount.
        """
        self._refresh_state()

        # Only the paths the set is still mounted at are candidates, and only
        # they make the request ambiguous. This command writes to the record
        # directory, so it is also the point at which the records discovery
        # passed over are tidied up.
        self._remove_stale_mounts(self._forget_stale_mounts(snapset))
        self._reap_stale_records()

        candidates = self._recorded_mounts(self._snapset_mounts(snapset))
        if mount_root is not None:
            # Mounts are recorded at the path mount(8) resolved them to, so
            # match the resolved path here too (#1029).
            mount_path = os.path.realpath(mount_root)
            candidates = [mount for mount in candidates if mount.root == mount_path]

        if not candidates:
            raise SnapmNotFoundError(f"Mount for snapshot set {snapset.name} not found")
        if len(candidates) > 1:
            roots = ", ".join(mount.root for mount in candidates)
            raise SnapmArgumentError(
                f"Snapshot set {snapset.name} is mounted at multiple paths: "
                f"use --mount-root to select one of ({roots})."
            )

        # Unmount and clean up root first
        mount = candidates[0]
        mount.umount()
        if self._owns_mount_point(mount.root):
            try:
                os.rmdir(mount.root)
            except OSError as err:
                # The unmount succeeded: the directory left behind is
                # untidy, not a failure, and the cleanup below has to run
                # either way. Reporting this as an error would report a
                # successful unmount as a failed one, and leaving the
                # record and the entry in place would leave both
                # describing a mount that is gone.
                _log_warn("Could not remove mount point '%s': %s", mount.root, err)

        # The mount is gone: so is snapm's claim on the path.
        self._state.discard(mount.root)

        # Update the mount table on success
        self._mounts.remove(mount)

        # Update snapset mount_root to any remaining mount for the set
        self._update_mount_root(snapset)

    def find_mounts(self, selection: Optional[Selection] = None) -> List[Mount]:
        """
        Return a list of ``Mount`` objects describing the currently mounted
        snapshot sets managed by this ``Mounts`` instance.

        Snapshot sets unmounted outside snapm are dropped before matching,
        and the records are read again and consulted, so that every mount
        returned is one that is still mounted and still the mount the
        entry says it is. Without that a report can name a path that
        another command has since unmounted and mounted a different
        snapshot set on.

        None of this writes, so reporting on mounts neither takes the
        mount state lock nor waits on one. The answer is what was true
        when it was read: a report cannot be made to stay true, only to
        have been true, and holding the lock would not change that.
        """
        self._refresh_state()
        self._forget_stale_mounts()
        selection = selection or Selection()
        selection.check_valid_selection(snapshot_set=True)
        return [
            mount
            for mount in self._recorded_mounts(self._mounts)
            if select_snapshot_set(selection, mount.snapset)
        ]

    def get_sys_mount(self) -> SysMount:
        """
        Return an object representing the system root file system mounts.

        :returns: A ``SysMount`` instance representing '/'.
        :rtype: ``SysMount``
        """
        return self._sys_mount


__all__ = [
    "Mount",
    "Mounts",
    "SysMount",
]
