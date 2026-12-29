#!/usr/bin/env python3
"""Export a frozen DOCX with Word inside a running Parallels Windows guest.

Run on the Mac host. The guest receives a copy, never the original path, a
signing key or a script supplied by the caller. This is not a field refresher.
"""
from __future__ import annotations

import argparse
import platform
import re
import shutil
import subprocess
import uuid
from datetime import datetime, timezone
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import fitz
from lxml import etree

from dual_native_release import CAPTURE_REQUEST, _pdf_origin, file_record
from process_runner import run_process
from render_attestation import WINDOWS_SCOPE, load_key, sign, verify
from semantic_contract import sha256_file, strict_json_dumps, strict_json_loads, strict_json_read
from word_render_validate import inspect_pdf

PRLCTL = "/Applications/Parallels Desktop.app/Contents/MacOS/prlctl"
ROOT = Path(__file__).resolve().parents[1]

# No shell, credentials, policy override, script downloads, UI input or
# process-wide close. Word is hidden and only our own document can be closed.
EXPORT_PS = r"""
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$log = Join-Path $stage 'progress.log'
function Checkpoint([string]$msg) {
    Add-Content -LiteralPath $log -Value ([datetime]::UtcNow.ToString('o') + ' ' + $msg) -Encoding UTF8
}
$share = Join-Path $stage 'frozen.docx'
$target = Join-Path $stage 'export.pdf'
$work = Join-Path ([IO.Path]::GetTempPath()) ('thesis-word-' + [guid]::NewGuid().ToString('N'))
[void](New-Item -Path $work -ItemType Directory)
$src = Join-Path $work 'frozen.docx'
$out = Join-Path $work 'export.pdf'
Checkpoint ('guest-staging ' + $work)
Copy-Item -LiteralPath $share -Destination $src
function FileHash([string]$p) { return (Get-FileHash -LiteralPath $p -Algorithm SHA256).Hash.ToLowerInvariant() }
if ((FileHash $src) -ne $expected -or (Test-Path -LiteralPath $target)) { throw 'staging_mismatch' }
$w = $null
$d = $null
$owned = $false
try {
    $old = @(Get-Process -Name WINWORD -ErrorAction SilentlyContinue | Select-Object -ExpandProperty Id)
    $w = New-Object -ComObject Word.Application
    $new = @(Get-Process -Name WINWORD | Where-Object { $old -notcontains $_.Id })
    if ($new.Count -ne 1 -or $w.Documents.Count -ne 0 -or $w.Visible) { throw 'shared_instance' }
    $owned = $true
    Checkpoint ('instance ' + $new[0].Id)
    $w.AutomationSecurity = 3
    $w.DisplayAlerts = 0
    if ([int]$w.AutomationSecurity -ne 3) { throw 'macro_control' }
    Checkpoint 'opening'
    $d = $w.Documents.Open($src, $false, $true, $false)
    Checkpoint 'opened'
    if (!$d.ReadOnly -or $d.FullName -ne $src) { throw 'unexpected_document' }
    Checkpoint 'paginating'
    $d.ActiveWindow.View.Type = 3
    [void]$d.Repaginate()
    $n = [int]$d.ComputeStatistics(2)
    if ($n -ne $d.ActiveWindow.Panes.Item(1).Pages.Count) { throw 'pagination_mismatch' }
    $v = [string]$w.Build
    if (!$v.StartsWith(([string]$w.Version) + '.')) { $v = ([string]$w.Version) + '.' + $v }
    $range = $d.Content
    Checkpoint ('exporting ' + $n)
    [void]$range.ExportAsFixedFormat2($out,17,$false,0,$false,0,$true,$true,1,$true,$true,$false,$true)
    Checkpoint 'exported'
} finally {
    $save = [int]0
    try {
        if ($null -ne $d) { $d.Close([ref]$save) }
    } catch {
        Checkpoint 'document-close-failed'
        throw
    } finally {
        if ($owned -and $w.Documents.Count -eq 0) { $w.Quit([ref]$save) }
    }
}
Checkpoint 'closed'
$after = FileHash $src
$pdfHash = FileHash $out
Move-Item -LiteralPath $out -Destination $target
Move-Item -LiteralPath $src -Destination (Join-Path $stage 'guest-readback.docx')
Checkpoint 'returned'
[ordered]@{
    capture_id=$capture
    system_version=[Environment]::OSVersion.Version.ToString()
    word_version=$v
    pages=$n
    docx_before=$expected
    docx_after=$after
    pdf_sha256=$pdfHash
} | ConvertTo-Json -Compress
"""


def _check_package(path: Path) -> None:
    if path.suffix.lower() != ".docx":
        raise ValueError("a trusted .docx is required")
    with ZipFile(path) as package:
        names = package.namelist()
        if ("word/document.xml" not in names or len(set(names)) != len(names)
                or any("vbaproject" in name.lower() or "/activex/" in name.lower() for name in names)
                or b"macroenabled" in package.read("[Content_Types].xml").lower()):
            raise ValueError("not a passive DOCX package")
        for name in names:
            if name.endswith(".rels"):
                rels = etree.fromstring(package.read(name), etree.XMLParser(resolve_entities=False, no_network=True))
                if any(rel.get("TargetMode", "").lower() == "external"
                       and not rel.get("Type", "").endswith("/hyperlink") for rel in rels):
                    raise ValueError("external package dependencies are not supported")


