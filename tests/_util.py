import hashlib
import tempfile
import subprocess
import logging
import shutil
from pathlib import Path
import os

log = logging.getLogger()


def rmtree_one_file_system(path):
    """
    Remove ``path`` and its contents without crossing a mount point.

    ``shutil.rmtree()`` descends into anything mounted beneath the tree it
    is removing. A mount test that fails while a snapshot set is still
    mounted would otherwise delete parts of the host file system through
    the API bind mounts below the mount root, so refuse to remove a tree
    that still has something mounted in it and leave it in place to be
    cleaned up and examined by hand.

    :param path: The directory to remove. Nothing is done if it does not
                 exist.
    :raises AssertionError: If anything is mounted beneath ``path``.
    """
    if not os.path.exists(path):
        return

    top_dev = os.lstat(path).st_dev
    found = []
    for dirpath, dirnames, _ in os.walk(path):
        for name in list(dirnames):
            child = os.path.join(dirpath, name)
            if os.lstat(child).st_dev != top_dev or os.path.ismount(child):
                # Do not descend into it, and do not remove anything.
                dirnames.remove(name)
                found.append(child)

    if os.path.ismount(path):
        raise AssertionError(f"Refusing to remove {path}: still mounted")

    if found:
        raise AssertionError(
            f"Refusing to remove {path}: still mounted: {', '.join(found)}"
        )

    shutil.rmtree(path)


def generate_test_name(subsystem, context):
    random_hex = os.urandom(4).hex()
    prefix = f"snapm_{subsystem}_{context}_{random_hex}"
    checksum = hashlib.sha256(prefix.encode("ascii")).hexdigest()[:4]
    return f"{prefix}_{checksum}"


def validate_test_name(name):
    if len(name) < 6 or name[-5] != "_":
        return False
    prefix = name[:-5]
    checksum = name[-4:]
    return hashlib.sha256(prefix.encode("ascii")).hexdigest()[:4] == checksum


_LOSETUP_CMD = "losetup"

_UDEVADM = "udevadm"
_SETTLE = "settle"

_VGCREATE_CMD = "vgcreate"
_LVCREATE_CMD = "lvcreate"
_VGREMOVE_CMD = "vgremove"
_VGCHANGE_CMD = "vgchange"
_LVS_CMD = "lvs"
_VGS_CMD = "vgs"
_LVM_CMD = "lvm"
_LVM_VERSION = "version"
_LVM_VERSION_STR = "LVM version"

_MOUNT_CMD = "mount"
_UMOUNT_CMD = "umount"

_MKFS_EXT4_CMD = "mkfs.ext4"

# LVM2
_VG_NAME = generate_test_name("lm", "vg")

_THIN_POOL_NAME = generate_test_name("lm", "pool")

# 1GiB
_LV_SIZE = 1024**3

# 512MiB
_SNAPSHOT_SIZE = 512 * 2**20

# GiB
_THIN_POOL_SIZE = 6

# Stratis
_STRATIS_CMD = "stratis"
_POOL_CMD = "pool"
_FILESYSTEM_CMD = "filesystem"
_CREATE_CMD = "create"
_DESTROY_CMD = "destroy"
_LIST_CMD = "list"
_START_CMD = "start"
_STOP_CMD = "stop"
_NAME_ARG = "--name"
_SIZE_ARG = "--size"

_POOL_NAME = generate_test_name("st", "pool")

_FS_SIZE = "1GiB"

# Btrfs
_MKFS_BTRFS_CMD = "mkfs.btrfs"
_BTRFS_CMD = "btrfs"
_SUBVOLUME_CMD = "subvolume"
_SNAPSHOT_CMD = "snapshot"
_DELETE_CMD = "delete"

_BTRFS_LABEL = "snapm_test"

_BTRFS_TOPLEVEL_SUBVOLID = 5

# Path in which to create temporary files
_VAR_TMP = "/var/tmp"

# 20GiB
_LOOP_DEVICE_SIZE = 20 * 2**30


def _run(cmd):
    """
    Run command ``cmd`` using ``subprocess.run`` and return the output (if
    any) as a string. A CalledProcessError is raised if the command exits
    with failure.
    """
    log.debug("Calling: '%s'", " ".join(cmd))
    try:
        res = subprocess.run(
            cmd, check=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT
        )
    except subprocess.CalledProcessError as err:
        log.error("Command failed: %s", " ".join(cmd))
        log.error("Output: %s", err.output.decode("utf8"))
        raise err
    return res.stdout.decode("utf8").strip()


