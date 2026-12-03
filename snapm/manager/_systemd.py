# Copyright Red Hat
#
# snapm/manager/_systemd.py - Snapshot Manager systemd interface
#
# This file is part of the snapm project.
#
# SPDX-License-Identifier: Apache-2.0
"""
General systemd unit management for Snapshot Manager.
"""

import time
import logging
from enum import Enum
from math import ceil

import dbus

from snapm import SnapmNotFoundError, SnapmSystemdError, SnapmSystemdPendingError

_log = logging.getLogger(__name__)

_log_debug = _log.debug
_log_info = _log.info
_log_warn = _log.warning
_log_error = _log.error

# Constants for systemd DBus interface
_SYSTEMD_TOP_OBJECT = "org.freedesktop.systemd1"
_SYSTEMD_TOP_PATH = "/org/freedesktop/systemd1"
_ORG_FREEDESTOP_DBUS_PROPS = "org.freedesktop.DBus.Properties"

# Unit properties naming units that this unit is ordered after.
_UNIT_DEPENDS_PROPERTIES = ("After",)

# Unit properties naming units that this unit is ordered before.
_UNIT_DEPENDED_PROPERTIES = ("Before",)

# DBus error names returned when a unit is not currently loaded, or when the
# unit name itself is not a valid systemd unit name.
_UNIT_NOT_LOADED_ERRORS = (
    "org.freedesktop.systemd1.NoSuchUnit",
    "org.freedesktop.DBus.Error.InvalidArgs",
)

# DBus error names returned when no unit file exists for a unit name, or when
# the unit name itself is not a valid systemd unit name.
_NO_UNIT_FILE_ERRORS = (
    "org.freedesktop.systemd1.NoSuchUnit",
    "org.freedesktop.DBus.Error.FileNotFound",
    "org.freedesktop.DBus.Error.InvalidArgs",
)

# Unit LoadState value for a unit that has no corresponding unit file.
_LOAD_STATE_NOT_FOUND = "not-found"

# Unit ActiveState values for a unit that is no longer running. A unit that
# does not shut down cleanly, including one killed by systemd after its own
# TimeoutStopSec expires, ends up in the 'failed' state rather than
# 'inactive': the unit is stopped in either case.
_STOPPED_ACTIVE_STATES = ("inactive", "failed")

# D-Bus polling delay in seconds
_POLL_DELAY = 0.1

# Default D-Bus polling timeout in seconds, applied to a unit that declares
# no job timeout of its own.
_POLL_TIMEOUT = 30.0

# Upper bound on the D-Bus polling timeout in seconds. A unit may declare an
# unbounded, or simply very long, job timeout: snapm waits for service units
# with the system live and cannot wait indefinitely for any one of them.
_POLL_TIMEOUT_MAX = 300.0

# Time allowed beyond a unit's own job timeout, in seconds. systemd kills a
# job that exceeds its timeout, so a unit that has not reached the expected
# state by then has genuinely failed rather than merely being slow.
_POLL_TIMEOUT_SLACK = 5.0

# The systemd Service interface, which carries the per-unit job timeouts.
_SYSTEMD_SERVICE_IFACE = f"{_SYSTEMD_TOP_OBJECT}.Service"

# Unit property giving the time systemd allows for a unit to start.
_TIMEOUT_START_PROPERTY = "TimeoutStartUSec"

# Unit property giving the time systemd allows for a unit to stop.
_TIMEOUT_STOP_PROPERTY = "TimeoutStopUSec"

# The systemd USEC_INFINITY value, used for an unbounded job timeout.
_USEC_INFINITY = 2**64 - 1


class UnitStatus(Enum):
    """
    Enum class representing the possible unit status values.
    """

    DISABLED = "disable"
    ENABLED = "enabled"
    RUNNING = "running"
    STOPPED = "stopped"
    INVALID = "invalid"


