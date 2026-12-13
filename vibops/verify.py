"""Checking what a VibOps instance handed you — without asking it.

An audit export and an intervention receipt leave the instance signed with its
audit key (Ed25519). The public half is published at ``GET /api/v1/audit/public-key``
and needs no account. With the artefact, that key and nothing else, a reader can
answer three questions, and this module answers each one separately:

* **content integrity** — do the rows in hand hash to the digest the manifest
  names? (``rows_digest`` is SHA-256 over the canonical rows, in order.)
* **statement authenticity** — does the signature over the manifest verify
  against the instance's public key?
* **third-party dating** — do the anchors the manifest lists match what you
  hold from the witness (your SIEM), and do they name rows that are in hand?

A check that cannot be established says so in those words rather than passing.
Nothing here calls the instance: the one network access is fetching the public
key when you give a URL instead of a file, and you can save that once.

Signature checks need the ``cryptography`` package: ``pip install 'vibops[verify]'``.
Digests and anchors are checked without it, and the report says what was skipped.
"""
from __future__ import annotations

import base64
import hashlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

try:  # the one optional dependency, for the signature checks only
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    _CRYPTO = True
except ImportError:  # pragma: no cover — exercised by a test that flips the flag
    _CRYPTO = False

__all__ = [
    "Check", "Report", "canonical", "rows_digest", "key_id_of",
    "parse_public_keys", "load_public_keys", "load_witness", "load_artefact",
    "check_signature", "verify_export", "verify_receipt",
]

ALG = "ed25519"
INSTALL_HINT = "pip install 'vibops[verify]'"
ANCHOR_EVENT = "vibops.audit.anchor"
ANCHOR_FIELDS = ("org_id", "head_hmac", "head_row_id", "head_ts", "rows_covered")
MANIFEST_LINE = "vibops.audit.export_manifest "
_NOT_SIGNED = ("signature", "signature_reason")


# ── The two rules a reader recomputes ─────────────────────────────────────────

def canonical(obj: Any) -> str:
    """The one serialisation the instance signs: sorted keys, no spaces, ``str()``
    for what JSON cannot carry, non-ASCII kept as is."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), default=str, ensure_ascii=False)


def rows_digest(rows: list[dict]) -> str:
    """SHA-256 over the canonical rows in order, one per line — what binds an export's content."""
    h = hashlib.sha256()
    for r in rows:
        h.update(canonical(r).encode())
        h.update(b"\n")
    return h.hexdigest()


def key_id_of(pem: str) -> str:
    """The instance's name for a key: SHA-256 of the raw 32-byte public key, first 16 hex digits.

    Computed from the PEM alone, so a key file can be matched to a signature even
    where ``cryptography`` is not installed — an Ed25519 SubjectPublicKeyInfo is a
    fixed 12-byte prefix followed by the raw key."""
    body = "".join(line for line in pem.strip().splitlines() if not line.startswith("-----"))
    der = base64.b64decode(body)
    return hashlib.sha256(der[-32:]).hexdigest()[:16]


# ── Where the key and the witness's copy come from ────────────────────────────

def parse_public_keys(text: str) -> dict[str, str]:
    """``key_id -> PEM`` from one or more PEM blocks, or from the JSON answer of
    ``GET /api/v1/audit/public-key`` (``{"keys": [{"key_id", "public_key_pem"}, …]}``)."""
    t = text.strip()
    if t.startswith("-----BEGIN"):
        blocks, current = [], []
        for line in t.splitlines():
            current.append(line)
            if line.startswith("-----END"):
                blocks.append("\n".join(current) + "\n")
                current = []
        return {key_id_of(b): b for b in blocks}
    doc = json.loads(t)
    keys = doc.get("keys", []) if isinstance(doc, dict) else doc
    out = {}
    for k in keys:
        pem = k.get("public_key_pem") or k.get("public_key")
        if pem:
            out[k.get("key_id") or key_id_of(pem)] = pem
    if not out:
        raise ValueError("no public key found: expected a PEM file or the JSON of GET /api/v1/audit/public-key")
    return out


def _fetch(url: str) -> str:
    import httpx
    resp = httpx.get(url, timeout=10.0, follow_redirects=True)
    resp.raise_for_status()
    return resp.text


def load_public_keys(source: str, *, fetch: Callable[[str], str] | None = None) -> dict[str, str]:
    """From a PEM file, a JSON file saved from the public-key route, or that route's URL."""
    if source.startswith(("http://", "https://")):
        return parse_public_keys((fetch or _fetch)(source))
    return parse_public_keys(Path(source).read_text(encoding="utf-8"))


