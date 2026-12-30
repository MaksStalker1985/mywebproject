"""DFLICENSE1 encoding compatible with DiskForge 2.2.4 C++ verification."""
import base64
import hashlib
import hmac
import os
from pathlib import Path
import re
import stat

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured


def load_signing_key():
    value = getattr(settings, "DISKFORGE_LICENSE_PRIVATE_KEY", "")
    expected = getattr(settings, "DISKFORGE_LICENSE_PUBLIC_KEY_HEX", "")
    if not value or not re.fullmatch(r"[0-9a-f]{64}", expected):
        raise ImproperlyConfigured("Configure the private-key path and the existing publisher public-key hex.")
    path = Path(value)
    if not path.is_absolute():
        raise ImproperlyConfigured("The DiskForge private-key path must be absolute.")
    path = path.resolve()
    for name in ("MEDIA_ROOT", "STATIC_ROOT"):
        public = getattr(settings, name, "")
        if public and path.is_relative_to(Path(public).resolve()):
            raise ImproperlyConfigured("The signing key must be outside MEDIA_ROOT and STATIC_ROOT.")
    metadata = path.stat()
    if not stat.S_ISREG(metadata.st_mode) or metadata.st_size > 32768:
        raise ImproperlyConfigured("Invalid signing-key file.")
    if os.name != "nt" and metadata.st_mode & 0o027:
        raise ImproperlyConfigured("The private key may not be group-writable or accessible to other users.")
    password = getattr(settings, "DISKFORGE_LICENSE_PRIVATE_KEY_PASSWORD", None)
    if isinstance(password, str):
        password = password.encode("utf-8")
    key = serialization.load_pem_private_key(path.read_bytes(), password=password)
    if not isinstance(key, Ed25519PrivateKey):
        raise ImproperlyConfigured("DiskForge requires the existing Ed25519 publisher key.")
    actual = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw).hex()
    if not hmac.compare_digest(actual, expected):
        raise ImproperlyConfigured("The signing key does not match DiskForge's configured publisher public key.")
    return key


def signed_fields(order, license_id):
    encode = lambda value: base64.b64encode(value.encode("utf-8")).decode("ascii")
    fields = {
        "product": "DiskForge-Commercial", "id": str(license_id), "customer": encode(order.customer),
        "edition": order.edition, "machine": order.machine_id if order.edition == "personal" else "any",
        "features": ",".join(order.features), "updates_until": "lifetime" if order.lifetime_upgrades else order.updates_until.isoformat(),
        "version_major": "any" if order.lifetime_upgrades else "2", "email": order.email,
        "customer_kind": order.customer_kind, "company": encode(order.company),
    }
    if order.expires_on is not None:
        fields["expires_on"] = order.expires_on.isoformat()
    if order.edition == "corporate":
        computers = order.corporate_machines.splitlines()
        fields["machine"] = ",".join(computers)
        fields["seats"] = str(len(computers))
    return fields


def sign_order(order, license_id):
    fields = signed_fields(order, license_id)
    payload = "".join(f"{name}={value}\n" for name, value in fields.items()).encode("utf-8")
    signature = load_signing_key().sign(payload)
    wire = b"DFLICENSE1\n" + base64.b64encode(payload) + b"\n" + base64.b64encode(signature) + b"\n"
    return wire.decode("ascii"), hashlib.sha256(wire).hexdigest(), fields


def activation_code(license_text):
    return "DF2-" + base64.urlsafe_b64encode(license_text.encode("ascii")).decode("ascii").rstrip("=")