def _unit_job_timeout(bus, manager, unit_name: str, prop: str) -> float:
    """
    Obtain the job timeout given by the unit property ``prop`` for the unit
    named by ``unit_name``, in seconds.

    Only service units declare job timeouts: a unit that has no ``prop``
    property, or that cannot be loaded, takes the default timeout. An
    unbounded timeout is reported as ``_POLL_TIMEOUT_MAX``.

    :param bus: The system bus to query.
    :param manager: The systemd manager DBus interface to query.
    :param unit_name: A string naming the unit.
    :param prop: The name of the unit timeout property to obtain.
    :returns: The job timeout of the unit in seconds.
    :rtype: float
    """
    try:
        unit_obj_path = manager.GetUnit(unit_name)
        unit = bus.get_object(_SYSTEMD_TOP_OBJECT, str(unit_obj_path))
        unit_props = dbus.Interface(unit, _ORG_FREEDESTOP_DBUS_PROPS)
        usec = int(unit_props.Get(_SYSTEMD_SERVICE_IFACE, prop))
    except (dbus.DBusException, ValueError, TypeError) as err:
        _log_debug("No %s property for unit %s: %s", prop, unit_name, err)
        return _POLL_TIMEOUT

    if usec >= _USEC_INFINITY:
        _log_debug("Unit %s declares an unbounded %s", unit_name, prop)
        return _POLL_TIMEOUT_MAX

    return usec / 1000000


def _poll_iterations(timeout: float) -> int:
    """
    Return the number of ``_POLL_DELAY`` iterations needed to wait for
    ``timeout`` seconds, plus an allowance for systemd to act on a job that
    has exceeded its own timeout.

    The result is clamped to at least one iteration and to no more than
    ``_POLL_TIMEOUT_MAX`` seconds worth of iterations.

    :param timeout: The job timeout to wait for, in seconds.
    :returns: The number of polling iterations to carry out.
    :rtype: int
    """
    timeout = min(timeout + _POLL_TIMEOUT_SLACK, _POLL_TIMEOUT_MAX)
    return max(1, ceil(timeout / _POLL_DELAY))


def enable_unit(unit_name: str):
    """
    Enable a systemd unit.

    This must be called before attempting to start the unit.

    :param unit_name: A string specifying the unit name.
    :raises: ``SnapmSystemdError`` if the unit could not be enabled.
    """
    try:
        bus = dbus.SystemBus()
        systemd = bus.get_object(
            _SYSTEMD_TOP_OBJECT,
            _SYSTEMD_TOP_PATH,
        )
        manager = dbus.Interface(systemd, f"{_SYSTEMD_TOP_OBJECT}.Manager")

        manager.LoadUnit(unit_name)
        manager.EnableUnitFiles([unit_name], False, True)
        manager.Reload()

    except dbus.DBusException as err:  # pragma: no cover
        raise SnapmSystemdError(f"DBus error: {err}") from err


def start_unit(unit_name: str):
    """
    Start a unit represented by ``unit_name`` after a previous call to
    ``enable_unit()``.

    :param unit_name: A string specifying the unit name.
    :raises: ``SnapmSystemdError`` if the unit could not be started.
    """
    try:
        bus = dbus.SystemBus()
        systemd = bus.get_object(
            _SYSTEMD_TOP_OBJECT,
            _SYSTEMD_TOP_PATH,
        )
        manager = dbus.Interface(systemd, f"{_SYSTEMD_TOP_OBJECT}.Manager")

        manager.StartUnit(unit_name, "replace")

        # The unit is loaded once the start job has been queued: wait for it
        # for as long as systemd allows the unit itself to take to start.
        poll_max = _poll_iterations(
            _unit_job_timeout(bus, manager, unit_name, _TIMEOUT_START_PROPERTY)
        )

        for _ in range(poll_max):
            unit_obj_path = manager.GetUnit(unit_name)
            unit = bus.get_object(_SYSTEMD_TOP_OBJECT, str(unit_obj_path))
            unit_props = dbus.Interface(unit, _ORG_FREEDESTOP_DBUS_PROPS)
            active_state = unit_props.Get(f"{_SYSTEMD_TOP_OBJECT}.Unit", "ActiveState")
            if active_state == "active":
                _log_info("%s is active.", unit_name)
                return
            time.sleep(_POLL_DELAY)  # pragma: no cover

        raise SnapmSystemdError(
            f"Timed out attempting to activate {unit_name}."
        )  # pragma: no cover

    except dbus.DBusException as err:  # pragma: no cover
        raise SnapmSystemdError(f"DBus error: {err}") from err


