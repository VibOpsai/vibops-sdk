"""What leaves a VibOps instance can be checked by whoever holds it, offline.

The instance signs its audit export's manifest and its intervention receipts
with an Ed25519 key, and publishes the public half. These tests pin the SDK's
side of that contract: the same canonical form and digest the instance
computes (golden values produced by the core), a signature the core produced
verifying here with nothing of the core imported, and each of the three
questions — content, statement, third-party dating — answered separately and
failing for the right reason when the artefact is broken on purpose.
"""
from __future__ import annotations

import base64
import hashlib
import json

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from vibops import verify as v
from vibops.cli import main

# ── Golden values computed by the core's audit_signing on 10/12/2026 ──────────

ROW = {
    "id": "11111111-1111-4111-8111-111111111111", "ts": "2026-12-10T10:00:00+00:00",
    "user_id": "u1", "username": "ops", "org_id": "22222222-2222-4222-8222-222222222222",
    "action": "scale_cluster", "source": "api", "success": True, "job_id": None,
    "method": "POST", "path": "/api/v1/clusters/x/scale", "matched_rule": None, "reason": None,
    "payload": {"replicas": 3, "namespace": "prod", "note": "é"}, "result": {"ok": True},
    "chain_seq": 7, "hmac_version": 2, "prev_hmac": "genesis", "row_hmac": "abc123",
}
CORE_CANONICAL = (
    '{"action":"scale_cluster","chain_seq":7,"hmac_version":2,"id":"11111111-1111-4111-8111-111111111111",'
    '"job_id":null,"matched_rule":null,"method":"POST","org_id":"22222222-2222-4222-8222-222222222222",'
    '"path":"/api/v1/clusters/x/scale","payload":{"namespace":"prod","note":"é","replicas":3},'
    '"prev_hmac":"genesis","reason":null,"result":{"ok":true},"row_hmac":"abc123","source":"api",'
    '"success":true,"ts":"2026-12-10T10:00:00+00:00","user_id":"u1","username":"ops"}'
)
CORE_DIGEST = "56e3f6f2abe458eb1f0f608a335f3976b764bdce9f22827d48e9e1284ec42bec"
CORE_PEM = "-----BEGIN PUBLIC KEY-----\nMCowBQYDK2VwAyEAEqQ6wANppaTNXMRKLUSRK4dMiKAEdJQY2n84mk9qgOU=\n-----END PUBLIC KEY-----\n"
CORE_KEY_ID = "1532c0aece608a34"
CORE_SIGNATURE = {"alg": "ed25519", "key_id": CORE_KEY_ID,
                  "value": "FzVtLht8z4yG+USbSUbW24F9ByYMth89YhRqJqtEMYDVZHKAjYXlN75i6ZTrdlO9Xe+mHpu/w1ZzO8CFvTJjBQ=="}


def test_the_canonical_form_and_the_digest_are_the_cores():
    assert v.canonical(ROW) == CORE_CANONICAL
    assert v.rows_digest([ROW, {**ROW, "id": "11111111-1111-4111-8111-111111111112", "chain_seq": 8}]) == CORE_DIGEST


def test_the_key_id_is_derived_as_the_core_derives_it():
    assert v.key_id_of(CORE_PEM) == CORE_KEY_ID


def test_a_signature_the_core_produced_verifies_here_with_nothing_of_the_core():
    check = v.check_signature({"a": 1, "b": [1, 2], "c": None}, CORE_SIGNATURE, {CORE_KEY_ID: CORE_PEM})
    assert check.ok is True
    assert check.summary == "authentic"
    tampered = v.check_signature({"a": 2, "b": [1, 2], "c": None}, CORE_SIGNATURE, {CORE_KEY_ID: CORE_PEM})
    assert tampered.ok is False
    assert "does not match" in tampered.detail


# ── An instance of our own, to sign artefacts the way the core does ───────────

