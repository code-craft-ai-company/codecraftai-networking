"""
    .. module:: unicast
        :platform: Darwin, Linux, Unix, Windows
        :synopsis: Contains helper functions for working with unicast sockets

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


# The default bind address of a unicast socket per address family when the caller does not pass
# 'bind_addr'.  IPv4 keeps its historical wildcard default.  IPv6 defaults to the loopback address so the
# socket is not exposed on every interface unless the caller asks for it explicitly (pass
# ``bind_addr="::"`` to opt out, or pass the local address to send from).
DEFAULT_UNICAST_BIND_ADDRESS = {
    socket.AF_INET: "0.0.0.0",
    socket.AF_INET6: "::1",
}


def create_unicast_socket(target_addr: str, port: int, family: socket.AddressFamily = socket.AF_INET,
    ttl: Optional[int] = None, loop: Optional[int] = None, timeout: Optional[float] = None, apple_p2p: bool = False,
    *, bind_addr: Optional[str] = None) -> socket.socket:
    """
        Create a socket for sending unicast packets to the specified target IP address.

        :param target_addr: The unicast network address the socket will be used to communicate with.  It
                            documents the intended peer; the socket is not connected to it and it does not
                            select the bind address.
        :param port: The port to bind the socket with.
        :param family: The internet address family for the socket, either ``socket.AF_INET`` or ``socket.AF_INET6``
        :param ttl: The time to live that will be attached to the packets sent by this socket.
            0 = same host
            1 = same subnet
            32 = same site
            64 = same region
            128 = same continent
            255 = unrestricted scope
        :param loop: Parameter retained for API compatibility.  It is ignored
            as loopback handling is only relevant to multicast sockets.
        :param timeout: The socket timeout to assign to the socket
        :param apple_p2p: A boolean value indicating if the socket option for Apple Peer-2-Peer should be set.
        :param bind_addr: The local address to bind the socket to.  When omitted, an IPv4 socket binds
                          ``0.0.0.0`` (all addresses) and an IPv6 socket binds the loopback address ``::1``;
                          pass ``"::"`` explicitly, or the local IPv6 address to send from, to reach a
                          non-loopback IPv6 peer.

        :returns: A socket configured for unicast communication.
    """

    sock = None

    if family == socket.AF_INET:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    elif family == socket.AF_INET6:
        sock = socket.socket(socket.AF_INET6, socket.SOCK_DGRAM)
    else:
        raise RuntimeError("Socket family not supported. family=%r" % family) from None

    if bind_addr is None:
        bind_addr = DEFAULT_UNICAST_BIND_ADDRESS[family]

    # Close the socket if any of the setup below fails so it is not leaked.
    setup_complete = False
    try:
        _configure_unicast_socket(sock, port, bind_addr=bind_addr, family=family, ttl=ttl, timeout=timeout,
                                  apple_p2p=apple_p2p)
        setup_complete = True
    finally:
        if not setup_complete:
            sock.close()

    return sock

def _configure_unicast_socket(sock: socket.socket, port: int, *, bind_addr: str, family: socket.AddressFamily,
    ttl: Optional[int], timeout: Optional[float], apple_p2p: bool):
    """
        Applies the socket options and bind of :func:`create_unicast_socket`.

        :param sock: The socket to configure.
        :param port: The port to bind the socket with.
        :param bind_addr: The local address to bind the socket to.
        :param family: The internet address family of the socket.
        :param ttl: The unicast time to live, or None to leave the system default.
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

    # NOTE: Unicast sockets do not require the multicast specific
    #       IP_MULTICAST_IF option.  We simply bind the socket to
    #       the requested address.

    if ttl is not None:
        if family == socket.AF_INET:
            ttl = struct.pack('B', ttl)
            sock.setsockopt(socket.IPPROTO_IP, socket.IP_TTL, ttl)
        else:
            sock.setsockopt(IPPROTO_IPV6, socket.IPV6_UNICAST_HOPS, ttl)

    # The 'loop' option is specific to multicast sockets.  It does not apply to
    # unicast sockets, so it is ignored if provided.

    if apple_p2p:
        sock.setsockopt(socket.SOL_SOCKET, SO_RECV_ANYIF, 1)

    if timeout is not None:
        sock.settimeout(timeout)

    sock.bind((bind_addr, port))

    # We also need to tell the Kernel to bind the INBOUND traffic destined for the multi-cast
    # group to the address for this interface, so we receive responses
    #member_in = socket.inet_aton(multicast_addr) + socket.inet_aton(bind_addr)
    #sock.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, member_in)

    return