def stop_unit(unit_name: str):
    """
    Stop a unit represented by ``unit_name``.

    A stop request that systemd rejects raises ``SnapmSystemdError``: the unit
    has not been asked to stop. A stop job that systemd accepts but that
    cannot be confirmed to have completed raises ``SnapmSystemdPendingError``:
    the job remains queued and the unit may stop at any time. Callers that
    must undo the stop are required to do so in the latter case.

    :param unit_name: A string naming the unit.
    :raises: ``SnapmSystemdError`` if the stop request was rejected.
    :raises: ``SnapmSystemdPendingError`` if the stop job was accepted but
             could not be confirmed to have completed.
    """
    try:
        bus = dbus.SystemBus()
        systemd = bus.get_object(
            _SYSTEMD_TOP_OBJECT,
            _SYSTEMD_TOP_PATH,
        )
        manager = dbus.Interface(systemd, f"{_SYSTEMD_TOP_OBJECT}.Manager")

        # Read the unit's own stop timeout while the unit is still loaded:
        # once it has stopped it may no longer be possible to query.
        poll_max = _poll_iterations(
            _unit_job_timeout(bus, manager, unit_name, _TIMEOUT_STOP_PROPERTY)
        )

        job = manager.StopUnit(unit_name, "replace")
    except dbus.DBusException as err:  # pragma: no cover
        # The request was rejected: no stop job exists for this unit.
        _log_error("DBus error: %s", err)
        raise SnapmSystemdError(f"DBus error: {err}") from err

    # systemd has accepted a stop job for unit_name. From this point the unit
    # may stop at any time, whether or not the wait below succeeds.
    _log_debug("Waiting for stop job %s for unit %s", job, unit_name)

    try:
        for _ in range(poll_max):
            try:
                unit_obj_path = manager.GetUnit(unit_name)
                unit = bus.get_object(_SYSTEMD_TOP_OBJECT, str(unit_obj_path))
                unit_props = dbus.Interface(unit, _ORG_FREEDESTOP_DBUS_PROPS)
                active_state = unit_props.Get(
                    f"{_SYSTEMD_TOP_OBJECT}.Unit", "ActiveState"
                )
                if active_state in _STOPPED_ACTIVE_STATES:
                    _log_info("%s has been stopped (%s).", unit_name, active_state)
                    return
            except dbus.DBusException as err:  # pragma: no cover
                if err.get_dbus_name() == "org.freedesktop.systemd1.NoSuchUnit":
                    _log_info("%s has been stopped.", unit_name)
                    return
                raise
            time.sleep(_POLL_DELAY)  # pragma: no cover

    except dbus.DBusException as err:  # pragma: no cover
        _log_error("DBus error: %s", err)
        raise SnapmSystemdPendingError(
            f"DBus error waiting for {unit_name} to stop: {err}"
        ) from err

    raise SnapmSystemdPendingError(  # pragma: no cover
        f"Timed out attempting to deactivate {unit_name}."
    )


def disable_unit(unit_name: str):
    """
    Disable the unit represented by ``unit_name``.

    :param unit_name: A string naming the unit.
    :raises: ``SnapmSystemdError`` if the unit could not be disabled.
    """
    try:
        bus = dbus.SystemBus()
        systemd = bus.get_object(
            _SYSTEMD_TOP_OBJECT,
            _SYSTEMD_TOP_PATH,
        )
        manager = dbus.Interface(systemd, f"{_SYSTEMD_TOP_OBJECT}.Manager")

        stop_unit(unit_name)
        manager.DisableUnitFiles([unit_name], False)
        manager.Reload()

        _log_info("%s has been disabled and stopped.", unit_name)

    except dbus.DBusException as err:  # pragma: no cover
        _log_error("DBus error disabling unit: %s", err)
        raise SnapmSystemdError(f"Failed to disable unit: {err}") from err