class Instance:
    def __init__(self):
        self.private = Ed25519PrivateKey.generate()
        pub = self.private.public_key()
        self.pem = pub.public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo).decode()
        raw = pub.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        self.key_id = hashlib.sha256(raw).hexdigest()[:16]

    @property
    def keys(self) -> dict[str, str]:
        return {self.key_id: self.pem}

    def public_key_json(self) -> dict:
        return {"alg": "ed25519", "configured": True,
                "keys": [{"key_id": self.key_id, "alg": "ed25519", "public_key_pem": self.pem, "current": True}]}

    def sign(self, payload: dict) -> dict:
        return {"alg": "ed25519", "key_id": self.key_id,
                "value": base64.b64encode(self.private.sign(v.canonical(payload).encode())).decode()}

    def rows(self, n: int) -> list[dict]:
        rows, prev = [], "genesis"
        for i in range(n):
            rid = f"00000000-0000-4000-8000-{i:012d}"
            row_hmac = hashlib.sha256(f"{rid}|{prev}".encode()).hexdigest()
            rows.append({**ROW, "id": rid, "chain_seq": i + 1, "prev_hmac": prev, "row_hmac": row_hmac,
                         "payload": {"replicas": i}})
            prev = row_hmac
        return rows

    def anchor_event(self, row: dict, rows_covered: int, *, reason: str = "scheduled", anchored_by=None) -> dict:
        anchored = {"org_id": ROW["org_id"], "head_hmac": row["row_hmac"], "head_row_id": row["id"],
                    "head_ts": row["ts"], "rows_covered": rows_covered}
        return {"event_type": "vibops.audit.anchor", **anchored, "reason": reason, "anchored_by": anchored_by,
                "anchored_at": "2026-12-10T11:00:00+00:00", "note": "…", "signature": {**self.sign(anchored), "covers": "…"}}

    def export(self, rows: list[dict], *, anchors: list[dict] | None = None, signed: bool = True) -> dict:
        manifest = {
            "org_id": ROW["org_id"], "format": "json", "since": None, "until": None,
            "action_filter": None, "actor_user_id_filter": None, "row_count": len(rows),
            "rows_digest": v.rows_digest(rows),
            "first_row": {"id": rows[0]["id"], "chain_seq": rows[0]["chain_seq"], "row_hmac": rows[0]["row_hmac"]},
            "last_row": {"id": rows[-1]["id"], "chain_seq": rows[-1]["chain_seq"], "row_hmac": rows[-1]["row_hmac"]},
            "anchors": anchors or [], "signed_at": "2026-12-10T12:00:00+00:00",
        }
        if not signed:
            return {"export_meta": {**manifest, "signature": None, "signature_reason": "no signing key configured"}, "events": rows}
        return {"export_meta": {**manifest, "signature": self.sign(manifest)}, "events": rows}

    def receipt(self, *, signed: bool = True) -> dict:
        body = {"receipt_id": "9d1e…", "generated_at": "2026-12-10T12:30:00+00:00",
                "diagnosis": {"verdict": "proven", "detail": "replicas back to 3"},
                "mandate": {"rule": "night-watch-dc-live"}, "verification": {"rows": [{"id": ROW["id"], "verified": True}]}}
        if not signed:
            return {**body, "signature": None, "signature_reason": "no signing key configured"}
        return {**body, "signature": {**self.sign(body), "signed_at": body["generated_at"], "covers": "every field…"}}


def anchor_of(event: dict, **extra) -> dict:
    """The manifest's copy of an anchor: what the instance keeps, no signature."""
    return {k: event[k] for k in ("head_hmac", "head_row_id", "head_ts", "rows_covered")} | {
        "witness": "siem", "witness_ref": "splunk 200: ok", "reason": event["reason"],
        "anchored_by": event["anchored_by"], "anchored_at": event["anchored_at"], **extra}


@pytest.fixture
def instance():
    return Instance()


# ── The export: three questions, three answers ────────────────────────────────

