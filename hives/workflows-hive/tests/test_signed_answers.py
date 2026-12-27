#!/usr/bin/env python3
"""Signed answers: the approvers file, what a signature must cover and show, and a drift item
answered with one. The hardware keys are synthetic (synthetic_keys.py); ssh-keygen is the
machine's own, and verifies them with no key attached.

Run from the repo root:
  python3 -m unittest discover -s hives/workflows-hive/tests
"""
import argparse
import base64
import contextlib
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

TESTS = Path(__file__).resolve().parent
SCRIPTS = TESTS.parent / "scripts"
sys.path[:0] = [str(SCRIPTS), str(TESTS)]
import run as engine  # noqa: E402
import review_queue  # noqa: E402
import synthetic_keys as keys  # noqa: E402

signed = engine.signed_answers
ITEM = "sha256:" + "a" * 64
AGENT = {"passport": "patricia", "version": 1, "sha256": "b" * 64}
VERIFIED = {"approvers": ["usr_a", "usr_b"], "identity": "verified"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.approvers = self.tmp / "approvers"
        self.register(keys.line("usr_a", "one"), keys.line("usr_b", "two"))

    def register(self, *lines):
        self.approvers.write_text("".join(lines))

    def file_key(self, who="usr_a"):
        """A key in a file, made by ssh-keygen, and its line."""
        path = self.tmp / f"key-{who}"
        subprocess.run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", "", "-f", str(path)], check=True)
        return path, f'{who} namespaces="{keys.NAMESPACE}" {path.with_suffix(".pub").read_text().strip()}\n'


class Signature(Base):
    def verify(self, sig, msg=None, by="usr_a"):
        return signed.verify(signed.message(ITEM, "approved", "usr_a") if msg is None else msg, sig, by, self.approvers)

    def test_a_touch_or_a_pin_is_told_from_neither(self):
        msg = signed.message(ITEM, "approved", "usr_a")
        for flags, method in ((0x01, "ssh-sk-touch"), (0x05, "ssh-sk-pin"), (0x00, "ssh-key"), (0x04, "ssh-key")):
            with self.subTest(flags=flags):
                found = self.verify(keys.signature("one", msg, flags))
                self.assertEqual((found["method"], found["key"]), (method, signed.fingerprint(keys.public("one"))))
                self.assertTrue(engine.check_audit.proof(engine.check_audit.logged_proof(found)))

    def test_a_signature_covers_the_item_the_decision_the_person_and_the_reason(self):
        sig = keys.signature("one", signed.message(ITEM, "denied", "usr_a", "no"))
        self.verify(sig, signed.message(ITEM, "denied", "usr_a", "no"))
        for other in ((ITEM.replace("a", "c"), "denied", "usr_a", "no"), (ITEM, "approved", "usr_a", "no"),
                      (ITEM, "denied", "usr_c", "no"), (ITEM, "denied", "usr_a", "yes"), (ITEM, "denied", "usr_a")):
            with self.subTest(other=other), self.assertRaisesRegex(signed.SignatureError, "doesn't match this answer"):
                self.verify(sig, signed.message(*other))

    def test_the_flags_are_part_of_what_is_signed(self):
        msg = signed.message(ITEM, "approved", "usr_a")
        blob = bytearray(base64.b64decode("".join(keys.signature("one", msg, 0x00).split("\n")[1:-2])))
        self.assertEqual(blob[-5], 0)
        blob[-5] = 1
        forged = f"{signed.BEGIN}\n{base64.b64encode(bytes(blob)).decode()}\n{signed.END}\n"
        self.assertEqual(signed.parsed(forged)[2], "ssh-sk-touch")
        with self.assertRaisesRegex(signed.SignatureError, "doesn't match"):
            self.verify(forged)

    def test_only_a_key_registered_for_the_person_and_for_answers_counts(self):
        msg = signed.message(ITEM, "approved", "usr_a")
        for lines, why in (
                ((), "no key is registered for usr_a"),
                ((keys.line("usr_b", "one"),), "no key is registered for usr_a"),
                ((keys.line("usr_a", "one", "quality-result@ai-hive"),), "no key is registered for usr_a"),
                ((keys.line("usr_a", "two"),), "a key that isn't registered for usr_a"),
                ((keys.line("usr_a", "one"), "nonsense\n"), "keys fail their check \\(approvers, line 2")):
            with self.subTest(why=why):
                self.register(*lines)
                with self.assertRaisesRegex(signed.SignatureError, why):
                    self.verify(keys.signature("one", msg))
        self.approvers.unlink()
        with self.assertRaisesRegex(signed.SignatureError, "can't be read"):
            self.verify(keys.signature("one", msg))

    def test_a_person_may_have_more_than_one_key(self):
        self.register(keys.line("usr_a", "two"), keys.line("usr_a", "one"))
        msg = signed.message(ITEM, "approved", "usr_a")
        for name in ("one", "two"):
            self.assertEqual(self.verify(keys.signature(name, msg))["key"], signed.fingerprint(keys.public(name)))

    def test_a_signature_made_for_something_else_or_damaged_is_refused(self):
        msg = signed.message(ITEM, "approved", "usr_a")
        good = keys.signature("one", msg)
        body = "".join(good.split("\n")[1:-2])
        longer = base64.b64encode(base64.b64decode(body) + b"x").decode()
        for bad in (keys.signature("one", msg, namespace="git"), None, 7, "", "text", good + good, good[:200],
                    f"{signed.BEGIN}\n{body[:40]}\n{signed.END}", f"{signed.BEGIN}\n{longer}\n{signed.END}",
                    f"{signed.BEGIN}\n\u00e9\n{signed.END}"):
            with self.subTest(bad=str(bad)[:40]), self.assertRaisesRegex(signed.SignatureError, "can't be read"):
                self.verify(bad)

    def test_a_signature_of_another_type_than_its_key_is_refused(self):
        body = base64.b64decode("".join(keys.signature("one", b"m").split("\n")[1:-2]))
        at = body.rindex(b"sk-ssh")  # the signature's own type, after its key's
        other = base64.b64encode(body[:at] + b"xx-ssh" + body[at + 6:]).decode()
        with self.assertRaisesRegex(signed.SignatureError, "its type isn't its key's"):
            signed.parsed(f"{signed.BEGIN}\n{other}\n{signed.END}")

    def test_without_ssh_keygen_nothing_verifies(self):
        path = os.environ["PATH"]
        self.addCleanup(os.environ.__setitem__, "PATH", path)
        sig = keys.signature("one", signed.message(ITEM, "approved", "usr_a"))
        os.environ["PATH"] = str(self.tmp)
        with self.assertRaisesRegex(signed.SignatureError, "ssh-keygen didn't run"):
            self.verify(sig)

    def test_the_tool_that_signs_is_the_one_named_and_a_failure_says_so(self):
        path, line = self.file_key()
        self.register(line)
        msg = signed.message(ITEM, "approved", "usr_a")
        self.assertEqual(self.verify(signed.sign(msg, path))["method"], "ssh-key")
        with self.assertRaisesRegex(signed.SignatureError, "no-such-tool didn't run"):
            signed.sign(msg, path, "no-such-tool")
        with self.assertRaisesRegex(signed.SignatureError, "false didn't sign it"):
            signed.sign(msg, path, "false")


class KeysFile(Base):
    def check(self, *lines):
        self.register(*lines)
        with contextlib.redirect_stdout(io.StringIO()) as out:
            code = signed.main([str(self.approvers)])
        return code, out.getvalue()

    def test_the_repos_file_is_valid(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(signed.main([]), 0, out.getvalue())

    def test_good_lines_pass_and_each_bad_one_is_refused(self):
        good = keys.line("usr_a", "one")
        self.assertEqual(self.check(good, "\n", self.file_key("usr_c")[1]), (0, "OK  2 approver keys valid\n"))
        self.assertEqual(self.check(good, good), (0, "OK  2 approver keys valid\n"), "a repeat of one person's key")
        key = good.split()[-1]
        for bad, why in ((keys.line("*", "one"), "opaque actor ID"), (keys.line("usr_?", "one"), "opaque actor ID"),
                         (keys.line("a@example.com", "one"), "opaque actor ID"),
                         (keys.line("usr_a,usr_b", "one"), "opaque actor ID"),
                         (keys.line("usr_a", "one", "git"), "namespaces must be from"),
                         (keys.line("usr_a", "one", f"{keys.NAMESPACE},*"), "namespaces must be from"),
                         (f"usr_a {keys.KIND.decode()} {key}\n", "must be an actor ID"),
                         (good.strip() + " Jane's key\n", "no comment"), ("# Jane\n", "no comment"),
                         (good.replace("namespaces", "cert-authority,namespaces"), "no other option"),
                         (good.replace("sk-ssh-ed25519@openssh.com", "ssh-ed25519"), "isn't a whole"),
                         (good.replace(key, "AAAA"), "isn't a whole"), (good.replace(key, "!"), "isn't a whole"),
                         (good.replace(key, base64.b64encode(keys.public("one") + b"x").decode()), "isn't a whole"),
                         (good.replace(key, base64.b64encode(keys.public("one")[:30]).decode()), "isn't a whole"),
                         (good.replace(key, base64.b64encode(keys.public("one")[:-8]).decode()), "isn't a whole")):
            with self.subTest(bad=bad[:40]):
                code, out = self.check(keys.line("usr_z", "z"), bad)
                self.assertEqual(code, 1)
                self.assertIn("line 2: ", out)
                self.assertIn(why, out)

    def test_every_type_of_key_ssh_keygen_makes_is_whole_and_no_shorter_one_is(self):
        for n, args in enumerate((["-t", "ed25519"], ["-t", "rsa", "-b", "2048"], ["-t", "ecdsa", "-b", "256"],
                                  ["-t", "ecdsa", "-b", "384"], ["-t", "ecdsa", "-b", "521"])):
            path = self.tmp / f"type-{n}"
            subprocess.run(["ssh-keygen", "-q", *args, "-N", "", "-C", "", "-f", str(path)], check=True)
            kind, key = path.with_suffix(".pub").read_text().split()[:2]
            blob = base64.b64decode(key)
            with self.subTest(kind=kind):
                signed.check_key(kind, blob)
                for bad in (blob[:-1], blob + b"\0", blob + b"\0\0\0\0", blob[:4 + len(kind)]):
                    with self.assertRaises((ValueError, IndexError)):
                        signed.check_key(kind, bad)
        point, text = b"\4" + b"\1" * 64, lambda b: len(b).to_bytes(4, "big") + b
        kind = "sk-ecdsa-sha2-nistp256@openssh.com"
        signed.check_key(kind, b"".join(map(text, (kind.encode(), b"nistp256", point, b"ssh:"))))
        for kind, *parts in ((kind, b"nistp256", point, b""), (kind, b"nistp256", point[:-1], b"ssh:"),
                             (kind, b"nistp384", point, b"ssh:"), ("ssh-ed25519", b"\1" * 31),
                             ("sk-ssh-ed25519@openssh.com", b"\1" * 33, b"ssh:")):
            with self.subTest(kind=kind, parts=parts), self.assertRaises(ValueError):
                signed.check_key(kind, b"".join(map(text, (kind.encode(), *parts))))

    def test_one_key_cant_answer_for_two_people(self):
        code, out = self.check(keys.line("usr_a", "one"), keys.line("usr_b", "one"))
        self.assertEqual(code, 1)
        self.assertIn("usr_b's key is usr_a's too", out)

    def test_a_key_that_is_whole_but_cant_be_one_is_refused(self):
        def text(b):
            return len(b).to_bytes(4, "big") + b
        for kind, *parts in (("ecdsa-sha2-nistp256", b"nistp256", b"\4" + b"\1" * 64), ("ssh-rsa", b"\1", b"\1"),
                             ("ssh-ed25519", b"\2" + bytes(31)), ("sk-ssh-ed25519@openssh.com", b"\2" + bytes(31), b"ssh:")):
            blob = b"".join(map(text, (kind.encode(), *parts)))
            signed.check_key(kind, blob)  # it looks whole
            code, out = self.check(keys.line("usr_a", "one"),
                                   f'usr_b namespaces="{signed.NAMESPACE}" {kind} {base64.b64encode(blob).decode()}\n')
            with self.subTest(kind=kind):
                self.assertEqual((code, out.count("FAIL")), (1, 1), out)
                self.assertIn("usr_b's key SHA256:", out)

    def test_a_point_is_on_ed25519s_curve_or_it_isnt(self):
        p = 2 ** 255 - 19
        base = (4 * pow(5, p - 2, p) % p).to_bytes(32, "little")  # RFC 8032's base point, and its negative
        for point, good in ((base, True), (base[:31] + bytes([base[31] | 0x80]), True), (b"\2" + bytes(31), False),
                            (b"\1" + bytes(31), True), (b"\1" + bytes(30) + b"\x80", False),  # x is 0, which has no sign
                            ((p + 1).to_bytes(32, "little"), False)):
            with self.subTest(point=point.hex()):
                self.assertEqual(signed.on_curve(point), good)
        for n in range(20):
            self.assertTrue(signed.on_curve(keys._point(keys._mul(n + 1, keys.B))))

    def test_keys_cant_be_called_valid_without_ssh_keygen(self):
        with mock.patch.dict(os.environ, PATH=str(self.tmp)):
            code, out = self.check(keys.line("usr_a", "one"))
            self.assertEqual((code, "ssh-keygen isn't on PATH" in out), (1, True), out)
            self.assertEqual(self.check()[0], 0, "a file with no key needs none")

    def test_a_missing_file_fails(self):
        with contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(signed.main([str(self.tmp / "none")]), 1)
        self.assertIn("can't be read", out.getvalue())


class Answering(Base):
    def setUp(self):
        super().setUp()
        self.e = engine.Engine(self.tmp / "runs", log=lambda *a: None, approvers=self.approvers)

    def ask(self, approval=VERIFIED, result="r"):
        present = {"summary": "synthetic", **({"approval": approval} if approval else {})}
        return self.e.drift(AGENT, result, present)["id"]

    def entries(self):
        return [json.loads(line) for line in self.e.audit_path.read_text().splitlines()]

    def test_a_touched_signature_answers_and_the_log_keeps_its_digest(self):
        for decision, reason, flags, method in (("approved", None, keys.TOUCH, "ssh-sk-touch"),
                                                ("denied", "no", keys.PIN, "ssh-sk-pin")):
            with self.subTest(decision):
                item = self.e.answer_item(self.ask(result=decision), decision, "usr_a", reason,
                                          sign=keys.signer("one", flags))
                proof, entry = item["answer"]["verified"], self.entries()[-1]
                self.assertEqual(proof["method"], method)
                self.assertIn(signed.BEGIN, proof["signature"])
                self.assertEqual(entry["verified"], dict(proof, signature=engine.check_audit.digest(proof["signature"])))
                self.assertEqual(engine.check_audit.check(self.e.audit_path), [])
                self.assertEqual(signed.refusal(VERIFIED, item, self.approvers), (None, None))

    def test_anything_less_is_refused_logged_and_leaves_the_item_open(self):
        path, line = self.file_key("usr_b")
        self.register(keys.line("usr_a", "one"), line)
        item = self.ask()
        for by, sign, why, more in (
                ("usr_a", None, "not-verified", "it isn't signed"),
                ("usr_c", keys.signer("one"), "not-named", "isn't one of those"),
                ("usr_a", keys.signer("one", 0), "not-verified", "wasn't touched"),
                ("usr_b", lambda m: signed.sign(m, path), "not-verified", "in a file or an agent"),
                ("usr_a", keys.signer("two"), "not-verified", "isn't registered for usr_a"),
                ("usr_b", keys.signer("one"), "not-verified", "isn't registered for usr_b"),
                ("usr_a", lambda m: keys.signature("one", b"else"), "not-verified", "doesn't match this answer")):
            with self.subTest(by=by, more=more):
                with self.assertRaisesRegex(engine.EngineError, more):
                    self.e.answer_item(item, "approved", by, sign=sign)
                last = self.entries()[-1]
                self.assertEqual((last["kind"], last["by"], last["why"]), ("answer.refused", by, why))
                self.assertEqual(self.e.item(item)["status"], "open")
        self.assertEqual(engine.check_audit.check(self.e.audit_path), [])

    def test_someone_unnamed_is_refused_before_a_key_is_asked_for(self):
        with self.assertRaisesRegex(engine.EngineError, "isn't one of those"):
            self.e.answer_item(self.ask(), "approved", "usr_c", sign=lambda m: self.fail("asked to sign"))

    def test_a_cancelled_touch_records_nothing(self):
        item, before = self.ask(), len(self.entries())

        def cancelled(_):
            raise signed.SignatureError("the touch was cancelled")
        with self.assertRaisesRegex(engine.EngineError, "nothing was signed, so .* isn't answered: the touch was"):
            self.e.answer_item(item, "approved", "usr_a", sign=cancelled)
        self.assertEqual((len(self.entries()), self.e.item(item)["status"]), (before, "open"))

    def test_an_item_answered_while_someone_signs_isnt_answered_twice(self):
        item = self.ask()

        def slowly(message):
            self.e.answer_item(item, "denied", "usr_b", "no", sign=keys.signer("two"))
            return keys.signature("one", message)
        with self.assertRaisesRegex(engine.EngineError, "while you signed"):
            self.e.answer_item(item, "approved", "usr_a", sign=slowly)
        self.assertEqual(self.e.item(item)["answer"]["decision"], "denied")
        self.assertEqual(self.entries()[-1]["decision"], "denied")

    def test_a_recorded_item_keeps_what_a_file_key_shows_and_needs_none(self):
        path, line = self.file_key()
        self.register(line)
        recorded = dict(VERIFIED, identity="recorded")
        item = self.e.answer_item(self.ask(recorded), "approved", "usr_a", sign=lambda m: signed.sign(m, path))
        self.assertEqual(item["answer"]["verified"]["method"], "ssh-key")
        self.assertEqual(signed.refusal(recorded, item, self.approvers), (None, None))
        self.assertEqual(signed.refusal(VERIFIED, item, self.approvers)[0], "not-verified")
        for asks in (recorded, None):
            other = self.ask(asks, "s")
            with self.assertRaisesRegex(engine.EngineError, "It takes an answer without a key"):
                self.e.answer_item(other, "approved", "usr_a", sign=keys.signer("one"))
            self.assertNotIn("verified", self.e.answer_item(other, "approved", "usr_a")["answer"])

    def test_only_team_quality_and_drift_answers_are_signed(self):
        item = self.e.package_request({"name": "web-discovery", "version": "1.0.0"}, ITEM, "Use", "shared", "the web team", {})
        with self.assertRaisesRegex(engine.EngineError, "an answer to package isn't signed"):
            self.e.answer_item(item["id"], "approved", "usr_a", sign=keys.signer("one"))

    def test_the_proof_is_checked_again_whenever_the_answer_is_used(self):
        item = self.e.answer_item(self.ask(), "denied", "usr_a", "no", sign=keys.signer("one"))
        answer = item["answer"]
        for change, why in (({"decision": "approved"}, "doesn't match"), ({"reason": "yes"}, "doesn't match"),
                            ({"by": "usr_b"}, "isn't registered for usr_b"), ({"verified": None}, "isn't signed"),
                            ({"verified": dict(answer["verified"], method="ssh-sk-pin")}, "isn't what the signature shows"),
                            ({"verified": dict(answer["verified"], extra=1)}, "isn't what the signature shows"),
                            ({"reason": "\ud800"}, "can't be written as UTF-8")):
            with self.subTest(change=ascii(change)[:50]):
                refused = signed.refusal(VERIFIED, dict(item, answer=dict(answer, **change)), self.approvers)
                self.assertEqual(refused[0], "not-verified")
                self.assertIn(why, refused[1])
        self.assertEqual(signed.refusal(VERIFIED, dict(item, answer=[1]), self.approvers)[0], "not-named")
        self.assertEqual(signed.refusal({"approvers": ["usr_a"]}, item, self.approvers)[0], "not-verified")
        self.register(keys.line("usr_b", "two"))
        self.assertIn("no key is registered for usr_a", signed.refusal(VERIFIED, item, self.approvers)[1])

    def test_the_command_signs_with_the_tool_it_is_given(self):
        import test_queue  # the pseudo-terminal the queue's own tests answer at
        item = self.ask()
        key, tool = self.tmp / "key", self.tmp / "tool"
        key.write_text("one")
        tool.write_text(f'#!/bin/sh\nexec "{sys.executable}" -B "{TESTS / "synthetic_keys.py"}" "$@"\n')
        tool.chmod(0o755)
        argv = [sys.executable, "-B", str(SCRIPTS / "review_queue.py"), "--state-dir", str(self.tmp / "runs"),
                "approve", item, "--by", "usr_a", "--approvers", str(self.approvers)]
        code, out = test_queue.at_terminal(*argv)
        self.assertNotEqual(code, 0)
        self.assertIn("Answer it with review_queue.py and --key", out)
        code, out = test_queue.at_terminal(*argv, "--key", str(key), "--ssh-keygen", str(tool))
        self.assertEqual(code, 0, out)
        self.assertIn(f"signing approved of drift {item}: ", out)
        self.assertEqual(self.e.item(item)["answer"]["verified"]["method"], "ssh-sk-touch")
        item = self.ask()  # and with --approvers before the subcommand
        code, out = test_queue.at_terminal(*argv[:5], "--approvers", str(self.approvers), "approve", item, "--by", "usr_a",
                                           "--key", str(key), "--ssh-keygen", str(tool))
        self.assertEqual(code, 0, out)

    def test_an_unsigned_answer_takes_the_start_of_an_id(self):
        item = self.ask(dict(VERIFIED, identity="recorded"))
        self.assertEqual(self.e.answer_item(item[7:19], "approved", "usr_a")["status"], "answered")

    def test_a_flags_answer_names_the_agent_the_log_does(self):
        item = self.e.drift(AGENT, "r", {}, finding="cost")
        self.e.item_path(item["id"]).write_text(json.dumps(dict(item, agent=dict(AGENT, sha256="f" * 64))))
        self.e.answer_item(item["id"], "approved", "usr_a")
        self.assertEqual(self.entries()[-1]["agent"], AGENT)

    # Whoever can write the queue folder mustn't be able to show one request and have another signed.

    def test_an_edited_item_takes_no_proof_and_is_marked_wherever_it_is_shown(self):
        item = self.ask()
        path = self.e.item_path(item)
        good = json.loads(path.read_text())
        never = lambda m: self.fail("asked to sign")  # noqa: E731
        for change in ({"source": dict(good["source"], result="harmless")}, {"present": dict(good["present"], summary="ok")},
                       {"present": {"summary": "ok", "approval": dict(VERIFIED, identity="recorded")}},
                       {"present": {"summary": "ok"}}, {"createdAt": "2030-01-01T00:00:00Z"}):
            path.write_text(json.dumps(dict(good, **change)))
            before = self.e.audit_path.read_bytes()
            with self.subTest(change=str(change)[:60]):
                with self.assertRaisesRegex(engine.EngineError, "can't be answered: its contents no longer"):
                    self.e.answer_item(item, "approved", "usr_a", sign=never)
                self.assertEqual(self.e.audit_path.read_bytes(), before)
                self.assertIn("edited since it was asked", review_queue.line(self.e.item(item)))
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    review_queue.cmd_show(argparse.Namespace(id=item), self.e)
                self.assertIn("warning: its contents no longer give its ID", out.getvalue())
        path.write_text(json.dumps(good))
        self.assertNotIn("edited", review_queue.line(self.e.item(item)))
        self.e.answer_item(item, "approved", "usr_a", sign=keys.signer("one"))

    def test_an_edited_item_is_refused_unsigned_too_even_when_it_no_longer_asks_for_proof(self):
        item = self.ask()
        path = self.e.item_path(item)
        path.write_text(json.dumps(dict(json.loads(path.read_text()), present={"summary": "ok"})))
        with self.assertRaisesRegex(engine.EngineError, "can't be answered: its contents"):
            self.e.answer_item(item, "approved", "usr_a")

    def test_a_file_that_holds_another_item_isnt_signed_for_the_one_asked(self):
        shown, other = self.ask(result="harmless"), self.ask(result="harmful")
        self.e.item_path(shown).write_bytes(self.e.item_path(other).read_bytes())
        for ref in (shown, shown[7:], shown[7:19]):
            for sign in (lambda m: self.fail("asked to sign"), None):
                with self.subTest(ref=ref, sign=sign), self.assertRaisesRegex(engine.EngineError, "its ID isn't the one its file is named for"):
                    self.e.answer_item(ref, "approved", "usr_a", sign=sign)
        self.assertEqual(self.e.item(other)["status"], "open")

    def test_signing_takes_the_whole_id(self):
        item = self.ask()
        for ref in (item[7:15], item[:-1], item[7:-1]):
            with self.subTest(ref=ref), self.assertRaisesRegex(engine.EngineError, "give the whole ID") as refused:
                self.e.answer_item(ref, "approved", "usr_a", sign=lambda m: self.fail("asked to sign"))
            self.assertNotIn(item, str(refused.exception), "it doesn't hand over an ID nobody read")
        self.e.answer_item(item[7:], "approved", "usr_a", sign=keys.signer("one"))

    def test_a_field_the_id_doesnt_cover_cant_be_edited_unseen(self):
        self.e.drift(dict(AGENT, passport="barry"), "other", {})  # another agent's, first in the log
        item = self.ask(dict(VERIFIED, identity="recorded"))
        path = self.e.item_path(item)
        good = json.loads(path.read_text())
        for change, why in (({"reviewed": "security says it's safe"}, "fields the queue doesn't write"),
                            ({"agent": dict(good["agent"], passport="barry")}, "its agent isn't the one"),
                            ({"agent": dict(good["agent"], version=99)}, "its agent isn't the one"),
                            ({"expiresAt": "never. It is safe"}, "it has an expiry"),
                            ({"answer": {"decision": "approved"}}, "it is open and has an answer"),
                            ({"agent": dict(good["agent"], note="safe")}, "its agent isn't the one"),
                            ({"agent": dict(good["agent"], sha256="It is safe")}, "its agent isn't the one"),
                            ({"agent": dict(good["agent"], sha256="sha256:" + "b" * 64)}, "its agent isn't the one"),
                            ({"agent": None}, "its agent isn't the one"), ({"agent": "patricia"}, "its agent isn't the one")):
            path.write_text(json.dumps(dict(good, **change)))
            with self.subTest(change=str(change)[:50]):
                self.assertIn("edited since it was asked", review_queue.line(self.e.item(item)))
                with self.assertRaisesRegex(engine.EngineError, "can't be answered: .*" + why):
                    self.e.answer_item(item, "approved", "usr_a")
        path.write_text(json.dumps(dict(good, agent=dict(good["agent"], sha256="f" * 64))))
        self.e.answer_item(item, "approved", "usr_a")
        entry = json.loads(self.e.audit_path.read_text().splitlines()[-1])
        self.assertEqual((entry["kind"], entry["agent"]), ("drift.answered", good["agent"]), "as the log named it")

    def test_the_person_is_told_what_they_sign_before_the_key_asks(self):
        said = []
        self.e.log = said.append
        item = self.ask(result="this-result")

        def sign(message):
            self.assertIn("this-result", said[-1])
            return keys.signature("one", message)
        self.e.answer_item(item, "approved", "usr_a", sign=sign)


if __name__ == "__main__":
    unittest.main()
