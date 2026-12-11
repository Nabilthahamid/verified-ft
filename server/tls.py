"""The certificate for sharing the server with other PCs. It is self-signed: users get the certificate file from the
operator and give it to their client. The private key stays in the server's data folder."""
import datetime, ipaddress, os, socket

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID


def my_addresses():
    """This PC's name and network addresses."""
    name = socket.gethostname()
    try:
        found = socket.gethostbyname_ex(name)[2]
    except OSError:
        found = []
    return [a for a in found if not a.startswith("127.")], name


def _alternative(name):
    try:
        return x509.IPAddress(ipaddress.ip_address(name))
    except ValueError:
        return x509.DNSName(name)


def _covers(path, names):
    with open(path, "rb") as f:
        cert = x509.load_pem_x509_certificate(f.read())
    have = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
    return all(_alternative(n) in list(have) for n in names) and cert.not_valid_after_utc > datetime.datetime.now(datetime.timezone.utc)


def certificate(folder, names):
    """(certificate file, key file, made new). Reused while it covers `names`."""
    os.makedirs(folder, exist_ok=True)
    crt, key_file = os.path.join(folder, "server.crt"), os.path.join(folder, "server.key")
    names = list(dict.fromkeys([*names, "localhost", "127.0.0.1"]))
    if os.path.exists(crt) and os.path.exists(key_file) and _covers(crt, names):
        return crt, key_file, False
    key = ec.generate_private_key(ec.SECP256R1())
    who = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Verified FT server")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(who).issuer_name(who).public_key(key.public_key())
            .serial_number(x509.random_serial_number())
            .not_valid_before(now - datetime.timedelta(days=1)).not_valid_after(now + datetime.timedelta(days=365))
            .add_extension(x509.SubjectAlternativeName([_alternative(n) for n in names]), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)       # it cannot sign others
            .add_extension(x509.KeyUsage(True, False, False, False, False, False, False, False, False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
            .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(key.public_key()), critical=False)
            .sign(key, hashes.SHA256()))
    with open(key_file, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()))
    with open(crt, "wb") as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    return crt, key_file, True


def fingerprint(crt):
    with open(crt, "rb") as f:
        digest = x509.load_pem_x509_certificate(f.read()).fingerprint(hashes.SHA256())
    return ":".join(f"{b:02X}" for b in digest)