def _version_string_to_tuple(version):
    return tuple(map(int, version.split(".")))


def _get_lvm_version():
    lvm_version_info = _run([_LVM_CMD, _LVM_VERSION])
    for line in lvm_version_info.splitlines():
        if _LVM_VERSION_STR in line:
            log.debug("Found %s", line)
            (_, _, version, _) = line.split()
            if "(" in version:
                version, _ = version.split("(", maxsplit=1)
            return _version_string_to_tuple(version)
    return _version_string_to_tuple("0.0.0")


def _lvm_supports_devices_file():
    version = _get_lvm_version()
    return version >= (2, 3, 12)


if _lvm_supports_devices_file():
    os.environ["LVM_SYSTEM_DIR"] = os.path.join(os.getcwd(), "tests/lvm")
else:
    os.environ["LVM_SYSTEM_DIR"] = os.path.join(os.getcwd(), "tests/lvm-nodevicesfile")


class LoopBackDevices(object):
    """
    Class for creating and managing Linux loop back devices for testing.
    """

    def __init__(self):
        self.dir = tempfile.mkdtemp("_snapm_loop_back", dir=_VAR_TMP)
        self.count = 0
        self.devices = []

    def create_devices(self, count):
        for index in range(count):
            backing_file = os.path.join(self.dir, f"image{index}")

            with open(backing_file, "ab") as file:
                file.truncate(_LOOP_DEVICE_SIZE)

            device = _run([_LOSETUP_CMD, "--find", "--show", backing_file])
            self.devices.append((device, backing_file))
        self.count = count

    def destroy_devices(self):
        for device, backing_file in self.devices:
            _run([_LOSETUP_CMD, "--detach", device])
            os.remove(backing_file)
        self.devices = []
        self.count = 0

    def destroy_all(self):
        self.destroy_devices()
        os.rmdir(self.dir)

    def device_nodes(self):
        return [dev[0] for dev in self.devices]


