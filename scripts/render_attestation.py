"""Local HMAC receipts for the trusted Microsoft Word export entry point."""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import stat
import uuid
from pathlib import Path
from typing import Any


def default_key_path() -> Path:
    return Path.home() / ".config/thesis-latex2docx/word-export.key"


WINDOWS_SCOPE = "windows_vm_word_export_v1"


def is_vm_report(report: dict) -> bool:
    attestation = report.get("attestation")
    return isinstance(attestation, dict) and attestation.get("scope") == WINDOWS_SCOPE


def load_key(*, create: bool = False, windows_vm: bool = False) -> bytes | None:
    path = default_key_path()
    if windows_vm:
        path = path.with_name("word-windows-vm-export.key")
    if path.is_symlink():
        raise PermissionError("Word export key must be a regular private file")
    if path.is_file():
        info = path.stat()
        mode = stat.S_IMODE(info.st_mode)
        if mode & 0o077 or (hasattr(os, "getuid") and info.st_uid != os.getuid()) or info.st_nlink != 1:
            raise PermissionError(f"Word export attestation key must not be group/world accessible: {path}")
        key = path.read_bytes()
        if len(key) < 32:
            raise ValueError(f"Word export attestation key is too short: {path}")
        return key
    if path.exists():
        raise PermissionError("Word export key is not a regular file")
    if not create:
        return None
    path.parent.mkdir(parents=True, exist_ok=True)
    key = os.urandom(32)
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return load_key(create=False, windows_vm=windows_vm)
    with os.fdopen(descriptor, "wb") as handle:
        handle.write(key)
    return key


def payload(report: dict[str, Any]) -> dict[str, Any]:
    if is_vm_report(report):
        # The VM route signs the entire host report, including the capture
        # request, OS, runtime, paths and export mode. No secret enters Windows.
        return {"scope": WINDOWS_SCOPE, "report": {
            k: v for k, v in report.items() if k != "attestation"
        }}
    rendered = report.get("rendered_pdf", {})
    return {
        "schema_version": report.get("schema_version"),
        "evidence_type": report.get("evidence_type"),
        "renderer": report.get("renderer"),
        "source_docx_sha256": report.get("source_docx", {}).get("sha256"),
        "rendered_pdf_sha256": rendered.get("sha256"),
        "rendered_pdf_text_sha256": rendered.get("text_sha256"),
        "rendered_pdf_page_count": rendered.get("page_count"),
        "word_export": report.get("word_export"),
    }


def sign(report: dict[str, Any], key: bytes) -> str:
    message = json.dumps(payload(report), sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def valid_vm_export(report: dict) -> bool:
    """Validate a frozen, read-only Word export. It does not refresh fields."""
    try:
        capture = report["vm_export"]
        source, pdf = report["source_docx"], report["rendered_pdf"]
        summary = report["word_export"]
        return (
            is_vm_report(report) and report["operating_system"] == "Windows"
            and report["schema_version"] == "1.0" and report["evidence_type"] == "microsoft_word_pdf_render"
            and report["rendered_verified"] is True
            and all(report["checks"][k] is True for k in
                    ("pdf_readable", "pdf_has_extractable_text", "no_known_word_field_errors"))
            and report["renderer"] == {"name": "Microsoft Word", "version": capture["word_version"]}
            and all(re.fullmatch(r"[0-9]+(?:\.[0-9]+)+", capture[k])
                    for k in ("word_version", "system_version"))
            and capture["bridge"] == "parallels_word_com_v1"
            and all(str(uuid.UUID(capture[k])) == capture[k] for k in ("vm_id", "capture_id"))
            and all(re.fullmatch("[a-f0-9]{64}", capture[k])
                    for k in ("request_sha256", "docx_before", "pdf_sha256"))
            and capture["docx_before"] == capture["docx_after"] == source["sha256"]
            and capture["pdf_sha256"] == pdf["sha256"]
            and type(capture["pages"]) is int and type(pdf["page_count"]) is int
            and capture["pages"] == pdf["page_count"] > 0
            and type(pdf["bytes"]) is int and pdf["bytes"] > 0
            and summary == {"mode": "frozen_read_only", "field_refresh": "not_requested",
                            "macros": "disabled", "closed_without_save": True}
            and summary["closed_without_save"] is True
        )
    except (KeyError, AttributeError, TypeError, ValueError):
        return False


def verify(report: dict[str, Any], key: bytes) -> bool:
    if not isinstance(report, dict):
        return False
    attestation = report.get("attestation", {})
    if not isinstance(attestation, dict):
        return False
    if attestation.get("algorithm") != "HMAC-SHA256":
        return False
    if is_vm_report(report):
        if not valid_vm_export(report):
            return False
    elif (attestation.get("scope") != "local_word_export_v1" or "vm_export" in report
          or report.get("operating_system", "Darwin") != "Darwin"):
        return False
    signature = attestation.get("signature")
    try:
        return bool(isinstance(signature, str) and re.fullmatch("[a-f0-9]{64}", signature)
                    and hmac.compare_digest(signature, sign(report, key)))
    except (AttributeError, TypeError, ValueError):
        return False