def test_a_good_export_verifies_and_says_whose_word_the_dates_rest_on(instance):
    rows = instance.rows(5)
    report = v.verify_export(instance.export(rows), instance.keys)
    assert report.verified is True
    assert report.content.ok is True and "5 rows hash" in report.content.detail
    assert report.statement.ok is True and instance.key_id in report.statement.detail
    assert report.dated.ok is None
    assert "no anchor" in report.dated.summary
    assert report.verdict().startswith("verified (content and statement)")
    text = report.render()
    assert "content integrity:      intact" in text
    assert "statement authenticity: authentic" in text
    assert "third-party dating:     not established" in text


def test_a_changed_row_is_a_content_failure_and_the_signature_stays_valid(instance):
    rows = instance.rows(5)
    doc = instance.export(rows)
    doc["events"][2]["action"] = "TAMPERED-scale_cluster"
    report = v.verify_export(doc, instance.keys)
    assert report.verified is False
    assert report.content.ok is False
    assert report.content.summary == "ALTERED"
    assert "at least one row differs" in report.content.detail
    # The right failure is named: the statement is intact, the content is not.
    assert report.statement.ok is True
    assert report.verdict() == "NOT verified — content failed"


def test_a_dropped_row_is_named_by_count_and_digest(instance):
    rows = instance.rows(5)
    doc = instance.export(rows)
    doc["events"].pop()
    report = v.verify_export(doc, instance.keys)
    assert report.content.ok is False
    assert "counts 5 rows, the file holds 4" in report.content.detail
    assert "last_row" in report.content.detail


def test_an_export_from_before_the_signing_is_said_not_failed(instance):
    doc = instance.export(instance.rows(2), signed=False)
    del doc["export_meta"]["rows_digest"]
    report = v.verify_export(doc, instance.keys)
    assert report.content.ok is None
    assert report.content.summary == "not established (no digest)"
    assert "before the instance signed its content" in report.content.detail


def test_a_changed_manifest_field_is_a_statement_failure(instance):
    rows = instance.rows(3)
    doc = instance.export(rows)
    doc["export_meta"]["signed_at"] = "2025-01-01T00:00:00+00:00"
    report = v.verify_export(doc, instance.keys)
    assert report.content.ok is True
    assert report.statement.ok is False
    assert report.statement.summary == "NOT authentic"
    assert "a field of the manifest changed after signing" in report.statement.detail
    assert report.verdict() == "NOT verified — statement failed"


def test_the_wrong_public_key_is_refused_with_both_ids_named(instance):
    other = Instance()
    report = v.verify_export(instance.export(instance.rows(2)), other.keys)
    assert report.statement.ok is False
    assert report.statement.summary == "NOT authentic (wrong key)"
    assert instance.key_id in report.statement.detail and other.key_id in report.statement.detail


def test_an_unsigned_export_says_so_rather_than_passing(instance):
    report = v.verify_export(instance.export(instance.rows(2), signed=False), instance.keys)
    assert report.content.ok is True
    assert report.statement.ok is None
    assert report.statement.summary == "not established (unsigned)"
    assert "no signing key configured" in report.statement.detail
    assert report.verified is False
    assert "statement could not be established" in report.verdict()
    assert "statement authenticity: not established (unsigned)" in report.render()


def test_without_a_public_key_the_statement_is_not_established_and_the_way_to_get_one_is_said(instance):
    report = v.verify_export(instance.export(instance.rows(2)), None)
    assert report.statement.ok is None
    assert "--public-key" in report.statement.detail
    assert "/api/v1/audit/public-key" in report.statement.detail


