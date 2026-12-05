"""
    .. module:: multicast
        :platform: Darwin, Linux, Unix, Windows
        :synopsis: Contains helper functions for working with multicast sockets

    .. moduleauthor:: Myron Walker <myron.walker@gmail.com>
"""

__author__ = "Myron Walker"
__copyright__ = "Copyright 2025, Code Craft AI LLC"
__credits__ = []


from typing import Optional

import errno
import socket
import struct

from ccai.networking.constants import IPPROTO_IPV6, SO_RECV_ANYIF
from ccai.networking.interfaces import get_ipv4_address
from ccai.networking.interfaces import get_ipv6_address


# The default bind address of a multicast listener per address family when the caller does not pass
# 'bind_addr'.  IPv4 keeps its historical wildcard default.  IPv6 defaults to the loopback address so a
# listener is not exposed on every interface unless the caller asks for it explicitly (pass
# ``bind_addr="::"`` to opt out and listen on all interfaces).
DEFAULT_LISTENER_BIND_ADDRESS = {
    socket.AF_INET: "0.0.0.0",
    socket.AF_INET6: "::1",
}


def create_multicast_listener_socket(multicast_addr: str, port: int, *, bind_addr: Optional[str] = None, family: socket.AddressFamily = socket.AF_INET,
    ttl: Optional[int] = None, loop: Optional[int] = None, timeout: Optional[float] = None, apple_p2p: bool = False) -> socket.socket:
    """
        Create a socket for listening for multicast packets sent to the specified group on the specified interface
        and with the specified settings.

        :param multicast_addr: The multicast group address the socket will be used to communicate with.
        :param bind_addr: The address to bind the multicast socket to.  When omitted, an IPv4 socket binds
                          ``0.0.0.0`` (all addresses) and an IPv6 socket binds the loopback address ``::1``;
                          pass ``"::"`` explicitly to listen on all IPv6 addresses.
        :param port: The port to bind the socket with.
        :param family: The internet address family for the socket, either ``socket.AF_INET`` or ``socket.AF_INET6``
        :param ttl: The time to live that will be attached to the packets sent by this socket.
            0 = same host
            1 = same subnet
            32 = same site
            64 = same region
            128 = same continent
            255 = unrestricted scope
        :param loop: Boolean value indicating if the loopback address should be included for traffic.
        :param timeout: The socket timeout to assign to the socket
        :param apple_p2p: A boolean value indicating if the socket option for Apple Peer-2-Peer should be set.

        :returns: A socket configured for multicast listening.
    """

    sock = None

    if family == socket.AF_INET:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    elif family == socket.AF_INET6:
        sock = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    else:
        raise RuntimeError("Socket family not supported. family=%r" % family) from None

    if bind_addr is None:
        bind_addr = DEFAULT_LISTENER_BIND_ADDRESS[family]

    # Close the socket if any of the setup below fails so it is not leaked.
    setup_complete = False
    try:
        _configure_multicast_listener_socket(sock, multicast_addr, port, bind_addr=bind_addr, family=family,
                                             ttl=ttl, loop=loop, timeout=timeout, apple_p2p=apple_p2p)
        setup_complete = True
    finally:
        if not setup_complete:
            sock.close()

    return sock