class LvmLoopBacked(object):
    """
    Class to create LVM2 volume groups using loop devices.
    """

    def __init__(self, volumes, thin_volumes=None):
        """
        Initialize a new test volume group named ``_VG_NAME``

        :param volumes: A list of linear volumes to create. Each volume
        will be of ``_LV_SIZE``.
        :param thin_volumes: A list of thin volumes to create in the
                             volume group. Each volume will have a
                             virtual size of ``_LV_SIZE``.
        """
        self.mount_root = tempfile.mkdtemp("_snapm_mounts", dir=_VAR_TMP)
        log.debug("Created LVM2 mount_root at %s", self.mount_root)

        # Create loopback device to back VG
        self._lb = LoopBackDevices()
        self._lb.create_devices(1)

        self._create_volume_group()

        if thin_volumes:
            self._create_thin_pool()

        self._create_and_mount_volumes(volumes, thin=False)
        self.volumes = volumes

        self._create_and_mount_volumes(thin_volumes, thin=True)
        self.thin_volumes = thin_volumes

    def _create_volume_group(self):
        _vgcreate_cmd = [_VGCREATE_CMD, _VG_NAME]
        _vgcreate_cmd.extend(self._lb.device_nodes())
        _run(_vgcreate_cmd)

    def _create_and_mount_volumes(self, volumes, thin=False):
        for lv in volumes:
            os.makedirs(os.path.join(self.mount_root, lv))
            self._lvcreate(lv, thin=thin)
            self.format(lv)
            self.mount(lv)

    def _lvcreate(self, name, thin=False):
        if not thin:
            _run(
                [_LVCREATE_CMD, _SIZE_ARG, f"{_LV_SIZE}b", "--name", name, _VG_NAME]
            )
        else:
            _run(
                [
                    _LVCREATE_CMD,
                    "--virtualsize",
                    f"{_LV_SIZE}b",
                    "--thin",
                    "--name",
                    name,
                    f"{_VG_NAME}/{_THIN_POOL_NAME}",
                ]
            )

    def _create_thin_pool(self):
        """
        Create a thin pool of ``_THIN_POOL_SIZE``. The pool will be
        named ``_THIN_POOL_NAME``.
        """
        _run(
            [
                _LVCREATE_CMD,
                _SIZE_ARG,
                f"{_THIN_POOL_SIZE}g",
                "--thin",
                "--name",
                _THIN_POOL_NAME,
                _VG_NAME,
            ]
        )

    def _create_cow_snapshot(self, origin, name):
        """
        Create an LVM2 CoW snapshot in the test VG.
        """
        _run(
            [
                _LVCREATE_CMD,
                "--snapshot",
                _SIZE_ARG,
                f"{_SNAPSHOT_SIZE}b",
                "--name",
                f"{name}",
                f"{_VG_NAME}/{origin}",
            ]
        )

    def _create_thin_snapshot(self, origin, name):
        """
        Create an LVM2 thin snapshot in the test VG.
        """
        _run(
            [
                _LVCREATE_CMD,
                "--snapshot",
                "--name",
                f"{name}",
                f"{_VG_NAME}/{origin}",
            ]
        )

    def create_snapshot(self, origin, name):
        """
        Create a snapshot of volume ``origin`` in the test VG.
        """
        if origin in self.volumes:
            return self._create_cow_snapshot(origin, name)
        elif origin in self.thin_volumes:
            return self._create_thin_snapshot(origin, name)
        raise ValueError(f"Unknown origin: {origin}")

    def all_volumes(self):
        return self.volumes + self.thin_volumes

    def format(self, name):
        _run([_MKFS_EXT4_CMD, "-L", name, f"/dev/{_VG_NAME}/{name}"])

    def make_mount_point(self, name):
        os.makedirs(os.path.join(self.mount_root, name))

    def mount(self, name):
        _run(
            [_MOUNT_CMD, f"/dev/{_VG_NAME}/{name}", f"{self.mount_root}/{name}"]
        )

    def mount_all(self):
        for lv in self.all_volumes():
            self.mount(lv)

    def umount(self, name):
        _run([_UMOUNT_CMD, f"{self.mount_root}/{name}"])

    def umount_all(self):
        for lv in self.all_volumes():
            self.umount(lv)

    def activate(self):
        _run([_VGCHANGE_CMD, "-ay", _VG_NAME])

    def deactivate(self):
        _run([_VGCHANGE_CMD, "-an", _VG_NAME])

    def mount_points(self):
        return [f"{self.mount_root}/{name}" for name in self.all_volumes()]

    def block_devs(self):
        return [f"/dev/{_VG_NAME}/{name}" for name in self.all_volumes()]

    def touch_path(self, relpath):
        path = Path(f"{self.mount_root}/{relpath}")
        path.touch()

    def test_path(self, relpath):
        path = Path(f"{self.mount_root}/{relpath}")
        return path.exists()

    def dump_lvs(self):
        subprocess.check_call([_LVS_CMD, "-a"])

    def dump_vgs(self):
        subprocess.check_call([_VGS_CMD])

    def destroy(self):
        self.umount_all()
        for lv in self.all_volumes():
            os.rmdir(f"{self.mount_root}/{lv}")
        for subdir in os.listdir(self.mount_root):
            os.rmdir(os.path.join(self.mount_root, subdir))
        os.rmdir(self.mount_root)

        _run([_VGREMOVE_CMD, "--force", "--yes", _VG_NAME])

        self._lb.destroy_all()


