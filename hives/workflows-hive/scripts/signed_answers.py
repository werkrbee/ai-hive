#!/usr/bin/env python3
"""Sign and verify a person's answer to a team, quality or drift item, with an SSH key.

A use whose approval says "identity": "verified" takes only an answer that a person proved
they gave: signed with a hardware security key that reports a touch, or a PIN or biometric.
review_queue.py signs it at the person's terminal, and the gates (agents-hive's team.py,
quality.py and trust_eval.py) verify the signature again each time the use is checked. The
design is agents-hive's design/approvers.md, "How identity is verified".

What is signed is canonical JSON holding the item's ID, the decision, who answers and the
digest of the reason, in the namespace queue-answer@ai-hive. The item's ID is a digest of
everything it presents, so a signature can't be moved to another request.

ssh-keygen says a hardware key's signature is good whether or not the key was touched, so
this reads the flags that are part of what the key signed. It verifies with the ssh-keygen
on PATH, with no key attached. Signing may need another one: Apple's can't use a security
key by itself, and Homebrew's OpenSSH can.

The approvers' public keys are in agents-hive's approvers file, in OpenSSH's allowed-signers
format, one key to a line, with no comments:

  usr_7f3a namespaces="queue-answer@ai-hive" sk-ssh-ed25519@openssh.com AAAA...

Standard library only, and ssh-keygen (OpenSSH 8.2 or later).

Usage:
  python3 scripts/signed_answers.py [FILE]    # check an approvers file
"""
import base64
import binascii
import hashlib
import importlib.util
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

HIVES = Path(__file__).resolve().parents[2]
KEYS_FILE = HIVES / "agents-hive" / "approvers"
NAMESPACE = "queue-answer@ai-hive"
NAMESPACES = (NAMESPACE, "quality-result@ai-hive")  # the second is for an evaluator's results
HARDWARE = ("sk-ssh-ed25519@openssh.com", "sk-ecdsa-sha2-nistp256@openssh.com")
KEY_TYPES = HARDWARE + ("ssh-ed25519", "ecdsa-sha2-nistp256", "ecdsa-sha2-nistp384", "ecdsa-sha2-nistp521", "ssh-rsa")
TOUCHED, PERSON = 0x01, 0x04  # the authenticator's flags: someone was present; a PIN or biometric matched
KEY_LINE = re.compile(r'(\S+) namespaces="([^"\s]+)" (\S+) (\S+)')
BEGIN, END = "-----BEGIN SSH SIGNATURE-----", "-----END SSH SIGNATURE-----"
TIMEOUT = 30  # seconds for ssh-keygen to verify; signing waits for the person
LIMIT = ("a signature shows that a key in agents-hive's approvers file signed the answer. It doesn't show that the "
         "right key is in it, that the key is in hardware, or that this check ran unmodified, so it is as strong as "
         "the control over who can change this checkout")