def _unwrap_event(item: Any) -> dict | None:
    """One anchor event, however the SIEM exported it: bare, under Splunk's ``event``,
    or as the JSON string in Datadog's ``message``."""
    if isinstance(item, str):
        try:
            item = json.loads(item)
        except ValueError:
            return None
    if not isinstance(item, dict):
        return None
    if item.get("event_type") == ANCHOR_EVENT:
        return item
    for key in ("event", "message", "_raw", "result"):
        inner = item.get(key)
        if inner is not None:
            found = _unwrap_event(inner)
            if found is not None:
                return found
    return None


def load_witness(path: str) -> list[dict]:
    """The ``vibops.audit.anchor`` events you exported from your SIEM — a JSON array,
    JSON lines, a Splunk or a Datadog export. Only anchor events are kept."""
    text = Path(path).read_text(encoding="utf-8")
    items: list[Any]
    try:
        doc = json.loads(text)
        if isinstance(doc, dict):
            doc = doc.get("results") or doc.get("events") or doc.get("data") or [doc]
        items = list(doc)
    except ValueError:
        items = [line for line in text.splitlines() if line.strip()]
    events = [e for e in (_unwrap_event(i) for i in items) if e is not None]
    if not events:
        raise ValueError(f"no {ANCHOR_EVENT} event found in {path}")
    return events


def load_artefact(path: str) -> dict:
    """A JSON export or receipt as is; a CEF/LEEF export reduced to its signed manifest
    (``events`` is then ``None``: those formats render the rows, they do not carry
    them in the form the digest covers)."""
    text = Path(path).read_text(encoding="utf-8")
    stripped = text.strip()
    if stripped.startswith("{"):
        return json.loads(stripped)
    for line in reversed(stripped.splitlines()):
        line = line.strip()
        if line.startswith("#") and MANIFEST_LINE in line:
            return {"export_meta": json.loads(line.split(MANIFEST_LINE, 1)[1]), "events": None}
    raise ValueError(f"{path} is neither a JSON artefact nor a CEF/LEEF export carrying its manifest line")


# ── The report ────────────────────────────────────────────────────────────────

@dataclass
class Check:
    """One of the three questions. ``ok`` is None when the question could not be
    answered with what was given — which is a different thing from a failure."""
    ok: bool | None
    summary: str
    detail: str

    def as_dict(self) -> dict:
        return {"ok": self.ok, "summary": self.summary, "detail": self.detail}


@dataclass
class Report:
    artefact: str
    content: Check
    statement: Check
    dated: Check
    about: dict

    @property
    def verified(self) -> bool:
        """Content and statement both established. Dating is reported, never required:
        an export verifies without a witness, and the report says whose word the dates rest on."""
        return self.content.ok is True and self.statement.ok is True

    def verdict(self) -> str:
        if self.verified:
            if self.dated.ok is True:
                return "verified, and dated by a third party"
            return "verified (content and statement); the dates rest on the instance's word until the anchors are compared with the witness's copy"
        failed = [n for n, c in (("content", self.content), ("statement", self.statement)) if c.ok is False]
        if failed:
            return "NOT verified — " + " and ".join(failed) + " failed"
        missing = [n for n, c in (("content", self.content), ("statement", self.statement)) if c.ok is None]
        return "NOT verified — " + " and ".join(missing) + " could not be established"

    def as_dict(self) -> dict:
        return {
            "artefact": self.artefact,
            "verified": self.verified,
            "verdict": self.verdict(),
            "checks": {"content": self.content.as_dict(), "statement": self.statement.as_dict(), "dated": self.dated.as_dict()},
            "about": self.about,
        }

    def render(self) -> str:
        head = f"VibOps {self.artefact}"
        if self.about:
            head += " — " + ", ".join(f"{k} {v}" for k, v in self.about.items() if v is not None)
        lines = [head]
        for name, check in (("content integrity", self.content), ("statement authenticity", self.statement),
                            ("third-party dating", self.dated)):
            lines.append(f"  {name + ':':<24}{check.summary} — {check.detail}")
        lines.append(f"verdict: {self.verdict()}")
        return "\n".join(lines)


# ── The three checks ──────────────────────────────────────────────────────────