def _configure_multicast_listener_socket(sock: socket.socket, multicast_addr: str, port: int, *, bind_addr: str,
    family: socket.AddressFamily, ttl: Optional[int], loop: Optional[int], timeout: Optional[float], apple_p2p: bool):
    """
        Applies the socket options, group membership and bind of :func:`create_multicast_listener_socket`.

        :param sock: The socket to configure.
        :param multicast_addr: The multicast group address to join.
        :param port: The port to bind the socket with.
        :param bind_addr: The address to bind the socket to.
        :param family: The internet address family of the socket.
        :param ttl: The multicast time to live, or None to leave the system default.
        :param loop: The multicast loopback setting, or None to leave the system default.
        :param timeout: The socket timeout, or None to leave the socket blocking.
        :param apple_p2p: Indicates if the socket option for Apple Peer-2-Peer should be set.
    """

    # We need to set SO_REUSEADDR to allow the re-use of addresses by multiple processes.  This allows
    # more than one application to listen on multi-cast port addresses that are designated for specific
    # protocols.
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

    # SO_REUSEADDR should be equivalent to SO_REUSEPORT for multicast UDP sockets
    # (p 731, "TCP/IP Illustrated, Volume 2").  Some BSD-derived systems require
    # SO_REUSEPORT to be specified explicitly.  Also, not all versions of Python
    # have SO_REUSEPORT available.
    # Catch OSError for when an OS is encountered that does not support SO_REUSEPORT support.
    if hasattr(socket, "SO_REUSEPORT"):
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except OSError as os_err:
            if not os_err.errno == errno.ENOPROTOOPT:
                err_msg = "Error attempting to set socket option 'SO_REUSEPORT'. errno=%d" % os_err.errno
                raise RuntimeError(err_msg) from os_err

    if ttl is not None:
        if family == socket.AF_INET:
            ttl = struct.pack('B', ttl)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, ttl)
        else:
            sock.setsockopt(IPPROTO_IPV6, socket.IPV6_MULTICAST_HOPS, ttl)

    if loop is not None:
        if family == socket.AF_INET:
            loop = struct.pack(b'b', loop)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, loop)
        else:
            sock.setsockopt(IPPROTO_IPV6, socket.IPV6_MULTICAST_LOOP, loop)

    if apple_p2p:
        sock.setsockopt(socket.SOL_SOCKET, SO_RECV_ANYIF, 1)

    if timeout is not None:
        sock.settimeout(timeout)

    # We also need to tell the Kernel to bind the INBOUND traffic destined for the multi-cast
    # group to the address for this interface, so we receive responses
    if family == socket.AF_INET:
        member_in = socket.inet_aton(multicast_addr) + socket.inet_aton(bind_addr)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, member_in)
    else:
        mreq = socket.inet_pton(socket.AF_INET6, multicast_addr) + struct.pack('@I', 0)
        sock.setsockopt(IPPROTO_IPV6, socket.IPV6_JOIN_GROUP, mreq)

    sock.bind((bind_addr, port))

    return

def create_multicast_listener_socket_for_iface(ifname: str, multicast_addr: str, port: int, family: socket.AddressFamily = socket.AF_INET,
    ttl: Optional[int] = None, loop: Optional[int] = None, timeout: Optional[float] = None, apple_p2p: bool = False) -> socket.socket:
    """
        Create a socket for listening for multicast packets sent to the specified group on the specified interface
        and with the specified settings.

        :param ifname: The name if the interface to create the socket for.
        :param multicast_addr: The multicast group address the socket will be used to communicate with.
        :param port: The port to bind the socket with.
        :param family: The internet address family for the socket, either ``socket.AF_INET`` or ``socket.AF_INET6``
        :param ttl: The time to live that will be attached to the packets sent by this socket.
            0 = same host
            1 = same subnet
            32 = same site
            64 = same region
            128 = same continent
            255 = unrestricted scope
        :param loop: Boolean value indicating if the loopback address should be included for traffic.
        :param timeout: The socket timeout to assign to the socket
        :param apple_p2p: A boolean value indicating if the socket option for Apple Peer-2-Peer should be set.

        :returns: A socket configured for multicast listening.
    """

    bind_addr = None
    sock = None

    if family == socket.AF_INET:
        bind_addr = get_ipv4_address(ifname)
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    elif family == socket.AF_INET6:
        bind_addr = get_ipv6_address(ifname)
        sock = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
    else:
        raise RuntimeError("Socket family not supported. family=%r" % family) from None

    # Close the socket if any of the setup below fails so it is not leaked.
    setup_complete = False
    try:
        _configure_multicast_listener_socket_for_iface(sock, ifname, multicast_addr, bind_addr=bind_addr,
                                                       family=family, ttl=ttl, loop=loop, timeout=timeout,
                                                       apple_p2p=apple_p2p)
        setup_complete = True
    finally:
        if not setup_complete:
            sock.close()

    return sock