def _unit_file_state(manager, unit_name: str):
    """
    Obtain the unit file state of the unit named by ``unit_name``.

    A unit name for which no unit file exists, including a name that is not a
    valid systemd unit name, has no unit file state: ``None`` is returned in
    this case.

    :param manager: The systemd manager DBus interface to query.
    :param unit_name: A string naming the unit.
    :returns: The unit file state of the unit, or ``None`` if no unit file
              exists for ``unit_name``.
    :rtype: str or None
    """
    try:
        return str(manager.GetUnitFileState(unit_name))
    except dbus.DBusException as err:
        if err.get_dbus_name() not in _NO_UNIT_FILE_ERRORS:
            raise
        _log_debug("No unit file for unit %s: %s", unit_name, err)
        return None


def unit_status(unit_name: str):
    """
    Obtain status of unit ``unit_name``. Returns an instance of ``UnitStatus``
    reflecting the current state of the unit.

    A unit that is known to systemd but that is neither enabled nor active is
    reported as ``UnitStatus.DISABLED``. A unit name for which no unit file
    exists, including a name that is not a valid systemd unit name, is not a
    known unit and raises ``SnapmNotFoundError``.

    :param unit_name: A string naming the unit.
    :returns: The current status of the unit.
    :rtype: ``UnitStatus``
    :raises: ``SnapmNotFoundError`` if no unit named ``unit_name`` exists.
    :raises: ``SnapmSystemdError`` if the unit status could not be obtained.
    """
    try:
        bus = dbus.SystemBus()
        systemd = bus.get_object(
            _SYSTEMD_TOP_OBJECT,
            _SYSTEMD_TOP_PATH,
        )
        manager = dbus.Interface(systemd, f"{_SYSTEMD_TOP_OBJECT}.Manager")

        try:
            unit_obj_path = manager.GetUnit(unit_name)
        except dbus.DBusException as err:
            if err.get_dbus_name() not in _UNIT_NOT_LOADED_ERRORS:
                raise err
            # The unit is not loaded: fall back to the unit file state to
            # distinguish a disabled unit from a unit that does not exist.
            unit_file_state = _unit_file_state(manager, unit_name)
            if unit_file_state is None:
                raise SnapmNotFoundError(f"Unknown service unit: {unit_name}") from err
            _log_debug("unit(%s) state file: %s", unit_name, unit_file_state)
            if unit_file_state in ("enabled", "enabled-runtime"):
                return UnitStatus.ENABLED
            return UnitStatus.DISABLED

        unit = bus.get_object(_SYSTEMD_TOP_OBJECT, str(unit_obj_path))
        unit_props = dbus.Interface(unit, _ORG_FREEDESTOP_DBUS_PROPS)

        load_state = unit_props.Get(f"{_SYSTEMD_TOP_OBJECT}.Unit", "LoadState")
        active_state = unit_props.Get(f"{_SYSTEMD_TOP_OBJECT}.Unit", "ActiveState")

        _log_debug(
            "unit(%s) state load: %s, active: %s",
            unit_name,
            load_state,
            active_state,
        )

        # A unit may be loaded with no unit file, for example when it is
        # referenced as a dependency of another unit: this is not a unit that
        # can be enabled, started, or stopped.
        if load_state == _LOAD_STATE_NOT_FOUND:  # pragma: no cover
            raise SnapmNotFoundError(f"Unknown service unit: {unit_name}")

        if load_state == "loaded":
            if active_state == "active":
                return UnitStatus.RUNNING
            if active_state == "inactive":
                unit_file_state = unit_props.Get(
                    f"{_SYSTEMD_TOP_OBJECT}.Unit", "UnitFileState"
                )
                if unit_file_state in ("enabled", "enabled-runtime"):
                    return UnitStatus.ENABLED
                return UnitStatus.DISABLED
        return UnitStatus.INVALID  # pragma: no cover

    except dbus.DBusException as err:  # pragma: no cover
        _log_error("DBus error getting status for unit: %s", err)
        raise SnapmSystemdError(f"Failed to get unit status: {err}") from err