def test_without_cryptography_the_digest_is_still_checked_and_the_signature_says_what_is_missing(instance, monkeypatch):
    monkeypatch.setattr(v, "_CRYPTO", False)
    doc = instance.export(instance.rows(2))
    report = v.verify_export(doc, instance.keys)
    assert report.content.ok is True
    assert report.statement.ok is None
    assert report.statement.summary == "not established (cryptography missing)"
    assert v.INSTALL_HINT in report.statement.detail
    # The key is still matched to the signature without cryptography: key_id is derived from the PEM alone.
    assert instance.key_id in report.statement.detail


def test_a_previous_key_still_verifies_an_old_export(instance):
    old = Instance()
    doc = old.export(old.rows(2))
    both = {**instance.keys, **old.keys}  # what /audit/public-key lists after a rotation
    assert v.verify_export(doc, both).statement.ok is True


# ── Third-party dating: anchors against the rows and against the witness ──────

def test_anchors_naming_rows_in_hand_are_checked_against_them(instance):
    rows = instance.rows(6)
    before = instance.anchor_event(rows[1], 2)
    head = instance.anchor_event(rows[5], 6)
    doc = instance.export(rows, anchors=[anchor_of(before), anchor_of(head)])
    report = v.verify_export(doc, instance.keys)
    assert report.dated.ok is None
    assert report.dated.summary == "not established (no witness copy)"
    assert "2 anchor(s), 2 naming a row in hand" in report.dated.detail
    assert "--witness" in report.dated.detail


def test_an_anchor_contradicting_the_rows_fails_the_dating(instance):
    rows = instance.rows(4)
    head = instance.anchor_event(rows[3], 4)
    doc = instance.export(rows, anchors=[anchor_of(head, head_hmac="a-head-the-witness-holds-and-the-rows-do-not")])
    report = v.verify_export(doc, instance.keys)
    assert report.dated.ok is False
    assert "anchor contradicts the rows" in report.dated.summary
    assert rows[3]["id"] in report.dated.detail
    assert "rewritten after that anchor" in report.dated.detail
    # Content and statement are untouched by it: the manifest says what it says.
    assert report.verified is True


def test_an_announced_rebuild_leaves_its_before_anchor_without_contradiction(instance):
    """Measured in the 13/12/2026 review: the instance anchors the head it is about
    to rewrite (reason rebuild) and the head it produced; the first one's row is
    then re-signed. Counting it as a contradiction made every export after a
    rebuild read 'NOT established' forever, while the instance's own
    verification — which checks the latest anchor only — stayed green."""
    rows = instance.rows(4)
    old_head = dict(rows[3], row_hmac="the-head-before-the-rebuild")
    before = instance.anchor_event(old_head, 4, reason="rebuild", anchored_by="ops@example.org")
    after = instance.anchor_event(rows[3], 5, reason="rebuild", anchored_by="ops@example.org")
    before_a = anchor_of(before, anchored_at="2026-12-10T11:00:00+00:00")
    after_a = anchor_of(after, anchored_at="2026-12-10T11:00:05+00:00")
    report = v.verify_export(instance.export(rows, anchors=[before_a, after_a]), instance.keys)
    assert report.dated.ok is None, report.dated
    assert "1 earlier head(s) rewritten by it as announced" in report.dated.detail
    # With the witness's copy of both events, the dating is established.
    with_witness = v.verify_export(instance.export(rows, anchors=[before_a, after_a]), instance.keys, [before, after])
    assert with_witness.dated.ok is True
    # The same vanished head with no rebuild announced after it is the tamper it looks like.
    scheduled_after = anchor_of(instance.anchor_event(rows[3], 5), anchored_at="2026-12-10T11:00:05+00:00")
    report = v.verify_export(instance.export(rows, anchors=[before_a, scheduled_after]), instance.keys)
    assert report.dated.ok is False and "anchor contradicts the rows" in report.dated.summary
    # And the latest anchor must always hold, rebuild or not.
    last_rewritten = anchor_of(instance.anchor_event(old_head, 5, reason="rebuild"), anchored_at="2026-12-10T11:00:05+00:00")
    report = v.verify_export(instance.export(rows, anchors=[after_a, last_rewritten]), instance.keys)
    assert report.dated.ok is False