class StratisLoopBacked(object):
    """
    Class to create Stratis pools using loop devices.
    """

    def __init__(self, volumes):
        """
        Initialize a new test pool named ``_POOL_NAME``

        :param volumes: A list of linear volumes to create. Each volume
        will be of ``_FS_SIZE``.
        :param thin_volumes: A list of thin volumes to create in the
                             volume group. Each volume will have a
                             virtual size of ``_FS_SIZE``.
        """
        self.mount_root = tempfile.mkdtemp("_snapm_mounts", dir=_VAR_TMP)
        log.debug("Created Stratis mount_root at %s", self.mount_root)

        # Create loopback device to back pool
        self._lb = LoopBackDevices()
        self._lb.create_devices(1)

        self._create_pool()

        self._create_and_mount_volumes(volumes)
        self.volumes = volumes

    def _create_pool(self):
        _stratis_pool_create_cmd = [_STRATIS_CMD, _POOL_CMD, _CREATE_CMD, _POOL_NAME]
        _stratis_pool_create_cmd.extend(self._lb.device_nodes())
        _run(_stratis_pool_create_cmd)

    def _create_and_mount_volumes(self, volumes):
        for fs in volumes:
            os.makedirs(os.path.join(self.mount_root, fs))
            self._fs_create(fs)
            _run(
                [
                    _UDEVADM,
                    _SETTLE,
                ]
            )
            self.mount(fs)

    def _fs_create(self, name, thin=False):
        _run(
            [
                _STRATIS_CMD,
                _FILESYSTEM_CMD,
                _CREATE_CMD,
                _SIZE_ARG,
                _FS_SIZE,
                _POOL_NAME,
                name,
            ]
        )

    def create_snapshot(self, origin, name):
        """
        Create a snapshot of volume ``origin`` in the test pool.
        """
        if origin in self.volumes:
            return _run(
                [
                    _STRATIS_CMD,
                    _FILESYSTEM_CMD,
                    "snapshot",
                    _POOL_NAME,
                    origin,
                    name,
                ]
            )
        raise ValueError(f"Unknown origin: {origin}")

    def all_volumes(self):
        return self.volumes

    def mount(self, name):
        _run(
            [_MOUNT_CMD, f"/dev/stratis/{_POOL_NAME}/{name}", f"{self.mount_root}/{name}"]
        )

    def mount_all(self):
        for fs in self.all_volumes():
            self.mount(fs)

    def umount(self, name):
        _run([_UMOUNT_CMD, f"{self.mount_root}/{name}"])

    def umount_all(self):
        for fs in self.all_volumes():
            self.umount(fs)

    def mount_points(self):
        return [f"{self.mount_root}/{name}" for name in self.all_volumes()]

    def block_devs(self):
        return [f"/dev/stratis/{_POOL_NAME}/{name}" for name in self.all_volumes()]

    def touch_path(self, relpath):
        path = Path(f"{self.mount_root}/{relpath}")
        path.touch()

    def test_path(self, relpath):
        path = Path(f"{self.mount_root}/{relpath}")
        return path.exists()

    def dump_fs(self):
        subprocess.check_call([_STRATIS_CMD, _FILESYSTEM_CMD])

    def dump_pools(self):
        subprocess.check_call([_STRATIS_CMD, _POOL_CMD])

    def start_pool(self):
        _run([_STRATIS_CMD, _POOL_CMD, _START_CMD, _NAME_ARG, _POOL_NAME])
        _run(["udevadm", "settle"])

    def stop_pool(self):
        _run([_STRATIS_CMD, _POOL_CMD, _STOP_CMD, _NAME_ARG, _POOL_NAME])

    def _destroy_one_filesystem(self, pool, filesystem):
        _run(
            [
                _STRATIS_CMD,
                _FILESYSTEM_CMD,
                _DESTROY_CMD,
                pool,
                filesystem,
            ]
        )

    def _destroy_all_filesystems(self):
        stratis_filesystem_cmd_args = [
            _STRATIS_CMD,
            _FILESYSTEM_CMD,
            _LIST_CMD,
            _POOL_NAME,
        ]

        stratis_filesystem_out = _run(
            stratis_filesystem_cmd_args,
        )

        for line in stratis_filesystem_out.splitlines():
            if "Pool" in line and "Filesystem" in line:
                continue
            fields = line.split()
            self._destroy_one_filesystem(_POOL_NAME, fields[1])

    def destroy(self):
        self.umount_all()
        for fs in self.all_volumes():
            os.rmdir(f"{self.mount_root}/{fs}")
        os.rmdir(self.mount_root)

        for fs in self.all_volumes():
            self._destroy_one_filesystem(_POOL_NAME, fs)

        # Cleanup left-over file systems
        self._destroy_all_filesystems()

        _run([_STRATIS_CMD, _POOL_CMD, _DESTROY_CMD, _POOL_NAME])

        self._lb.destroy_all()