def check_signature(payload: dict, signature: dict | None, keys: dict[str, str] | None, *,
                    subject: str = "the document", unsigned_reason: str | None = None) -> Check:
    """Ed25519 over ``canonical(payload)`` against the key the signature names."""
    if not signature:
        return Check(None, "not established (unsigned)",
                     f"{subject} carries no signature" + (f": {unsigned_reason}" if unsigned_reason else "")
                     + " — authenticity rests on where you got it")
    alg = signature.get("alg")
    if alg != ALG:
        return Check(False, "NOT authentic", f"unknown signature algorithm {alg!r}; this tool checks {ALG}")
    kid = signature.get("key_id")
    if not keys:
        return Check(None, "not established (no public key)",
                     f"{subject} is signed with key {kid}; give the instance's public key with --public-key "
                     "(a PEM, or the JSON of GET /api/v1/audit/public-key)")
    pem = keys.get(kid)
    if pem is None:
        return Check(False, "NOT authentic (wrong key)",
                     f"the signature names key {kid}, which is not among the keys given ({', '.join(sorted(keys))})")
    if not _CRYPTO:
        return Check(None, "not established (cryptography missing)",
                     f"the signature names key {kid}, which you hold, but Ed25519 cannot be checked without "
                     f"the cryptography package — {INSTALL_HINT}")
    try:
        pub = serialization.load_pem_public_key(pem.encode())
        if not isinstance(pub, Ed25519PublicKey):
            return Check(False, "NOT authentic", f"key {kid} is not an Ed25519 key")
        pub.verify(base64.b64decode(signature["value"]), canonical(payload).encode())
    except (InvalidSignature, ValueError, KeyError, TypeError):
        return Check(False, "NOT authentic",
                     f"the signature does not match {subject} under key {kid}: a field of {subject} changed "
                     "after signing, or it was not signed by this key")
    return Check(True, "authentic", f"Ed25519 signature verifies against key {kid}")


def _check_content(meta: dict, events: list[dict] | None) -> Check:
    if events is None:
        return Check(None, "not established (CEF/LEEF)",
                     "this format renders the rows and does not carry them in the form the digest covers; "
                     "verify the JSON export for the content")
    expected = meta.get("rows_digest")
    if expected is None:
        return Check(None, "not established (no digest)",
                     "the manifest carries no rows_digest: this export was produced before the instance signed "
                     "its content (v0.79.3 or earlier), and there is nothing to check the rows against")
    problems = []
    digest = rows_digest(events)
    if digest != expected:
        problems.append(f"the {len(events)} rows in hand hash to {digest[:12]}…, the manifest says "
                        f"{str(expected)[:12]}… — at least one row differs from what was signed")
    if meta.get("row_count") != len(events):
        problems.append(f"the manifest counts {meta.get('row_count')} rows, the file holds {len(events)}")
    for label, ref, row in (("first_row", meta.get("first_row"), events[0] if events else None),
                            ("last_row", meta.get("last_row"), events[-1] if events else None)):
        if ref and row and (ref.get("id") != row.get("id") or ref.get("row_hmac") != row.get("row_hmac")):
            problems.append(f"{label}: the manifest names {ref.get('id')}, the file's is {row.get('id')}")
    if problems:
        return Check(False, "ALTERED", "; ".join(problems))
    return Check(True, "intact",
                 f"{len(events)} rows hash to the manifest's rows_digest {digest[:12]}…; first and last rows match")