def _request(docx: Path, request_file: Path) -> tuple[dict, str]:
    digest = sha256_file(request_file)
    request = strict_json_read(request_file)
    created = datetime.fromisoformat(request["created_at"])
    if (request["protocol"] != CAPTURE_REQUEST or request["editor"] != "word"
            or str(uuid.UUID(request["capture_id"])) != request["capture_id"]
            or created.tzinfo is None or created > datetime.now(timezone.utc)
            or request["docx"] != file_record(docx) or digest != sha256_file(request_file)):
        raise ValueError("prepare a fresh Word capture request for the exact frozen input")
    return request, digest


def _guest_path(stage: Path) -> str:
    # Only allow already-shared home directories and literal, unambiguous
    # path components. Do not enable sharing or change Parallels preferences.
    rel = stage.resolve().relative_to(Path.home().resolve())
    if not rel.parts or any(not re.fullmatch(r"[\w .-]+", p) or p.endswith((" ", "."))
                            for p in rel.parts):
        raise ValueError("use a plain new run directory under the shared home folder")
    return "\\\\Mac\\Home\\" + "\\".join(rel.parts)


def export(docx: Path, request_file: Path, run_dir: Path, vm_id: str, timeout: int) -> dict:
    if platform.system() != "Darwin" or not Path(PRLCTL).is_file():
        raise ValueError("run on a Mac with Parallels and a running Windows Word VM")
    vm_id = str(uuid.UUID(vm_id))
    stage = _guest_path(run_dir)
    request, request_sha = _request(docx, request_file)
    source = request["docx"]
    _check_package(docx)
    run_dir.mkdir(mode=0o700, parents=True, exist_ok=False)
    frozen, pdf = run_dir / "frozen.docx", run_dir / "export.pdf"
    with docx.open("rb") as src, frozen.open("xb") as dst:
        shutil.copyfileobj(src, dst)
    if sha256_file(frozen) != source["sha256"]:
        raise ValueError("source changed before staging")
    command = (f"$stage='{stage}'; $capture='{request['capture_id']}'; "
               f"$expected='{source['sha256']}'; " + EXPORT_PS)
    proc = run_process([PRLCTL, "exec", "{" + vm_id + "}", "--current-user",
                        "powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
                       cwd=ROOT, timeout=timeout)
    if proc.returncode or proc.stderr.strip():
        raise RuntimeError(f"Windows export failed ({proc.returncode}): {proc.stderr[-600:]}")
    result = strict_json_loads(proc.stdout.strip())
    if (not isinstance(result, dict) or set(result) != {
            "capture_id", "system_version", "word_version", "pages",
            "docx_before", "docx_after", "pdf_sha256"}
            or result["capture_id"] != request["capture_id"] or pdf.is_symlink()
            or not pdf.is_file() or sha256_file(pdf) != result["pdf_sha256"]
            or (run_dir / "guest-readback.docx").is_symlink()
            or sha256_file(run_dir / "guest-readback.docx") != source["sha256"]):
        raise ValueError("missing or inconsistent Windows Word capture")
    with fitz.open(pdf) as rendered:
        _pdf_origin(rendered, "word", "Windows")
        if not rendered.is_pdf or len(rendered) != result["pages"]:
            raise ValueError("native page count disagrees with exported PDF")
    evidence = inspect_pdf(pdf)
    evidence["bytes"] = pdf.stat().st_size
    checks = {"pdf_readable": evidence["page_count"] > 0,
              "pdf_has_extractable_text": evidence["text_length"] > 0,
              "no_known_word_field_errors": not evidence["error_hits"]}
    if (not all(checks.values()) or file_record(docx) != source or frozen.is_symlink()
            or sha256_file(frozen) != source["sha256"] or sha256_file(request_file) != request_sha
            or sha256_file(pdf) != result["pdf_sha256"]):
        raise ValueError("invalid PDF, field errors or changed capture artifacts")
    report = {
        "schema_version": "1.0", "evidence_type": "microsoft_word_pdf_render",
        "created_at": datetime.now(timezone.utc).isoformat(), "operating_system": "Windows",
        "renderer": {"name": "Microsoft Word", "version": result["word_version"]},
        "vm_export": {**result, "bridge": "parallels_word_com_v1", "vm_id": vm_id,
                      "request_sha256": request_sha},
        "word_export": {"mode": "frozen_read_only", "field_refresh": "not_requested",
                        "macros": "disabled", "closed_without_save": True},
        "source_docx": source, "rendered_pdf": evidence, "checks": checks,
        "rendered_verified": True, "attestation": {"algorithm": "HMAC-SHA256", "scope": WINDOWS_SCOPE},
    }
    key = load_key(create=True, windows_vm=True)
    if not key:
        raise ValueError("missing host signing key")
    report["attestation"]["signature"] = sign(report, key)
    if not verify(report, key):
        raise ValueError("inconsistent Word export report")
    with (run_dir / "render.json").open("x", encoding="utf-8") as f:
        f.write(strict_json_dumps(report, indent=2) + "\n")
    return report


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("docx", type=Path)
    p.add_argument("--capture-request", required=True, type=Path)
    p.add_argument("--run-dir", required=True, type=Path, help="new directory under the shared home")
    p.add_argument("--vm-id", required=True, help="Parallels VM UUID")
    p.add_argument("--timeout", type=int, default=360)
    args = p.parse_args(argv)
    try:
        result = export(args.docx.resolve(), args.capture_request.resolve(), args.run_dir.resolve(),
                        args.vm_id, args.timeout)
    except (ValueError, OSError, RuntimeError, KeyError, TypeError, AttributeError, BadZipFile,
            etree.XMLSyntaxError, subprocess.SubprocessError) as exc:
        p.error(f"{exc}. Check the guest and retained run directory before retrying.")
    print(strict_json_dumps({"report": str(args.run_dir.resolve() / "render.json"),
                             "pages": result["vm_export"]["pages"], "field_refresh": "not_requested"}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