def _load(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


check_audit = _load(HIVES / "knowledge-hive" / "scripts" / "check_audit.py", "check_audit")


class SignatureError(Exception):
    """Why an answer isn't shown to be its approver's, as a clause that says so."""


def message(item_id, decision, by, reason=None):
    """What an answer's signature covers, as bytes."""
    try:
        return check_audit.canonical({"item": item_id, "decision": decision, "by": by,
                                      "reason": None if reason is None else check_audit.digest(reason)})
    except UnicodeEncodeError:
        raise SignatureError("it has text that can't be written as UTF-8") from None


# SSH's wire format: a string is its length, as four bytes, then its bytes.

class Reader:
    def __init__(self, data):
        self.data = data

    def take(self, n):
        if len(self.data) < n:
            raise ValueError("it is cut short")
        out, self.data = self.data[:n], self.data[n:]
        return out

    def string(self):
        return self.take(struct.unpack(">I", self.take(4))[0])

    def end(self):
        if self.data:
            raise ValueError("it has more after its end")


def parsed(signature):
    """(the signature written out again, its public key's blob, its method) for an armored SSH
    signature. ssh-keygen is given what this wrote out, so both read the same one."""
    try:
        text = signature.strip()
        if not text.startswith(BEGIN) or not text.endswith(END):
            raise ValueError("it isn't one SSH signature")
        blob = base64.b64decode("".join(text[len(BEGIN):-len(END)].split()), validate=True)
        r = Reader(blob)
        if r.take(6) != b"SSHSIG" or struct.unpack(">I", r.take(4))[0] != 1:
            raise ValueError("it isn't a version 1 SSH signature")
        key, namespace, _reserved, _hash, sig = (r.string() for _ in range(5))
        r.end()
        if namespace != NAMESPACE.encode():
            raise ValueError(f"it wasn't made for {NAMESPACE}")
        method, kind = "ssh-key", Reader(key).string().decode("ascii")
        if kind in HARDWARE:
            s = Reader(sig)
            if s.string().decode("ascii") != kind:
                raise ValueError("its type isn't its key's")
            s.string()
            flags = s.take(1)[0]
            s.take(4)  # the key's counter
            s.end()
            if flags & TOUCHED:
                method = "ssh-sk-pin" if flags & PERSON else "ssh-sk-touch"
    except (AttributeError, ValueError, binascii.Error) as err:
        raise SignatureError(f"its signature can't be read: {err}") from None
    body = base64.b64encode(blob).decode()
    lines = [body[i:i + 70] for i in range(0, len(body), 70)]
    return "\n".join([BEGIN, *lines, END, ""]), key, method


def check_key(kind, blob):
    """Raise ValueError unless blob is one whole public key of type kind."""
    r = Reader(blob)
    if kind not in KEY_TYPES or r.string() != kind.encode():
        raise ValueError
    parts = []
    while r.data:
        parts.append(r.string())
    if kind in HARDWARE and not parts.pop():  # the application it was made for
        raise ValueError
    if "ecdsa" in kind:
        curve = "nistp" + kind.split("nistp")[1][:3]
        size = {"nistp256": 65, "nistp384": 97, "nistp521": 133}[curve]
        good = len(parts) == 2 and parts[0] == curve.encode() and len(parts[1]) == size
    elif kind == "ssh-rsa":
        good = len(parts) == 2 and all(parts)
    else:
        good = len(parts) == 1 and len(parts[0]) == 32
    if not good:
        raise ValueError


def fingerprint(key):
    """A public key blob's fingerprint, as ssh-keygen prints it."""
    return "SHA256:" + base64.b64encode(hashlib.sha256(key).digest()).decode().rstrip("=")


def read_keys(text):
    """([(actor ID, namespaces, key blob, line)], problems) for an approvers file's text."""
    keys, problems, owners = [], [], {}
    for n, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            continue
        found = KEY_LINE.fullmatch(line)
        if not found:
            problems.append(f"line {n}: must be an actor ID, namespaces=\"...\", a key type and a key, and nothing else: "
                            "no comment, which often holds a name, and no other option")
            continue
        who, namespaces, kind, key = found.group(1), found.group(2).split(","), found.group(3), found.group(4)
        if not check_audit.opaque(who):  # which refuses a wildcard too
            problems.append(f"line {n}: {who!r} isn't an opaque actor ID the audit log takes")
        if not set(namespaces) <= set(NAMESPACES):
            problems.append(f"line {n}: namespaces must be from {', '.join(NAMESPACES)}")
        try:
            blob = base64.b64decode(key, validate=True)
            check_key(kind, blob)
        except (ValueError, IndexError):  # binascii's error is a ValueError
            problems.append(f"line {n}: isn't a whole public key of a type this takes ({', '.join(KEY_TYPES)})")
            continue
        if owners.setdefault(blob, who) != who:
            problems.append(f"line {n}: {who}'s key is {owners[blob]}'s too, so it can't say which of them answered")
        keys.append((who, namespaces, blob, line))
    return keys, problems


def keys_of(by, path):
    """The lines of the approvers file at path that let by sign an answer, and their keys."""
    try:
        text = Path(path).read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        raise SignatureError(f"the approvers' keys can't be read ({Path(path).name})") from None
    keys, problems = read_keys(text)
    if problems:
        raise SignatureError(f"the approvers' keys fail their check ({Path(path).name}, {problems[0]})")
    mine = [(blob, line) for who, namespaces, blob, line in keys if who == by and NAMESPACE in namespaces]
    if not mine:
        raise SignatureError(f"no key is registered for {by} to answer with")
    return mine


def verify(msg, signature, by, path=KEYS_FILE):
    """{method, key, signature} once signature is shown to be by's, over msg, with a key the
    approvers file at path lists for them. Otherwise SignatureError, which says why."""
    text, key, method = parsed(signature)
    mine = keys_of(by, path)
    if key not in [blob for blob, _ in mine]:
        raise SignatureError(f"it is signed with a key that isn't registered for {by}")
    with tempfile.TemporaryDirectory() as tmp:
        allowed, sig = Path(tmp, "allowed"), Path(tmp, "sig")
        allowed.write_text("".join(line + "\n" for _, line in mine), encoding="utf-8")
        sig.write_text(text)
        try:
            done = subprocess.run(["ssh-keygen", "-Y", "verify", "-f", str(allowed), "-I", by, "-n", NAMESPACE,
                                   "-s", str(sig)], input=msg, capture_output=True, timeout=TIMEOUT)
        except (OSError, subprocess.TimeoutExpired) as err:
            raise SignatureError(f"its signature can't be checked: ssh-keygen didn't run ({type(err).__name__})") from None
    if done.returncode != 0:
        raise SignatureError("its signature doesn't match this answer")
    return {"method": method, "key": fingerprint(key), "signature": text}


def sign(msg, key, tool="ssh-keygen"):
    """msg signed with the key file key by tool, an ssh-keygen, which asks the person for a
    touch, a PIN or a passphrase at their terminal."""
    try:
        done = subprocess.run([str(tool), "-Y", "sign", "-n", NAMESPACE, "-f", str(key)], input=msg,
                              stdout=subprocess.PIPE)
    except OSError as err:
        raise SignatureError(f"{tool} didn't run ({err.strerror or type(err).__name__})") from None
    if done.returncode != 0 or not done.stdout:
        raise SignatureError(f"{tool} didn't sign it. Apple's ssh-keygen can't use a security key by itself; "
                             "--ssh-keygen names another, such as Homebrew's")
    return done.stdout.decode("ascii", "replace")


def refusal(approval, item, path=KEYS_FILE):
    """(why, more) when approval, a definition's or an item's {approvers, identity}, doesn't take
    item's answer: why is one of check_audit.WHY, and more says what its proof lacks. Or (None,
    None) when it does. The proof is checked from the signature itself each time, so removing a
    key from the approvers file stops what it approved from counting."""
    answer = item.get("answer") if isinstance(item.get("answer"), dict) else {}
    by = answer.get("by")
    why = check_audit.refusal(approval, by)
    if why != "not-verified":
        return why, None
    try:
        given = answer.get("verified")
        if not isinstance(given, dict):
            raise SignatureError("it isn't signed")
        found = verify(message(item.get("id"), answer.get("decision"), by, answer.get("reason")),
                       given.get("signature"), by, path)
        if found != given:
            raise SignatureError("what it says of its signature isn't what the signature shows")
    except SignatureError as err:
        return why, str(err)
    return (None, None) if check_audit.refusal(approval, by, found["method"]) is None else (why, weak(found["method"]))


def weak(method):
    """Why a good signature made by method doesn't show a person acted."""
    return ("its key is in a file or an agent, or wasn't touched, so any program running as that person could have "
            "signed it" if method == "ssh-key" else f"its approval doesn't take a signature made by {method}")


def on_curve(point):
    """Whether 32 bytes are a point on Ed25519's curve, as RFC 8032 (5.1.3) decodes one."""
    p = 2 ** 255 - 19
    y = int.from_bytes(point, "little")
    y, odd = y & (1 << 255) - 1, y >> 255
    if y >= p:
        return False
    d = -121665 * pow(121666, p - 2, p)
    x2 = (y * y - 1) * pow(d * y * y + 1, p - 2, p) % p
    return not odd if x2 == 0 else pow(x2, (p - 1) // 2, p) == 1


def works(line):
    """Whether the key on an approvers file's line can be one, where check_key sees only that
    it is whole. ssh-keygen says so of an RSA or ECDSA key, whose point it checks. It reads an
    Ed25519 key without checking its point, so on_curve does."""
    kind, key = line.split()[-2:]
    if "ed25519" in kind:
        r = Reader(base64.b64decode(key))
        r.string()  # its type
        if not on_curve(r.string()):
            return False
    try:
        return subprocess.run(["ssh-keygen", "-l", "-f", "-"], input=f"{kind} {key}\n".encode(),
                              capture_output=True, timeout=30).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def main(argv=None):
    args = sys.argv[1:] if argv is None else argv
    path = Path(args[0]) if args else KEYS_FILE
    try:
        keys, problems = read_keys(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError) as err:
        keys, problems = [], [f"can't be read ({type(err).__name__})"]
    if keys and shutil.which("ssh-keygen") is None:
        problems.append("ssh-keygen isn't on PATH, so its keys can't be checked")
    else:
        problems += [f"{who}'s key {fingerprint(blob)} can't be a working key" for who, _, blob, line in keys
                     if not works(line)]
    for p in problems:
        print(f"FAIL  {path.name}: {p}")
    if not problems:
        print(f"OK  {len(keys)} approver key{'' if len(keys) == 1 else 's'} valid")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
