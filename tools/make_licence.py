"""Make an offline ProjectIQ licence key (owner licence, gifts, refunds handled by hand).

Needs the private signing key from your setup kit — keep that file secret and never publish it.

  python tools/make_licence.py --key projectiq_signing_private_key.txt --name "Your Name" --plan owner
  python tools/make_licence.py --key … --name "A Customer" --plan pro --days 365
"""
import argparse
import base64
import json
import time

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey


def make(private_b64: str, name: str, plan: str = "owner", days: int | None = None) -> str:
    raw = base64.b64decode(private_b64.strip())
    if len(raw) == 32:
        k = Ed25519PrivateKey.from_private_bytes(raw)
    else:  # the PKCS8 form used by the licence service
        from cryptography.hazmat.primitives.serialization import load_der_private_key
        k = load_der_private_key(raw, password=None)
    payload = {"plan": plan, "name": name, "iat": int(time.time())}
    if days:
        payload["exp"] = int(time.time() + days * 86400)
    body = json.dumps(payload).encode()
    b64 = lambda b: base64.urlsafe_b64encode(b).decode().rstrip("=")  # noqa: E731
    return "PIQ-" + b64(body) + "." + b64(k.sign(body))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", required=True, help="file with the private signing key")
    ap.add_argument("--name", required=True)
    ap.add_argument("--plan", default="owner", choices=["owner", "pro"])
    ap.add_argument("--days", type=int, default=None, help="leave out for no expiry")
    a = ap.parse_args()
    print(make(open(a.key).read(), a.name, a.plan, a.days))
