import base64
import secrets

from django.core.management.base import BaseCommand

# NIST P-256 (secp256r1) curve parameters for zero-dependency key generation
_P = 0xFFFFFFFF00000001000000000000000000000000FFFFFFFFFFFFFFFFFFFFFFFF
_A = _P - 3
_N = 0xFFFFFFFF00000000FFFFFFFFFFFFFFFFBCE6FAADA7179E84F3B9CAC2FC632551
_GX = 0x6B17D1F2E12C4247F8BCE6E563A440F277037D812DEB33A0F4A13945D898C296
_GY = 0x4FE342E2FE1A7F9B8EE7EB4A7C0F9E162BCE33576B315ECECBB6406837BF51F5


def _ec_add(p1, p2):
    if p1 is None:
        return p2
    if p2 is None:
        return p1
    x1, y1 = p1
    x2, y2 = p2
    if x1 == x2 and (y1 + y2) % _P == 0:
        return None
    if x1 == x2:
        lam = (3 * x1 * x1 + _A) * pow(2 * y1, _P - 2, _P) % _P
    else:
        lam = (y2 - y1) * pow(x2 - x1, _P - 2, _P) % _P
    x3 = (lam * lam - x1 - x2) % _P
    y3 = (lam * (x1 - x3) - y1) % _P
    return (x3, y3)


def _ec_mul(k, point):
    result = None
    addend = point
    while k:
        if k & 1:
            result = _ec_add(result, addend)
        addend = _ec_add(addend, addend)
        k >>= 1
    return result


def generate_p256_vapid_pair() -> tuple[str, str]:
    """Generate a standards-compliant W3C Web Push VAPID ECDSA P-256 keypair with zero external deps."""
    d = 1 + secrets.randbelow(_N - 1)
    x, y = _ec_mul(d, (_GX, _GY))
    raw_public = b"\x04" + x.to_bytes(32, "big") + y.to_bytes(32, "big")
    raw_private = d.to_bytes(32, "big")
    pub_b64 = base64.urlsafe_b64encode(raw_public).rstrip(b"=").decode("ascii")
    priv_b64 = base64.urlsafe_b64encode(raw_private).rstrip(b"=").decode("ascii")
    return pub_b64, priv_b64


class Command(BaseCommand):
    help = (
        "Generate a self-hosted ECDSA P-256 VAPID keypair locally for W3C Web Push "
        "(zero third-party push services or external libraries required)."
    )

    def handle(self, *args, **options):
        pub_b64, priv_b64 = generate_p256_vapid_pair()
        self.stdout.write(self.style.SUCCESS("Generated self-hosted VAPID keypair (W3C Web Push):"))
        self.stdout.write(f"VAPID_PUBLIC_KEY={pub_b64}")
        self.stdout.write(f"VAPID_PRIVATE_KEY={priv_b64}")
        self.stdout.write("VAPID_CLAIMS_EMAIL=mailto:admin@hostelflow.app")