class BtrfsLoopBacked(object):
    """
    Class to create Btrfs file systems using loop devices.

    The file system is laid out following Fedora conventions: a single
    file system containing flat, top level subvolumes that are mounted
    using ``subvol=`` mount options. The top level of the file system is
    not mounted unless a test explicitly calls ``mount_top()``.
    """

    def __init__(self, volumes):
        """
        Initialize a new test Btrfs file system labeled ``_BTRFS_LABEL``.

        :param volumes: A list of top level subvolumes to create and mount.
        """
        self.mount_root = tempfile.mkdtemp("_snapm_mounts", dir=_VAR_TMP)
        log.debug("Created Btrfs mount_root at %s", self.mount_root)

        self.top_root = tempfile.mkdtemp("_snapm_top", dir=_VAR_TMP)
        log.debug("Created Btrfs top_root at %s", self.top_root)

        # Create loopback device to back the file system
        self._lb = LoopBackDevices()
        self._lb.create_devices(1)
        self.device = self._lb.device_nodes()[0]

        self._mkfs()

        self._create_and_mount_volumes(volumes)
        self.volumes = volumes

    def _mkfs(self):
        _run([_MKFS_BTRFS_CMD, "--quiet", "--label", _BTRFS_LABEL, self.device])

    def _create_and_mount_volumes(self, volumes):
        self.mount_top()
        for subvol in volumes:
            self._subvolume_create(subvol)
        self.umount_top()
        for subvol in volumes:
            os.makedirs(os.path.join(self.mount_root, subvol))
            self.mount(subvol)

    def _subvolume_create(self, name):
        _run([_BTRFS_CMD, _SUBVOLUME_CMD, _CREATE_CMD, self.top_path(name)])

    def mount_top(self):
        """
        Mount the top level of the test file system at ``self.top_root``.
        """
        _run(
            [
                _MOUNT_CMD,
                "-o",
                f"subvolid={_BTRFS_TOPLEVEL_SUBVOLID}",
                self.device,
                self.top_root,
            ]
        )

    def umount_top(self):
        """
        Unmount the top level of the test file system.
        """
        _run([_UMOUNT_CMD, self.top_root])

    def top_path(self, name):
        """
        Return the path to the subvolume ``name`` relative to the top level
        mount point of the test file system.
        """
        return os.path.join(self.top_root, name)

    def create_subvolume(self, name):
        """
        Create a new top level subvolume named ``name``.
        """
        self.mount_top()
        try:
            self._subvolume_create(name)
        finally:
            self.umount_top()

    def create_snapshot(self, origin, name):
        """
        Create a snapshot of subvolume ``origin`` named ``name`` in the test
        file system.
        """
        if origin not in self.list_subvolumes():
            raise ValueError(f"Unknown origin: {origin}")
        self.mount_top()
        try:
            _run(
                [
                    _BTRFS_CMD,
                    _SUBVOLUME_CMD,
                    _SNAPSHOT_CMD,
                    self.top_path(origin),
                    self.top_path(name),
                ]
            )
        finally:
            self.umount_top()

    def delete_subvolume(self, name):
        """
        Delete the top level subvolume named ``name``.
        """
        self.mount_top()
        try:
            _run([_BTRFS_CMD, _SUBVOLUME_CMD, _DELETE_CMD, self.top_path(name)])
        finally:
            self.umount_top()

    def list_subvolumes(self):
        """
        Return a list of the subvolume paths present in the test file system.
        """
        self.mount_top()
        try:
            out = _run([_BTRFS_CMD, _SUBVOLUME_CMD, _LIST_CMD, self.top_root])
        finally:
            self.umount_top()
        return [line.split(" path ", maxsplit=1)[1] for line in out.splitlines()]

    def all_volumes(self):
        return self.volumes

    def mount(self, name, subvol=None):
        """
        Mount the subvolume ``subvol`` (defaulting to ``name``) at the mount
        point for ``name``.
        """
        _run(
            [
                _MOUNT_CMD,
                "-o",
                f"subvol=/{subvol if subvol else name}",
                self.device,
                f"{self.mount_root}/{name}",
            ]
        )

    def mount_all(self):
        for subvol in self.all_volumes():
            self.mount(subvol)

    def umount(self, name):
        _run([_UMOUNT_CMD, f"{self.mount_root}/{name}"])

    def umount_all(self):
        for subvol in self.all_volumes():
            self.umount(subvol)

    def mount_points(self):
        return [f"{self.mount_root}/{name}" for name in self.all_volumes()]

    def block_devs(self):
        return [self.device]

    def touch_path(self, relpath):
        path = Path(f"{self.mount_root}/{relpath}")
        path.touch()

    def test_path(self, relpath):
        path = Path(f"{self.mount_root}/{relpath}")
        return path.exists()

    def dump_subvolumes(self):
        self.mount_top()
        try:
            subprocess.check_call([_BTRFS_CMD, _SUBVOLUME_CMD, _LIST_CMD, self.top_root])
        finally:
            self.umount_top()

    def destroy(self):
        self.umount_all()
        for subvol in self.all_volumes():
            os.rmdir(f"{self.mount_root}/{subvol}")
        for subdir in os.listdir(self.mount_root):
            os.rmdir(os.path.join(self.mount_root, subdir))
        os.rmdir(self.mount_root)

        # Delete nested subvolumes before their parents
        for subvol in sorted(self.list_subvolumes(), key=len, reverse=True):
            self.delete_subvolume(subvol)
        os.rmdir(self.top_root)

        self._lb.destroy_all()