def _check_anchors(anchors: list[dict], events: list[dict] | None, keys: dict[str, str] | None,
                   witness: list[dict] | None) -> Check:
    if not anchors:
        return Check(None, "not established (no anchor)",
                     "the manifest lists no anchor: no third party was given a head in this range — the "
                     "instance has no SIEM witness, or the range predates anchoring")
    inconsistent, superseded = [], []
    in_hand = 0
    if events is not None:
        rows_by_id = {r.get("id"): r for r in events}
        ordered = sorted(anchors, key=lambda a: (a.get("anchored_at") or a.get("head_ts") or ""))
        for i, a in enumerate(ordered):
            row = rows_by_id.get(a.get("head_row_id"))
            if row is None:
                continue  # the anchor before the range, legitimately outside the file
            in_hand += 1
            if row.get("row_hmac") == a.get("head_hmac"):
                continue
            # A head the rows no longer carry is a contradiction — unless a later
            # anchor announces a rebuild: the instance anchors the head it is about
            # to rewrite and the head it produced, so the earlier one is expected to
            # be gone. Only the last anchor must hold, as the instance's own
            # verification checks it.
            if any(later.get("reason") == "rebuild" for later in ordered[i + 1:]):
                superseded.append(a)
            else:
                inconsistent.append(a)
    if inconsistent:
        a = inconsistent[0]
        return Check(False, "NOT established (anchor contradicts the rows)",
                     f"{len(inconsistent)} anchor(s) name a head the rows in hand do not carry — row "
                     f"{a.get('head_row_id')} is anchored as {str(a.get('head_hmac'))[:12]}… and the file's row "
                     "signs differently: the rows were rewritten after that anchor, or the anchor was")
    rebuilds = sum(1 for a in anchors if a.get("reason") == "rebuild")
    rebuild_note = (f"; {rebuilds} chain rebuild(s) announced among them" if rebuilds else "")
    if superseded:
        rebuild_note += f", {len(superseded)} earlier head(s) rewritten by it as announced"
    in_hand_note = (f", {in_hand} naming a row in hand with the same signature" if events is not None
                    else " (the rows are not in hand in this format)")
    if witness is None:
        return Check(None, "not established (no witness copy)",
                     f"the manifest lists {len(anchors)} anchor(s){in_hand_note}{rebuild_note}; nobody but the "
                     "instance vouches for the dates until they are compared with the copy your SIEM holds (--witness <file>)")
    index = {(e.get("head_hmac"), e.get("head_row_id")): e for e in witness}
    matched, unmatched, forged = [], [], []
    for a in anchors:
        e = index.get((a.get("head_hmac"), a.get("head_row_id")))
        if e is None:
            unmatched.append(a)
            continue
        sig = check_signature({k: e.get(k) for k in ANCHOR_FIELDS}, e.get("signature"), keys, subject="the anchor event")
        (forged if sig.ok is False else matched).append((a, sig))
    if forged:
        a, sig = forged[0]
        return Check(False, "NOT established (witness event not authentic)",
                     f"the witness's copy of anchor {str(a.get('head_hmac'))[:12]}… does not verify: {sig.detail}")
    if not matched:
        return Check(False, "NOT established (not in the witness copy)",
                     f"none of the {len(anchors)} anchors the manifest lists is in the {len(witness)} witness event(s) given")
    signed = sum(1 for _, s in matched if s.ok is True)
    detail = (f"{len(matched)} of {len(anchors)} anchors match the witness's copy ({signed} with a signature that "
              f"verifies){rebuild_note}")
    if unmatched:
        detail += f"; {len(unmatched)} not found in the copy given"
    return Check(True, "established", detail)


def verify_export(doc: dict, keys: dict[str, str] | None = None, witness: list[dict] | None = None) -> Report:
    """The three checks on a JSON export (``{"export_meta", "events"}``) or on the manifest of a CEF/LEEF one."""
    meta = doc.get("export_meta") if isinstance(doc, dict) else None
    if not isinstance(meta, dict) or "events" not in doc:
        raise ValueError("not a VibOps audit export: expected export_meta and events")
    events = doc["events"]
    manifest = {k: v for k, v in meta.items() if k not in _NOT_SIGNED}
    content = _check_content(meta, events)
    statement = check_signature(manifest, meta.get("signature"), keys, subject="the manifest",
                                unsigned_reason=meta.get("signature_reason"))
    dated = _check_anchors(meta.get("anchors") or [], events, keys, witness)
    about = {"rows": meta.get("row_count"), "organisation": meta.get("org_id"), "exported": meta.get("signed_at"),
             "key": (meta.get("signature") or {}).get("key_id")}
    return Report("audit export", content, statement, dated, about)


def verify_receipt(doc: dict, keys: dict[str, str] | None = None) -> Report:
    """The signature over the whole receipt but its ``signature`` field — content and
    statement are one check here, because the signature covers every field."""
    if not isinstance(doc, dict) or "receipt_id" not in doc:
        raise ValueError("not a VibOps intervention receipt: expected receipt_id")
    body = {k: v for k, v in doc.items() if k not in _NOT_SIGNED}
    statement = check_signature(body, doc.get("signature"), keys, subject="the receipt",
                                unsigned_reason=doc.get("signature_reason"))
    if statement.ok is True:
        content = Check(True, "intact", "every field of the receipt is under the signature that verifies")
    elif statement.ok is False:
        content = Check(False, "ALTERED or not issued like this",
                        "the receipt does not match its signature: a field changed after it was handed over, or it was never issued like this")
    else:
        content = Check(None, "not established", "nothing can be said about the content until the signature is")
    dated = Check(None, "not established (issuer-dated)",
                  f"a receipt is dated by its issuer (signed_at {(doc.get('signature') or {}).get('signed_at') or doc.get('generated_at')}); "
                  "the rows it cites are dated by a third party only through a signed export whose anchors you compare with the witness")
    about = {"receipt": doc.get("receipt_id"), "verdict": (doc.get("diagnosis") or {}).get("verdict") if isinstance(doc.get("diagnosis"), dict) else doc.get("verdict"),
             "issued": doc.get("generated_at"), "key": (doc.get("signature") or {}).get("key_id")}
    return Report("intervention receipt", content, statement, dated, about)