def test_the_witness_copy_establishes_the_dating(instance, tmp_path):
    rows = instance.rows(6)
    scheduled = instance.anchor_event(rows[2], 3)
    rebuild = instance.anchor_event(rows[5], 6, reason="rebuild", anchored_by="ops@example.org")
    doc = instance.export(rows, anchors=[anchor_of(scheduled), anchor_of(rebuild)])
    # A Splunk export: each result wraps the event; one unrelated event in the mix.
    witness_file = tmp_path / "splunk.json"
    witness_file.write_text(json.dumps({"results": [
        {"_time": "…", "event": scheduled}, {"_time": "…", "event": {"event_type": "vibops.audit.export", "x": 1}},
        {"_time": "…", "event": rebuild},
    ]}))
    witness = v.load_witness(str(witness_file))
    assert len(witness) == 2
    report = v.verify_export(doc, instance.keys, witness)
    assert report.dated.ok is True
    assert "2 of 2 anchors match the witness's copy (2 with a signature that verifies)" in report.dated.detail
    assert "1 chain rebuild(s) announced among them" in report.dated.detail
    assert report.verdict() == "verified, and dated by a third party"


def test_a_witness_copy_that_holds_none_of_the_anchors_fails_the_dating(instance, tmp_path):
    rows = instance.rows(3)
    doc = instance.export(rows, anchors=[anchor_of(instance.anchor_event(rows[2], 3))])
    stranger = Instance().anchor_event(rows[1], 2)
    witness_file = tmp_path / "events.jsonl"
    witness_file.write_text(json.dumps({"message": json.dumps(stranger)}) + "\n")  # a Datadog line
    report = v.verify_export(doc, instance.keys, v.load_witness(str(witness_file)))
    assert report.dated.ok is False
    assert report.dated.summary == "NOT established (not in the witness copy)"


def test_a_witness_event_whose_signature_does_not_verify_fails_the_dating(instance):
    rows = instance.rows(3)
    event = instance.anchor_event(rows[2], 3)
    doc = instance.export(rows, anchors=[anchor_of(event)])
    forged = {**event, "signature": {**event["signature"], "value": base64.b64encode(b"\0" * 64).decode()}}
    report = v.verify_export(doc, instance.keys, [forged])
    assert report.dated.ok is False
    assert "witness event not authentic" in report.dated.summary


# ── The receipt ───────────────────────────────────────────────────────────────

def test_a_signed_receipt_verifies_and_an_edited_verdict_does_not(instance):
    good = v.verify_receipt(instance.receipt(), instance.keys)
    assert good.verified is True
    assert good.content.ok is True and good.statement.ok is True
    assert good.dated.ok is None and "issuer" in good.dated.summary
    assert good.about["verdict"] == "proven"

    edited = instance.receipt()
    edited["diagnosis"]["verdict"] = "disproven"
    bad = v.verify_receipt(edited, instance.keys)
    assert bad.verified is False
    assert bad.statement.ok is False
    assert bad.content.summary == "ALTERED or not issued like this"


def test_an_unsigned_receipt_says_so(instance):
    report = v.verify_receipt(instance.receipt(signed=False), instance.keys)
    assert report.verified is False
    assert report.statement.summary == "not established (unsigned)"
    assert "statement authenticity: not established (unsigned)" in report.render()


def test_something_else_is_refused_by_name(instance):
    with pytest.raises(ValueError, match="not a VibOps audit export"):
        v.verify_export({"rows": []}, instance.keys)
    with pytest.raises(ValueError, match="not a VibOps intervention receipt"):
        v.verify_receipt({"export_meta": {}}, instance.keys)


# ── Where the key comes from ──────────────────────────────────────────────────

