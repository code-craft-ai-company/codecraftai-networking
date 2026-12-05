"""
    .. module:: resolution
        :platform: Darwin, Linux, Unix, Windows
        :synopsis: Contains helper functions for resolving ip addresses.

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []

from typing import Any, List, Optional

import concurrent.futures
import ipaddress
import socket as _socket
import os
import subprocess

from ccai.networking import nativeinterfaces
from ccai.networking.constants import REGEX_IPV4_COMPONENTS, REGEX_IPV6_COMPONENTS

# ---------------------------------------------------------------------------
# Cross-repository type imports.
#
# ``SemanticError`` (codecraftai-errors), ``Aspects`` (codecraftai-interfaces),
# ``AddressPlane`` and ``IVPNClient`` (codecraftai-interfaces) are core
# dependencies. They are imported hard so a missing or mis-pathed core
# dependency fails loudly at import time. A previous ImportError fallback
# defined a SEPARATE ``SemanticError`` class, so callers' ``except`` /
# ``isinstance`` against the canonical type silently missed it.
# ---------------------------------------------------------------------------

from ccai.errors.exceptions import SemanticError
from ccai.aspects.aspects import Aspects
from ccai.interfaces.addressplane import AddressPlane
from ccai.interfaces.ivpnclient import IVPNClient


_OVERLAY_DNS_RESOLVER: Optional[Any] = None


def register_overlay_dns_resolver(*, resolver: Optional[Any]) -> None:
    """
        Register the overlay DNS resolver instance used by
        :func:`resolve_in_plane` when ``plane == AddressPlane.OVERLAY``
        and the injected ``vpn_client`` lookup misses.

        Passing ``None`` clears the registration (useful for test
        teardown).

        :param resolver: An object exposing ``resolve(*, name, aspects)
            -> Optional[str]``, or ``None`` to clear.

        :returns: ``None``.
    """
    global _OVERLAY_DNS_RESOLVER
    _OVERLAY_DNS_RESOLVER = resolver
    return


def get_overlay_dns_resolver() -> Optional[Any]:
    """
        Return the currently-registered overlay DNS resolver, or
        ``None`` when none has been registered.

        :returns: The registered resolver, or ``None``.
    """
    rtnval = _OVERLAY_DNS_RESOLVER
    return rtnval


def _gethostbyname_or_none(name: str) -> Optional[str]:
    """
        Resolve ``name`` with :func:`socket.gethostbyname`, returning ``None``
        when the OS resolver reports a failure.

        :param name: Host name to resolve.

        :returns: Address string, or ``None`` when resolution fails.
    """
    rtnval: Optional[str] = None
    try:
        rtnval = _socket.gethostbyname(name)
    except OSError:
        # socket.gaierror and socket.timeout are OSError subclasses.
        rtnval = None
    return rtnval


def _resolve_public(*, name: str, aspects: Aspects) -> Optional[str]:
    """
        Resolve ``name`` on the public plane via the OS public DNS
        resolver. Runs :func:`socket.gethostbyname` in a worker thread and
        waits at most ``aspects.connection_timeout`` seconds for it; the
        process-wide default socket timeout is never changed.  A lookup that
        outlives the timeout is abandoned (it ends when the OS resolver gives up)
        and ``None`` is returned.

        :param name: Host name to resolve.
        :param aspects: Behaviour controls.

        :returns: Address string, or ``None`` when resolution fails or times out.
    """
    rtnval: Optional[str] = None

    executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="resolve-public")
    try:
        lookup = executor.submit(_gethostbyname_or_none, name)
        try:
            rtnval = lookup.result(timeout=aspects.connection_timeout)
        except concurrent.futures.TimeoutError:
            # The caller's aspects.connection_timeout bounds the wait.
            rtnval = None
    finally:
        executor.shutdown(wait=False)

    return rtnval


def _resolve_private(*, name: str, aspects: Aspects) -> Optional[str]:
    """
        Resolve ``name`` on the private plane. The current networking
        package has no distinct private-DNS resolver, so the private
        path delegates to the same OS resolver as the public path but
        is kept as a separate function so callers and overlay/private
        paths remain trivially differentiable in tests and traces.

        :param name: Host name to resolve.
        :param aspects: Behaviour controls.

        :returns: Address string, or ``None`` when resolution fails.
    """
    rtnval = _resolve_public(name=name, aspects=aspects)
    return rtnval


def _resolve_overlay(
    *,
    name: str,
    aspects: Aspects,
    vpn_client: Optional[IVPNClient],
) -> Optional[str]:
    """
        Resolve ``name`` on the overlay plane.

        Consults the injected ``vpn_client.peer_addresses()`` map
        first; on a miss, falls through to the module-registered
        overlay DNS resolver (if any). Never falls back to the public
        or private resolvers.

        :param name: Host name to resolve.
        :param aspects: Behaviour controls.
        :param vpn_client: Optional overlay client to consult first.

        :returns: Address string, or ``None`` when no overlay resolver
            answers.
    """
    rtnval: Optional[str] = None

    if vpn_client is not None:
        peers = vpn_client.peer_addresses()
        if name in peers:
            rtnval = peers[name]

    if rtnval is None:
        resolver = _OVERLAY_DNS_RESOLVER
        if resolver is not None:
            candidate = resolver.resolve(name=name, aspects=aspects)
            rtnval = candidate

    return rtnval


def resolve_in_plane(
    *,
    name: str,
    plane: AddressPlane,
    aspects: Aspects,
    vpn_client: Optional[IVPNClient] = None,
) -> Optional[str]:
    """
        Resolve ``name`` to an address on the requested
        :class:`AddressPlane`.

        Dispatch is sealed: ``PUBLIC`` and ``PRIVATE`` consult the
        respective OS resolvers; ``OVERLAY`` consults the injected
        ``vpn_client`` first and then the module-registered overlay DNS
        resolver. ``OVERLAY`` MUST NOT fall back to ``PUBLIC`` or
        ``PRIVATE``: the caller declares the plane, the framework does
        not classify addresses by network range.

        :param name: Host name (short or FQDN) to resolve.
        :param plane: Which plane to consult.
        :param aspects: Behaviour controls (timeout, retries, logging).
        :param vpn_client: Optional overlay client consulted first when
            ``plane == AddressPlane.OVERLAY``.

        :returns: Address string, or ``None`` when no resolver answers.
        :raises: :class:`SemanticError` when ``name`` is empty or
            ``plane`` is an unknown :class:`AddressPlane` member.
    """
    if len(name) == 0:
        err_msg_lines = ["resolve_in_plane requires a non-empty 'name'."]
        err_msg = os.linesep.join(err_msg_lines)
        raise SemanticError(err_msg)

    rtnval: Optional[str] = None

    if plane == AddressPlane.PUBLIC:
        rtnval = _resolve_public(name=name, aspects=aspects)
    elif plane == AddressPlane.PRIVATE:
        rtnval = _resolve_private(name=name, aspects=aspects)
    elif plane == AddressPlane.OVERLAY:
        rtnval = _resolve_overlay(name=name, aspects=aspects, vpn_client=vpn_client)
    else:
        err_msg_lines = [
            "resolve_in_plane has no branch for the supplied AddressPlane member.",
            f"    plane: {plane!r}",
        ]
        err_msg = os.linesep.join(err_msg_lines)
        raise SemanticError(err_msg)

    return rtnval


def expand_ipv6_addr(addr: str) -> str:
    """
        Expands the ``::`` wildcard in an IPv6 address.

        :param addr: The IPv6 address to expand.

        :returns: The fully expanded IPv6 address.
    """
    expanded = addr

    # If we see '::' expand it, there should be only one
    double_colon_count = addr.count("::")
    if double_colon_count > 1:
        errmsg = f"Invalid IPv6 address which contains more than one wildcard '::'.  addr={addr}"
        raise ValueError(errmsg)
    elif double_colon_count == 1:
        before_colons, after_colons = addr.split("::")

        if before_colons == "" and after_colons == "":
            # The unspecified address '::' is all zeros.
            expanded = ":".join([ "0" ] * 8)

        elif before_colons == "":
            after_parts = after_colons.split(":")
            after_parts_len = len(after_parts)
            fill_part_count = 8 - after_parts_len
            fill_comp = [ nc for nc in '0' * fill_part_count ]
            expanded = ":".join(fill_comp) + ":" + after_colons

        elif after_colons == "":
            before_parts = before_colons.split(":")
            before_parts_len = len(before_parts)
            fill_part_count = 8 - before_parts_len
            fill_comp = [ nc for nc in '0' * fill_part_count ]
            expanded = before_colons + ":" + ":".join(fill_comp)

        else:
            after_parts = after_colons.split(":")
            after_parts_len = len(after_parts)
            before_parts = before_colons.split(":")
            before_parts_len = len(before_parts)

            fill_part_count = 8 - (after_parts_len + before_parts_len)
            fill_comp = [ nc for nc in '0' * fill_part_count ]
            expanded = before_colons + ":" + ":".join(fill_comp) + ":" + after_colons

    return expanded


def get_arp_table(normalize_hwaddr: bool=False):
    """
        Retrieves the ARP table from ``/proc/net/arp``.

        :param normalize_hwaddr: If ``True`` the hardware address is normalized by
            removing colons and converting to upper case.

        :returns: A dictionary keyed by hardware address with ARP table details.
    """
    arp_table = {}

    try:
        with open("/proc/net/arp", "r", encoding="utf-8") as aif:
            for line in aif.readlines()[1:]:  # skip header line
                fields = line.split()
                if len(fields) >= 6:
                    ip, hwtype, flags, hwaddr, mask, ifname = fields[:6]
                    if normalize_hwaddr:
                        hwaddr = hwaddr.replace(":", "").upper()
                    iinfo = {
                        hwaddr: {
                            "hwaddr": hwaddr,
                            "ip": ip,
                            "ifname": ifname,
                            "hwtype": hwtype,
                            "flags": flags,
                            "mask": mask,
                        }
                    }
                    arp_table.update(iinfo)
    except FileNotFoundError:
        # Non-Linux platforms may not expose '/proc/net/arp'
        pass

    return arp_table


def is_ipv4_address(candidate: str) -> bool:
    """
        Checks to see if ``candidate`` is an IPv4 address in dotted-decimal form.  The
        text must be exactly an address: surrounding whitespace and components with
        leading zeros are rejected, as :class:`ipaddress.IPv4Address` rejects them.

        :param candidate: A string that is to be checked to see if it is a valid IPv4 address.

        :returns: A boolean indicating if an IP address is an IPv4 address
    """
    is_ipv4 = False

    if isinstance(candidate, str):
        try:
            ipaddress.IPv4Address(candidate)
            is_ipv4 = True
        except ValueError:
            is_ipv4 = False

    return is_ipv4


def is_ipv6_address(candidate: str) -> bool:
    """
        Checks to see if ``candidate`` is an IPv6 address.  The unspecified address
        ``::``, IPv4-mapped addresses (``::ffff:1.2.3.4``) and scoped addresses
        (``fe80::1%eth0``) are IPv6 addresses.

        :param candidate: A string that is to be checked to see if it is a valid IPv6 address.

        :returns: A boolean indicating if an IP address is an IPv6 address

        :raises ValueError: If ``candidate`` contains more than one ``::`` wildcard (raised
                            by :func:`expand_ipv6_addr`).
    """
    is_ipv6 = False

    # Strip an optional '%zone' scope suffix before parsing.
    address_text = candidate.split("%", 1)[0]

    # Kept for its documented ValueError on more than one '::' wildcard.
    expand_ipv6_addr(address_text)

    try:
        ipaddress.IPv6Address(address_text)
        is_ipv6 = True
    except ValueError:
        is_ipv6 = False

    return is_ipv6


def refresh_arp_table(
    exclude_interfaces: Optional[List[str]] = None,
    include_interfaces: Optional[List[str]] = None,
):
    """
        Refreshes the local ARP table by pinging hosts reachable from the
        specified network interfaces.

        :param exclude_interfaces: Interfaces that should not be scanned.
        :param include_interfaces: Optional list of specific interfaces to scan.

        :returns: ``None``
    """

    if exclude_interfaces is None:
        exclude_interfaces = ["lo"]

    interface_list = include_interfaces if include_interfaces is not None else nativeinterfaces.list_interfaces()
    
    for ifname in interface_list:
        if ifname not in exclude_interfaces:
            address_info = nativeinterfaces.interface_addresses(ifname)
            if address_info is not None:
                # Only attempt to refresh ARP using IPv4 addresses
                if _socket.AF_INET in address_info:
                    for addr_info in address_info[_socket.AF_INET]:
                        ifaddress = addr_info.get("addr")
                        if is_ipv4_address(ifaddress):
                            prefix = ".".join(ifaddress.split(".")[:-1])
                            # Fan out one ping per host in the /24 to populate the
                            # ARP table. Each ping is launched as an argv list (no
                            # shell, no string interpolation) and all are awaited,
                            # replacing the prior os.system bash fan-out.
                            ping_procs = []
                            for host_octet in range(1, 255):
                                target = "{}.{}".format(prefix, host_octet)
                                ping_proc = subprocess.Popen(
                                    ["ping", target, "-w", "5", "-c", "1"],
                                    stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL,
                                )
                                ping_procs.append(ping_proc)
                            for ping_proc in ping_procs:
                                ping_proc.wait()

    return


if __name__ == "__main__":
    refresh_arp_table()