def _configure_multicast_listener_socket_for_iface(sock: socket.socket, ifname: str, multicast_addr: str, *,
    bind_addr: Optional[str], family: socket.AddressFamily, ttl: Optional[int], loop: Optional[int],
    timeout: Optional[float], apple_p2p: bool):
    """
        Applies the socket options and group membership of :func:`create_multicast_listener_socket_for_iface`.

        :param sock: The socket to configure.
        :param ifname: The name of the interface the socket is for.
        :param multicast_addr: The multicast group address to join.
        :param bind_addr: The IPv4 address of the interface (used for IPv4 sockets only).
        :param family: The internet address family of the socket.
        :param ttl: The multicast time to live, or None to leave the system default.
        :param loop: The multicast loopback setting, or None to leave the system default.
        :param timeout: The socket timeout, or None to leave the socket blocking.
        :param apple_p2p: Indicates if the socket option for Apple Peer-2-Peer should be set.
    """

    # We need to set SO_REUSEADDR to allow the re-use of addresses by multiple processes.  This allows
    # more than one application to listen on multi-cast port addresses that are designated for specific
    # protocols.
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)

    # SO_REUSEADDR should be equivalent to SO_REUSEPORT for multicast UDP sockets
    # (p 731, "TCP/IP Illustrated, Volume 2").  Some BSD-derived systems require
    # SO_REUSEPORT to be specified explicitly.  Also, not all versions of Python
    # have SO_REUSEPORT available.
    # Catch OSError for when an OS is encountered that does not support SO_REUSEPORT support.
    if hasattr(socket, "SO_REUSEPORT"):
        try:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEPORT, 1)
        except OSError as os_err:
            if not os_err.errno == errno.ENOPROTOOPT:
                err_msg = "Error attempting to set socket option 'SO_REUSEPORT'. errno=%d" % os_err.errno
                raise RuntimeError(err_msg) from os_err

    # Set the IP protocol level socket opition IP_MULTICAST_IF which is used to bind
    # the socket to the address of a specific interface for OUTBOUND multi-cast traffic.
    # IPv4 names the interface by its address, IPv6 names it by its interface index.
    if family == socket.AF_INET:
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(bind_addr))
    else:
        iface_index = socket.if_nametoindex(ifname)
        sock.setsockopt(IPPROTO_IPV6, socket.IPV6_MULTICAST_IF, struct.pack('@I', iface_index))

    if ttl is not None:
        if family == socket.AF_INET:
            ttl = struct.pack('B', ttl)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, ttl)
        else:
            sock.setsockopt(IPPROTO_IPV6, socket.IPV6_MULTICAST_HOPS, ttl)

    if loop is not None:
        if family == socket.AF_INET:
            loop = struct.pack(b'b', loop)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, loop)
        else:
            sock.setsockopt(IPPROTO_IPV6, socket.IPV6_MULTICAST_LOOP, loop)

    if apple_p2p:
        sock.setsockopt(socket.SOL_SOCKET, SO_RECV_ANYIF, 1)

    if timeout is not None:
        sock.settimeout(timeout)

    #sock.bind((bind_addr, port))

    # We also need to tell the Kernel to bind the INBOUND traffic destined for the multi-cast
    # group to the address for this interface, so we receive responses
    if family == socket.AF_INET:
        member_in = socket.inet_aton(multicast_addr) + socket.inet_aton(bind_addr)
        sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, member_in)
    else:
        iface_index = socket.if_nametoindex(ifname)
        mreq = socket.inet_pton(socket.AF_INET6, multicast_addr) + struct.pack('@I', iface_index)
        sock.setsockopt(IPPROTO_IPV6, socket.IPV6_JOIN_GROUP, mreq)

    return