def test_the_key_is_read_from_a_pem_a_saved_json_or_the_route(instance, tmp_path):
    pem = tmp_path / "key.pem"
    pem.write_text(instance.pem)
    assert v.load_public_keys(str(pem)) == instance.keys

    saved = tmp_path / "public-key.json"
    saved.write_text(json.dumps(instance.public_key_json()))
    assert v.load_public_keys(str(saved)) == instance.keys

    fetched = []
    def fetch(url):
        fetched.append(url)
        return json.dumps(instance.public_key_json())
    assert v.load_public_keys("https://vibops.example/api/v1/audit/public-key", fetch=fetch) == instance.keys
    assert fetched == ["https://vibops.example/api/v1/audit/public-key"]

    (tmp_path / "empty.json").write_text('{"keys": []}')
    with pytest.raises(ValueError, match="no public key found"):
        v.load_public_keys(str(tmp_path / "empty.json"))


def test_two_pem_blocks_in_one_file_are_both_read(instance):
    other = Instance()
    assert v.parse_public_keys(instance.pem + other.pem) == {**instance.keys, **other.keys}


# ── A CEF export carries its manifest, not its rows ───────────────────────────

def test_a_cef_export_is_reduced_to_its_manifest(instance, tmp_path):
    rows = instance.rows(2)
    meta = instance.export(rows)["export_meta"]
    cef = tmp_path / "vibops-audit.cef"
    cef.write_text("# VibOps-Export-Meta: {}\nCEF:0|VibOps|…|scale_cluster\nCEF:0|VibOps|…|scale_cluster\n"
                   "# vibops.audit.export_manifest " + v.canonical(meta) + "\n")
    doc = v.load_artefact(str(cef))
    assert doc["events"] is None
    report = v.verify_export(doc, instance.keys)
    assert report.statement.ok is True
    assert report.content.ok is None
    assert report.content.summary == "not established (CEF/LEEF)"
    assert report.verified is False


# ── The command line ──────────────────────────────────────────────────────────

def test_the_cli_verifies_an_export_and_exits_zero(instance, tmp_path, capsys):
    export = tmp_path / "export.json"
    export.write_text(json.dumps(instance.export(instance.rows(3))))
    key = tmp_path / "key.pem"
    key.write_text(instance.pem)

    assert main(["audit", "verify-export", str(export), "--public-key", str(key)]) == 0
    out = capsys.readouterr().out
    assert "VibOps audit export — rows 3" in out
    assert "content integrity:      intact" in out
    assert "verdict: verified" in out


def test_the_cli_exits_one_on_a_tampered_export_and_reports_json(instance, tmp_path, capsys):
    doc = instance.export(instance.rows(3))
    doc["events"][0]["success"] = False
    export = tmp_path / "export.json"
    export.write_text(json.dumps(doc))
    key = tmp_path / "key.pem"
    key.write_text(instance.pem)

    assert main(["audit", "verify-export", str(export), "--public-key", str(key), "--json"]) == 1
    report = json.loads(capsys.readouterr().out)
    assert report["verified"] is False
    assert report["checks"]["content"]["ok"] is False
    assert report["checks"]["statement"]["ok"] is True
    assert report["about"]["key"] == instance.key_id


def test_the_cli_verifies_a_receipt_with_a_witness_free_report(instance, tmp_path, capsys):
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps(instance.receipt()))
    saved = tmp_path / "public-key.json"
    saved.write_text(json.dumps(instance.public_key_json()))
    assert main(["audit", "verify-receipt", str(receipt), "--public-key", str(saved)]) == 0
    assert "VibOps intervention receipt" in capsys.readouterr().out


def test_the_cli_exits_two_when_the_file_is_not_an_artefact(tmp_path, capsys):
    bogus = tmp_path / "x.json"
    bogus.write_text('{"hello": "world"}')
    assert main(["audit", "verify-export", str(bogus)]) == 2
    assert "not a VibOps audit export" in capsys.readouterr().err
    assert main(["audit", "verify-export", str(tmp_path / "missing.json")]) == 2