def _unit_dependencies(unit_name: str):
    """
    Obtain the dependencies of the unit ``unit_name``.

    Two sets of unit names are returned: units ordered before ``unit_name``
    by ``After``, and units ordered after it by ``Before``.

    A unit that cannot be loaded, for example because no corresponding unit
    file exists, has no dependencies: a pair of empty sets is returned in this
    case.

    :param unit_name: A string naming the unit.
    :returns: A tuple of two sets of unit names, ``(depends, depended)``.
    :rtype: tuple
    :raises: ``SnapmSystemdError`` if the unit dependencies could not be
             obtained.
    """
    try:
        bus = dbus.SystemBus()
        systemd = bus.get_object(
            _SYSTEMD_TOP_OBJECT,
            _SYSTEMD_TOP_PATH,
        )
        manager = dbus.Interface(systemd, f"{_SYSTEMD_TOP_OBJECT}.Manager")

        try:
            unit_obj_path = manager.LoadUnit(unit_name)
        except dbus.DBusException as err:
            _log_debug("Could not load unit %s: %s", unit_name, err)
            if err.get_dbus_name() not in (
                "org.freedesktop.systemd1.NoSuchUnit",
                "org.freedesktop.DBus.Error.InvalidArgs",
            ):
                raise
            return (set(), set())

        unit = bus.get_object(_SYSTEMD_TOP_OBJECT, str(unit_obj_path))
        unit_props = dbus.Interface(unit, _ORG_FREEDESTOP_DBUS_PROPS)
        props = unit_props.GetAll(f"{_SYSTEMD_TOP_OBJECT}.Unit")

        depends = set()
        for prop in _UNIT_DEPENDS_PROPERTIES:
            depends.update(str(name) for name in props.get(prop, []))

        depended = set()
        for prop in _UNIT_DEPENDED_PROPERTIES:
            depended.update(str(name) for name in props.get(prop, []))

        _log_debug(
            "unit(%s) depends on: %s, depended on by: %s",
            unit_name,
            ",".join(sorted(depends)) or "-",
            ",".join(sorted(depended)) or "-",
        )

        return (depends, depended)

    except dbus.DBusException as err:  # pragma: no cover
        _log_error("DBus error getting dependencies for unit: %s", err)
        raise SnapmSystemdError(f"Failed to get unit dependencies: {err}") from err


def sort_units(unit_names: list):
    """
    Sort the units named by ``unit_names`` into systemd dependency order.

    The returned list is ordered so that each unit precedes the units that it
    depends upon: a caller may stop the units by iterating over the list in
    order, stopping each unit in turn, and may reverse the operation by
    walking the list backwards, starting each unit in turn.

    Only dependencies between members of ``unit_names`` are considered:
    dependencies on units that are not named in the list are ignored.
    Duplicate names are removed and units with no dependency relationship
    retain their relative order from ``unit_names``.

    A dependency loop cannot be ordered: the loop is broken at the first
    remaining unit in list order and a warning is logged.

    :param unit_names: A list of strings naming the units to sort.
    :returns: A new list naming the units in dependency order.
    :rtype: list
    :raises: ``SnapmSystemdError`` if the unit dependencies could not be
             obtained.
    """
    # Remove duplicate names while preserving the caller's ordering
    units = list(dict.fromkeys(unit_names))
    if len(units) < 2:
        return units

    unit_set = set(units)

    # Map each unit to the set of units that must be stopped after it
    precedes = {unit: set() for unit in units}
    for unit in units:
        (depends, depended) = _unit_dependencies(unit)
        # This unit must be stopped before the units that it depends upon
        precedes[unit].update(depends & unit_set)
        # Units that depend upon this unit must be stopped before it
        for other in depended & unit_set:
            precedes[other].add(unit)
        precedes[unit].discard(unit)

    in_degree = {unit: 0 for unit in units}
    for others in precedes.values():
        for other in others:
            in_degree[other] += 1

    ordered = []
    remaining = list(units)
    while remaining:
        ready = next((unit for unit in remaining if not in_degree[unit]), None)
        if ready is None:
            ready = remaining[0]
            _log_warn(
                "Dependency loop sorting units: breaking loop at unit '%s'", ready
            )
        remaining.remove(ready)
        ordered.append(ready)
        for other in precedes[ready]:
            in_degree[other] -= 1

    _log_debug("Sorted units into dependency order: %s", ",".join(ordered))

    return ordered


__all__ = [
    "UnitStatus",
    "enable_unit",
    "start_unit",
    "stop_unit",
    "disable_unit",
    "unit_status",
    "sort_units",
]
