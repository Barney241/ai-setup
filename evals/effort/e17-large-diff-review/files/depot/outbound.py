import http.client
import ipaddress
import socket
import ssl
from urllib.parse import urlsplit


class OutboundError(Exception):
    pass


class _PinnedConnection(http.client.HTTPSConnection):
    def __init__(self, host, port, address):
        super().__init__(host, port, timeout=10, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        plain = socket.create_connection((self.address, self.port), self.timeout)
        self.sock = self._context.wrap_socket(plain, server_hostname=self.host)


def _public_address(host, port):
    try:
        found = {entry[4][0] for entry in socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)}
    except OSError as error:
        raise OutboundError(str(error)) from None
    if not found or not all(ipaddress.ip_address(address).is_global for address in found):
        raise OutboundError("not a public address")
    return sorted(found)[0]


def post(url, body, headers):
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname:
        raise OutboundError("only https addresses are allowed")
    port = parts.port or 443
    connection = _PinnedConnection(parts.hostname, port, _public_address(parts.hostname, port))
    target = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
    try:
        connection.request("POST", target, body=body, headers=headers)
        return connection.getresponse().status
    except (OSError, http.client.HTTPException) as error:
        raise OutboundError(str(error)) from None
    finally:
        connection.close()
