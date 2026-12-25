"""Synthetic SSH keys of the hardware type, for tests: no key was made on a device.

A security key signs the message with the flags it saw, a touch or a PIN, and a counter.
This makes the same signature in software, with Ed25519 from RFC 8032, so tests can sign an
item made a moment ago, with any flags. It is also why the type and the flags prove nothing
by themselves: a key counts once a reviewer confirms it was made on a device. Slow, and not
safe for a real key.

As a program it stands in for ssh-keygen -Y sign: SYNTHETIC_FLAGS sets the flags, and the
file after -f holds the key's name.
"""
import base64
import hashlib
import os
import struct
import sys

NAMESPACE = "queue-answer@ai-hive"
TOUCH, PIN = 0x01, 0x05
P = 2 ** 255 - 19
L = 2 ** 252 + 27742317777372353535851937790883648493
D = -121665 * pow(121666, P - 2, P) % P
KIND = b"sk-ssh-ed25519@openssh.com"
APPLICATION = b"ssh:"


def _add(p, q):
    a, b = (p[1] - p[0]) * (q[1] - q[0]) % P, (p[1] + p[0]) * (q[1] + q[0]) % P
    c, d = 2 * p[3] * q[3] * D % P, 2 * p[2] * q[2] % P
    e, f, g, h = b - a, d - c, d + c, b + a
    return e * f % P, g * h % P, f * g % P, e * h % P


def _mul(s, p):
    q = (0, 1, 1, 0)
    while s:
        if s & 1:
            q = _add(q, p)
        p, s = _add(p, p), s >> 1
    return q


def _base():
    y = 4 * pow(5, P - 2, P) % P
    x2 = (y * y - 1) * pow(D * y * y + 1, P - 2, P) % P
    x = pow(x2, (P + 3) // 8, P)
    if (x * x - x2) % P:
        x = x * pow(2, (P - 1) // 4, P) % P
    x = P - x if x & 1 else x
    return x, y, 1, x * y % P


B = _base()


def _point(p):
    z = pow(p[2], P - 2, P)
    return (p[1] * z % P | (p[0] * z % P & 1) << 255).to_bytes(32, "little")


def _number(data):
    return int.from_bytes(hashlib.sha512(data).digest(), "little") % L


def _secret(seed):
    h = hashlib.sha512(seed).digest()
    return int.from_bytes(h[:32], "little") & (1 << 254) - 8 | 1 << 254, h[32:]


def _sign(seed, data):
    a, prefix = _secret(seed)
    r = _number(prefix + data)
    point = _point(_mul(r, B))
    return point + ((r + _number(point + _point(_mul(a, B)) + data) * a) % L).to_bytes(32, "little")


def _string(data):
    return struct.pack(">I", len(data)) + data


def seed(name):
    return hashlib.sha256(name.encode()).digest()


def public(name):
    return _string(KIND) + _string(_point(_mul(_secret(seed(name))[0], B))) + _string(APPLICATION)


def line(who, name, namespaces=NAMESPACE):
    """An approvers file's line that lets who sign with the key called name."""
    return f'{who} namespaces="{namespaces}" {KIND.decode()} {base64.b64encode(public(name)).decode()}\n'


def signature(name, message, flags=TOUCH, namespace=NAMESPACE):
    """message signed by the key called name, as ssh-keygen -Y sign writes it."""
    space, reserved, algorithm = _string(namespace.encode()), _string(b""), _string(b"sha512")
    signed = b"SSHSIG" + space + reserved + algorithm + _string(hashlib.sha512(message).digest())
    seen = bytes([flags]) + struct.pack(">I", 7)
    raw = _sign(seed(name), hashlib.sha256(APPLICATION).digest() + seen + hashlib.sha256(signed).digest())
    blob = (b"SSHSIG" + struct.pack(">I", 1) + _string(public(name)) + space + reserved + algorithm
            + _string(_string(KIND) + _string(raw) + seen))
    body = base64.b64encode(blob).decode()
    return "\n".join(["-----BEGIN SSH SIGNATURE-----", *(body[i:i + 70] for i in range(0, len(body), 70)),
                      "-----END SSH SIGNATURE-----", ""])


def signer(name, flags=TOUCH, **kw):
    """What Engine.answer_item takes as sign."""
    return lambda message: signature(name, message, flags, **kw)


if __name__ == "__main__":
    with open(sys.argv[sys.argv.index("-f") + 1]) as f:
        name = f.read().strip()
    sys.stdout.write(signature(name, sys.stdin.buffer.read(), int(os.environ.get("SYNTHETIC_FLAGS", TOUCH)),
                               sys.argv[sys.argv.index("-n") + 1]))
