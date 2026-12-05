"""
    .. module:: interfaces
        :platform: Darwin, Linux, Unix, Windows
        :synopsis: Contains helper functions for working with internet interfaces

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []

from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple, Union

from enum import IntEnum

import os
import re
import socket
import subprocess

from ccai.networking import nativeinterfaces

from ccai.errors.exceptions import ConfigurationError
from ccai.interfaces.vpnoverlayprofile import SUPPORTED_VPN_PROVIDERS


#: The ``IFF_LOOPBACK`` bit of the Linux ``/sys/class/net/<ifname>/flags`` value.
SYSFS_IFF_LOOPBACK = 0x8

#: The ``IFF_POINTOPOINT`` bit of the Linux ``/sys/class/net/<ifname>/flags`` value.
SYSFS_IFF_POINTOPOINT = 0x10

class InterfaceClass(IntEnum):
    """
        Enumeration that defines types of network interfaces.

        Integer values are part of the on-disk / serialisation contract
        for landscape configurations. New members append; existing
        members never renumber. Downstream code may rely on the
        stability of these integer values across releases.
    """

    UNKNOWN = 0
    LOOPBACK = 1
    BRIDGE = 2
    WIRED = 3
    WIRELESS = 4
    TUNNEL = 5
    VPN_OVERLAY = 6


OVERLAY_INTERFACE_PATTERNS: Dict[str, List[str]] = {
    "tailscale": [r"^tailscale\d+$", r"^utun\d+$"],
    "twingate":  [r"^sdwan\d*$",     r"^twingate\d*$"],
}


@dataclass(frozen=True)
class InterfaceDescriptor:
    """
        Describes a single network interface for landscape and discovery
        code. Frozen so instances are hashable and equal-by-value.

        :param name: OS-level interface name (e.g. ``"eth0"``,
            ``"tailscale0"``).
        :param interface_class: One of :class:`InterfaceClass`.
        :param provider: Required when ``interface_class ==
            InterfaceClass.VPN_OVERLAY``; must be ``None`` for every
            other interface class.

        :raises: :class:`ConfigurationError` when the bidirectional
            ``VPN_OVERLAY`` <=> ``provider is not None`` invariant is
            violated, or when ``provider`` is not in
            :data:`ccai.interfaces.vpnoverlayprofile.SUPPORTED_VPN_PROVIDERS`.
    """
    name: str
    interface_class: InterfaceClass
    provider: Optional[str] = None

    def __post_init__(self) -> None:
        """
            Enforce the bidirectional ``VPN_OVERLAY`` <=> ``provider``
            invariant and the supported-providers constraint.

            :raises: :class:`ConfigurationError`
        """
        is_overlay = self.interface_class == InterfaceClass.VPN_OVERLAY
        provider_is_set = self.provider is not None

        if is_overlay and not provider_is_set:
            err_msg_lines = [
                "InterfaceDescriptor with interface_class=VPN_OVERLAY requires a non-None 'provider'.",
                f"    name: {self.name!r}",
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise ConfigurationError(err_msg)

        if not is_overlay and provider_is_set:
            err_msg_lines = [
                "InterfaceDescriptor 'provider' is only valid when interface_class == VPN_OVERLAY.",
                f"    name: {self.name!r}",
                f"    interface_class: {self.interface_class!r}",
                f"    provider: {self.provider!r}",
            ]
            err_msg = os.linesep.join(err_msg_lines)
            raise ConfigurationError(err_msg)

        if is_overlay and provider_is_set:
            if self.provider not in SUPPORTED_VPN_PROVIDERS:
                err_msg_lines = [
                    "InterfaceDescriptor 'provider' must be one of the supported providers.",
                    f"    expected: {SUPPORTED_VPN_PROVIDERS!r}",
                    f"    actual:   {self.provider!r}",
                ]
                err_msg = os.linesep.join(err_msg_lines)
                raise ConfigurationError(err_msg)

        return


def detect_overlay_provider(*, name: str) -> Optional[str]:
    """
        Best-effort classification of an interface name to an overlay
        provider id by pattern-matching against
        :data:`OVERLAY_INTERFACE_PATTERNS`.

        This is a hint for discovery routines, NOT authoritative
        classification. Authoritative classification comes from the
        ``IVPNClient`` runtime contract.

        :param name: Interface name to classify.

        :returns: ``"tailscale"`` / ``"twingate"`` / ``None``.
    """
    rtnval: Optional[str] = None
    for provider, patterns in OVERLAY_INTERFACE_PATTERNS.items():
        matched = False
        for pat in patterns:
            mobj = re.match(pat, name)
            if mobj is not None:
                matched = True
                break
        if matched:
            rtnval = provider
            break
    return rtnval

def encode_address(address: str) -> bytes:
    """
        Encodes the address string to bytes.

        :param address: The IP address to encode.

        :returns: A packed string suitable for use with low-level network functions.
    """
    is_ipv6 = ':' in address
    address_family = socket.AF_INET6 if is_ipv6 else socket.AF_INET
    return socket.inet_pton(address_family, address)


def get_all_ipv4_interfaces() -> List[str]:
    """
        Enumerates local network interfaces that have an IPv4 address.

        :returns: List of interface names with IPv4 connectivity.
    """

    iface_names = []

    for ifname in nativeinterfaces.list_interfaces():
        address_info = nativeinterfaces.interface_addresses(ifname)
        if address_info is not None and socket.AF_INET in address_info:
            if len(address_info[socket.AF_INET]) > 0:
                iface_names.append(ifname)

    return iface_names


def get_all_ipv6_interfaces() -> List[str]:
    """
        Enumerates local network interfaces that have an IPv6 address.

        :returns: List of interface names with IPv6 connectivity.
    """

    iface_names = []

    for ifname in nativeinterfaces.list_interfaces():
        address_info = nativeinterfaces.interface_addresses(ifname)
        if address_info is not None and socket.AF_INET6 in address_info:
            if len(address_info[socket.AF_INET6]) > 0:
                iface_names.append(ifname)

    return iface_names


def get_ipv4_address(ifname: str) -> Union[str, None]:
    """
        Get the first IPv4 address associated with the specified interface name.

        :param ifname: The interface name to lookup the IP address for.

        :returns: The IPv4 address associated with the specified interface name or ``None``
    """
    addr = None

    address_info = nativeinterfaces.interface_addresses(ifname)
    if address_info is not None and socket.AF_INET in address_info:
        addr_info = address_info[socket.AF_INET][0]
        addr = addr_info["addr"]

    return addr

def get_ipv6_address(ifname: str) -> Union[str, None]:
    """
        Get the first IPv6 address associated with the specified interface name.

        :param ifname: The interface name to lookup the IP address for.

        :returns: The IPv6 address associated with the specified interface name or ``None``
    """
    addr = None

    address_info = nativeinterfaces.interface_addresses(ifname)
    if address_info is not None and socket.AF_INET6 in address_info:
        addr_info = address_info[socket.AF_INET6][0]
        addr = addr_info["addr"]

    return addr

def get_correspondance_interface(ref_ip: str, ref_port: int, addr_family=socket.AF_INET) -> Tuple[Optional[str], Optional[str]]:
    """
        Utilizes the TCP stack to make a connection to a remote computer and utilizes
        gets the network interface that was used to connect to the remote computer.
        This network interface is the network interface that is likely to be visible
        to the remote computer and thus could be used to establish services that will
        be visible to the remote computer.

        :param ref_ip: An IP address of a computer that is on the subnet that you wish
            to find the correspondance ip address for and that is hosting a
            service that will accept a TCP connection from a client.
        :param ref_port: The port number of a service on a computer that will accept a
            TCP connection so we can determine a path to the computer.
        :param addr_family: The socket address family to utilize when making a remote
            connection to a host ``socket.AF_INET`` or ``socket.AF_INET6``.
            The address family used will determine the type of IP address
            returned from this function.

        :returns: The correspondance interface and IP address that can be used to setup a
            service that is visible to the reference IP address.
    """

    corr_iface = None

    corr_ip = get_correspondance_ip_address(ref_ip, ref_port, addr_family=addr_family)

    if corr_ip is not None:
        corr_iface = get_interface_for_ip(corr_ip)

    return corr_iface, corr_ip

def get_correspondance_ip_address(ref_ip: str, ref_port: int=1, addr_family=socket.AF_INET) -> Optional[str]:
    """
        Utilizes the TCP stack to make a connection to a remote computer and utilizes
        gets the socket address of the socket that connected to the remote computer.
        This socket address is the address of the socket that is likely to be visible
        to the remote computer and thus could be used to establish services that will
        be visible to the remote computer.

        :param ref_ip: An IP address of a computer that is on the subnet that you wish
            to find the correspondance ip address for and that is hosting a
            service that will accept a TCP connection from a client.
        :param ref_port: The port number of a service on a computer that will accept a
            TCP connection so we can determine a path to the computer.
        :param addr_family: The socket address family to utilize when making a remote
            connection to a host ``socket.AF_INET`` or ``socket.AF_INET6``.
            The address family used will determine the type of IP address
            returned from this function.

        :returns: The correspondance IP address that can be used to setup a service that
            is visible to the reference IP address.
    """
    corr_ip = None

    sock = socket.socket(addr_family, socket.SOCK_DGRAM)
    try:
        sock.connect((ref_ip, ref_port))
        # An IPv4 socket name is (host, port); an IPv6 one is (host, port, flowinfo, scope_id).
        corr_ip = sock.getsockname()[0]
    except OSError:
        # The socket connect/getsockname failed (no route, bad address family);
        # there is no correspondence address, so return None. Narrowed from a
        # bare Exception so programming errors are not masked as a benign None.
        pass
    finally:
        sock.close()

    return corr_ip

def get_interface_for_ip(if_addr: str) -> str:
    """
        Finds the interface name on the local machine for the internet address provided.

        :param if_addr: The internet address on the local machine to find the interface name for.

        :returns: The ifname that corresponds to the address provided.
    """
    addr_info = socket.getaddrinfo(if_addr, 80)
    addr_family=addr_info[0][0]

    if_name = None

    iface_name_list = [ iface for iface in nativeinterfaces.list_interfaces() ]
    for iface in iface_name_list:
        if_address_table = nativeinterfaces.interface_addresses(iface)
        if addr_family in if_address_table:
            faddr_list = if_address_table[addr_family]
            for faddr in faddr_list:
                if 'addr' in faddr:
                    ipaddr = faddr['addr']
                    if ipaddr == if_addr:
                        if_name = iface
                        break
        if if_name is not None:
            break

    return if_name

def get_interface_class_table() -> Dict[str, InterfaceClass]:
    """
        Creates a dictionary lookup table of interface names to :class:`InterfaceClass` enumerations.

        :returns: The table of interface names to interface class values.
    """

    results = {}

    iface_name_list = [ iface for iface in nativeinterfaces.list_interfaces() ]
    for ifname in iface_name_list:
        ifcls = get_interface_class(ifname)
        results[ifname] = ifcls

    return results

def get_interface_class(ifname: str) -> InterfaceClass:
    """
        Returns an :class:`InterfaceClass` value for the interface name specified.

        :param ifname: The name of the interface to determine the interface class for.

        :returns: An :class:`InterfaceClass` that corresponds to the specified interface.
    """

    if_syscls_path = "/sys/class/net/{}".format(ifname)

    if not os.path.exists(if_syscls_path):
        raise FileNotFoundError("No sys class path found for interface={} exp={}".format(ifname, if_syscls_path))
    
    if_files_list = os.listdir(if_syscls_path)
    
    if_class = InterfaceClass.UNKNOWN
    if "wireless" in if_files_list:
        if_class = InterfaceClass.WIRELESS
    elif "bridge" in if_files_list:
        if_class = InterfaceClass.BRIDGE
    elif "flags" in if_files_list:
        # Read the kernel's interface flags directly, so classifying an interface does
        # not depend on the net-tools 'ifconfig' command being installed or on the PATH.
        if_flags_path = os.path.join(if_syscls_path, "flags")
        with open(if_flags_path, "r") as flags_file:
            ifflags_value = int(flags_file.read().strip(), 16)
        if ifflags_value & SYSFS_IFF_LOOPBACK:
            if_class = InterfaceClass.LOOPBACK
        elif ifflags_value & SYSFS_IFF_POINTOPOINT:
            if_class = InterfaceClass.TUNNEL
        else:
            if_class = InterfaceClass.WIRED
    else:
        # Run ifconfig with the interface as a separate argv element (no shell),
        # then select the 'flags' line in Python — avoids a shell=True string
        # interpolation injection sink on the public ifname parameter.
        ifconfig_output = subprocess.check_output(["ifconfig", ifname]).decode('utf8')
        ifinfo = ""
        for output_line in ifconfig_output.splitlines():
            if "flags" in output_line:
                ifinfo = output_line
                break
        mobj: Optional[re.Match] = re.match(r"[^<]*.([^>]*)", ifinfo)
        if mobj is not None:
            ifflags = mobj.groups()[0].strip().split(",")
            if "LOOPBACK" in ifflags:
                if_class = InterfaceClass.LOOPBACK
            elif "POINTOPOINT" in ifflags:
                if_class = InterfaceClass.TUNNEL
            else:
                if_class = InterfaceClass.WIRED
    
    return if_class

def get_interface_names_of_class(ifcls_filter: InterfaceClass) -> List[str]:
    """
        Gets a list of interface names of a given :class:`InterfaceClass`.

        :returns: List of filtered interface names.
    """
    
    iface_list = []

    for ifname, ifcls in get_interface_class_table().items():
        if ifcls == ifcls_filter:
            iface_list.append(ifname)

    return iface_list

def is_ipv6_address(candidate: str) -> bool:
    """
        Checks to see if ``candidate`` is an IPv6 address represented as 16 raw bytes.

        :param candidate: A string that is to be checked.

        :returns: A boolean indicating if an IP address is an IPv6 address
    """
    is_ipv6 = False
    if len(candidate) == 16:
        is_ipv6 = True

    return is_ipv6
