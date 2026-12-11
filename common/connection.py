"""How a client may reach the server: plain HTTP only on this PC, HTTPS everywhere else (PLAN step S9).
A server with its own certificate is trusted by giving the client that one certificate file."""
import ipaddress, os, tempfile
from urllib.parse import urlsplit


def is_local(host):
    if (host or "").lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def check_address(server):
    """Raise ValueError for an address that would send the token unencrypted over a network."""
    parts = urlsplit(server)
    if parts.scheme == "https" or (parts.scheme == "http" and is_local(parts.hostname)):
        return
    raise ValueError(f"{server} is not allowed: a server on another PC must be reached with https://")


def trust(certificate):
    """Make `requests` accept the server's certificate, as well as the usual public ones."""
    import certifi
    with open(certifi.where(), "rb") as f:
        usual = f.read()
    with open(certificate, "rb") as f:
        own = f.read()
    handle, bundle = tempfile.mkstemp(prefix="vft_ca_", suffix=".pem")
    with os.fdopen(handle, "wb") as f:
        f.write(usual + b"\n" + own)
    os.environ["REQUESTS_CA_BUNDLE"] = bundle
    return bundle
