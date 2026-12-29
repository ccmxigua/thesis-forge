#!/usr/bin/env python3
"""Prepare and replay local, per-renderer layout evidence. Never edit or upload."""
from __future__ import annotations

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import hashlib
from io import BytesIO
import math
from pathlib import Path
from zipfile import ZipFile

import fitz
from lxml import etree
from PIL import Image, ImageDraw

import dual_native_release as native
from layout_preflight import supplied, write_new
import render_attestation
from semantic_contract import canonical_json, strict_json_loads, strict_json_read

ROUTES = {"word_vm": ("word", "Windows"), "wps_mac": ("wps", "Darwin"), "wps_cloud": ("wps", "Cloud")}
DPI = 300
PERSONAL = "personal-three"
CHECKS = ("page_flow", "toc_and_targets", "equations_and_numbers", "figures_tables_and_gray",
          "citations_urls", "headers_footers")
STATUS = ("read", "issue", "uncertain", "thumbnail", "missing")
BIND = ("version", "route", "source_sha256", "pdf_sha256", "physical", "image_sha256")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def local(record, root):
    path = (root / record["path"]).resolve()
    actual = native.file_record(path)
    require(type(record["bytes"]) is int and all(record[k] == actual[k] for k in ("bytes", "sha256")),
            "file missing, stale or changed: " + path.name)
    return path


def record(path):
    return native.file_record(path)


def origin(route, item, root, source, exported, count):
    """Verify capture provenance separately from review coverage or release."""
    require(isinstance(item.get("receipt"), dict), "missing native export receipt")
    receipt = local(item["receipt"], root)
    raw = receipt.read_bytes()
    require(digest(raw) == item["receipt"]["sha256"], "receipt changed during capture")
    payload = strict_json_loads(raw.decode("utf8"))
    if route == "word_vm":
        require(isinstance(item.get("request"), dict), "missing Windows Word capture request")
        request_path = local(item["request"], root)
        req = strict_json_read(request_path)
        key = render_attestation.load_key(windows_vm=True)
        require(key and render_attestation.is_vm_report(payload) and render_attestation.verify(payload, key),
                "invalid Windows Word export signature")
        vm = payload["vm_export"]
        start = datetime.fromisoformat(req["created_at"])
        end = datetime.fromisoformat(payload["created_at"])
        require(req["protocol"] == native.CAPTURE_REQUEST and req["editor"] == "word"
                and req["docx"] == payload["source_docx"] == source
                and start.tzinfo and end.tzinfo and start <= end <= datetime.now(timezone.utc)
                and vm["capture_id"] == req["capture_id"]
                and vm["request_sha256"] == item["request"]["sha256"]
                and vm["pages"] == count and all(payload["rendered_pdf"][k] == v for k, v in exported.items()),
                "Windows receipt is for a different request, PDF or DOCX")
        return {"capture_id": vm["capture_id"], "method": "windows_vm_word_export_v1",
                "editor_version": vm["word_version"], "observed_at": payload["created_at"]}
    # Independent observers use the existing WPS trust pin. The signed route is
    # essential: metadata alone cannot distinguish two native WPS PDF exports.
    observer = native._verified_observer("wps", receipt, raw)
    at = datetime.fromisoformat(payload["observed_at"])
    require(payload["protocol"] == "layout-export/v1" and payload["route"] == route
            and payload["system"] == ROUTES[route][1] and payload["operation"] == "native_pdf_export"
            and supplied(payload["editor_version"]) and supplied(payload["capture_id"])
            and payload["docx"] == source and payload["docx_sha256_after_export"] == source["sha256"]
            and payload["pdf"] == exported and type(payload["pages"]) is int and payload["pages"] == count
            and at.tzinfo and at <= datetime.now(timezone.utc), "WPS export identity or endpoint mismatch")
    snapshots = [payload[k] for k in ("open_snapshot", "export_snapshot")]
    require(snapshots[0]["sha256"] != snapshots[1]["sha256"], "reused WPS snapshots")
    rendered = []
    for shot in snapshots:
        with Image.open(local(shot, receipt.parent)) as image:
            require(image.format in {"PNG", "JPEG"}, "missing native WPS snapshot")
            rendered.append((image.size, digest(image.convert("RGBA").tobytes())))
    require(rendered[0] != rendered[1], "WPS opening and export snapshots have identical pixels")
    return {"capture_id": payload["capture_id"], "method": observer["method"],
            "editor_version": payload["editor_version"], "observed_at": payload["observed_at"],
            "signer": observer["key_id"], "snapshots": [sha for size, sha in rendered]}


def page_fingerprint(page):
    # Include nonprinting link rectangles and destinations. Render one page at
    # a time to avoid retaining a complete book's uncompressed buffers.
    pix = page.get_pixmap(dpi=DPI, alpha=False, annots=True)
    links = [tuple((k, str(v)) for k, v in sorted(link.items()) if k not in {"id", "xref"})
             for link in page.get_links()]
    return digest(canonical_json([pix.width, pix.height, digest(pix.samples_mv), links, page.get_label()]))


def affected(before, current, requested):
    require(isinstance(requested, list) and all(type(p) is int and 1 <= p <= len(current) for p in requested),
            "changed_pages requires 1-based physical pages")
    changed = {p for p in range(1, max(len(before), len(current)) + 1)
               if p > min(len(before), len(current))
               or page_fingerprint(before[p - 1]) != page_fingerprint(current[p - 1])}
    focus = changed | set(requested)
    require(focus, "no physical trial pages identified")
    nearby = {p + n for p in focus for n in (-1, 0, 1)}
    return {"changed": sorted(changed), "before": sorted(p for p in nearby if 1 <= p <= len(before)),
            "review": sorted(p for p in nearby if 1 <= p <= len(current))}


def raster(page, box=None, gray=False):
    clip = None
    if box is not None:
        require(isinstance(box, list) and len(box) == 4
                and all(type(n) in (int, float) and math.isfinite(n) for n in box), "invalid crop")
        clip = fitz.Rect(box)
        require(not clip.is_empty and page.rect.contains(clip), "crop outside visible page")
    return page.get_pixmap(dpi=DPI if clip is None else 2 * DPI, clip=clip, alpha=False,
                           colorspace=fitz.csGRAY if gray else fitz.csRGB, annots=True).tobytes("png")


def image_record(page, destination, create, box=None, gray=False):
    data = raster(page, box, gray)
    return _image_bytes(data, destination, create)


def _image_bytes(data, destination, create):
    if create:
        destination.parent.mkdir(parents=True, exist_ok=True)
        with destination.open("xb") as output:
            output.write(data)
    rec = record(destination)
    require(len(data) == rec["bytes"] and digest(data) == rec["sha256"], "page raster does not match PDF")
    return rec


def _locator(full, box, destination, create):
    """Keep the untouched full page and a separate high-contrast location frame."""
    with Image.open(full) as raw:
        marked = raw.convert("RGB")
        coordinates = [round(n * DPI / 72) for n in box]
        draw = ImageDraw.Draw(marked)
        for inset, color, width in ((13, "white", 11), (11, "#b01830", 7), (5, "black", 2)):
            x0, y0, x1, y1 = coordinates
            frame = (max(0, x0 - inset), max(0, y0 - inset),
                     min(raw.width - 1, x1 + inset), min(raw.height - 1, y1 + inset))
            draw.rectangle(frame, outline=color, width=width)
        stream = BytesIO()
        marked.save(stream, format="PNG", dpi=(DPI, DPI))
    return _image_bytes(stream.getvalue(), destination, create)


def book(job_path, folder, create):
    root = job_path.parent
    job_record = record(job_path)
    job = strict_json_read(job_path)
    require(job["mode"] in ("formal", "trial") and job["profile"] in ("generic", PERSONAL)
            and supplied(job["version"]), "expected a profile, mode and version string")
    source = record(local(job["docx"], root))
    require(Path(source["path"]).suffix.lower() == ".docx", "expected a frozen DOCX")
    with ZipFile(source["path"]) as package:
        require(package.namelist().count("word/document.xml") == 1 and "[Content_Types].xml" in package.namelist(),
                "invalid DOCX package")
        try:
            document = etree.fromstring(package.read("word/document.xml"),
                                        etree.XMLParser(resolve_entities=False, no_network=True))
        except etree.XMLSyntaxError as err:
            raise ValueError("unreadable DOCX document part") from err
        require(document.tag == native.W + "document" and document.find(native.W + "body") is not None,
                "invalid DOCX document part")
        del document
    routes = job["routes"]
    require(isinstance(routes, dict) and routes and set(routes) <= set(ROUTES), "unknown PDF route")
    trial = job["mode"] == "trial"
    required = sorted(ROUTES if job["profile"] == PERSONAL and not trial else routes)
    blockers = [r + ": missing output" for r in required if r not in routes]
    manifest = {"schema": "layout-pages/v1", "job": job_record, "mode": job["mode"],
                "profile": job["profile"], "version": job["version"], "docx": source, "dpi": DPI,
                "required_routes": required, "routes": {}, "provenance_gaps": blockers}
    seen = set()
    snapshots = set()
    used_paths = []
    if create:
        folder.mkdir(mode=0o700, parents=True, exist_ok=False)
    for route, item in sorted(routes.items()):
        pdf = local(item["pdf"], root)
        exported = record(pdf)
        used_paths.append(pdf)
        if native.paths_alias(used_paths):
            blockers.append(route + ": output file reused across routes")
        with fitz.open(pdf) as doc:
            require(doc.is_pdf and not doc.needs_pass and len(doc), "expected a readable native PDF")
            detail = {"pdf": exported, "count": len(doc), "pages": [], "origin": None}
            manifest["routes"][route] = detail
            try:
                native._pdf_origin(doc, *ROUTES[route])
                proof = origin(route, item, root, source, exported, len(doc))
                require(proof["capture_id"] not in seen, "capture ID reused across exports")
                require(not snapshots.intersection(proof.get("snapshots", [])), "screenshots reused across exports")
                snapshots.update(proof.get("snapshots", []))
                seen.add(proof["capture_id"])
                detail["origin"] = proof
            except native.ERRORS as exc:
                blockers.append(route + ": " + str(exc))
            if trial or "before_pdf" in item:
                old_file = local(item["before_pdf"], root)
                detail["before_pdf"] = record(old_file)
                if native.paths_alias([pdf, old_file]):
                    blockers.append(route + ": baseline is the same file as current output")
                with fitz.open(old_file) as old:
                    require(old.is_pdf and not old.needs_pass and len(old), "expected a readable baseline PDF")
                    try:
                        native._pdf_origin(old, *ROUTES[route])
                    except native.ERRORS as exc:
                        blockers.append(route + " baseline: " + str(exc))
                    detail["scope"] = affected(old, doc, item.get("changed_pages", [])) if trial else {
                        "before": list(range(1, len(old) + 1)), "review": list(range(1, len(doc) + 1))}
                    detail["before_pages"] = [
                        {"physical": n, "image": image_record(old[n - 1], folder / route / f"before-{n:04d}.png", create)}
                        for n in detail["scope"]["before"]]
                local(item["before_pdf"], root)
            else:
                if job.get("changes"):
                    blockers.append(route + ": missing before_pdf for declared changes")
                detail["scope"] = {"review": list(range(1, len(doc) + 1))}
            for n in detail["scope"]["review"]:
                image = image_record(doc[n - 1], folder / route / f"page-{n:04d}.png", create)
                detail["pages"].append({"version": job["version"], "route": route,
                                        "source_sha256": source["sha256"], "pdf_sha256": exported["sha256"],
                                        "physical": n, "image_sha256": image["sha256"], "image": image})
        local(item["pdf"], root)
    local(job["docx"], root)
    require(job_record == record(job_path), "job changed during rendering")
    if create:
        write_new(folder / "pages.json", manifest)
        write_new(folder / "review-starter.json", [
            {**{k: p[k] for k in BIND}, "printed": "", "reviewer": "", "status": "missing",
             "opinion": "", "checks": {}, "issues": []}
            for endpoint in manifest["routes"].values() for p in endpoint["pages"]])
    return manifest


def pin(folder, route, physical, box, output, *, gray=False, before=False):
    """Create a replayable full-page and detail pair, with optional gray conversion."""
    manifest = strict_json_read(folder / "pages.json")
    source = manifest["routes"][route]
    prefix = "before_" if before else ""
    pdf = source[prefix + "pdf"]
    full = next((p["image"] for p in source[prefix + "pages"] if p["physical"] == physical), None)
    require(full and type(physical) is int and physical > 0, "page is outside prepared scope")
    locator = output.with_name(output.stem + "-locator.png")
    require(box is not None and not locator.exists(), "provide a box and new image destinations")
    with fitz.open(local(pdf, folder)) as doc:
        page = doc[physical - 1]
        image_record(page, local(full, folder), False)
        zoom = image_record(page, output, True, box, gray)
        marked = _locator(local(full, folder), box, locator, True)
    return {"route": route, "physical": physical, "pdf_sha256": pdf["sha256"], "box": box,
            "full": full, "marked": marked, "crop": zoom, "gray": gray, "before": before}


def check_pin(item, folder, route, source, physical=None, before=False):
    prefix = "before_" if before else ""
    n = item["physical"]
    require(item["route"] == route and item["before"] is before and type(n) is int
            and (physical is None or n == physical) and type(item["gray"]) is bool, "unrelated crop")
    pdf = source[prefix + "pdf"]
    require(item["pdf_sha256"] == pdf["sha256"]
            and any(p["physical"] == n and p["image"] == item["full"] for p in source[prefix + "pages"]),
            "missing full-page evidence")
    with fitz.open(local(pdf, folder)) as doc:
        require(item["box"] is not None, "a detail crop is required")
        image_record(doc[n - 1], local(item["crop"], folder), False, item["box"], item["gray"])
        _locator(local(item["full"], folder), item["box"], local(item["marked"], folder), False)


def audit(folder, reviews, personal=False):
    saved = strict_json_read(folder / "pages.json")
    if personal:
        require(saved["profile"] == PERSONAL and saved["mode"] == "formal",
                "personal delivery requires the formal three-renderer profile")
    manifest = book(local(saved["job"], folder), folder, False)
    require(canonical_json(manifest) == canonical_json(saved), "prepared manifest or its sources have changed")
    requested = {(r, p["physical"]): p for r, e in saved["routes"].items() for p in e["pages"]}
    people, reviewed, failures, findings = defaultdict(set), set(), [], []
    entries = strict_json_read(reviews)
    require(isinstance(entries, list), "expected a review list")
    for i, entry in enumerate(entries, 1):
        try:
            key = (entry["route"], entry["physical"])
            require(type(key[1]) is int and key in requested and
                    all(entry[k] == requested[key][k] for k in BIND), "unknown page, stale version or raster")
            require(entry["status"] in STATUS, "unrecognized review status")
            if entry["status"] in ("thumbnail", "missing"):
                failures.append({"row": i, "route": key[0], "physical": key[1],
                                 "reason": entry.get("opinion") or entry["status"], "retryable": True})
                continue
            require(all(supplied(entry[k]) for k in ("printed", "reviewer", "opinion")), "missing page observation")
            checks = entry["checks"]
            require(isinstance(checks, dict) and set(checks) == set(CHECKS)
                    and all(supplied(v) for v in checks.values()), "incomplete checklist")
            issues = entry["issues"]
            require(isinstance(issues, list) and (bool(issues) == (entry["status"] != "read")),
                    "issue/uncertainty needs a full page and detail")
            for issue in issues:
                require(supplied(issue["where"]) and supplied(issue["observation"]), "unlocated opinion")
                check_pin(issue["evidence"], folder, key[0], saved["routes"][key[0]], key[1])
                if issue.get("category") == "grayscale":
                    require(issue["evidence"]["gray"], "grayscale issue needs a gray crop")
            if issues:
                findings.append({"route": key[0], "physical": key[1], "row": i, "issues": issues,
                                 "status": entry["status"]})
            people[entry["reviewer"]].add(key)
            reviewed.add(key)
        except native.ERRORS as exc:
            failures.append({"row": i, "reason": str(exc), "retryable": False})
    comparison_gaps = []
    changes = strict_json_read(Path(saved["job"]["path"])).get("changes", [])
    pairs = folder / "comparisons.json"
    comparisons = strict_json_read(pairs) if pairs.exists() else {}
    require(isinstance(changes, list) and all(supplied(k) for k in changes) and len(changes) == len(set(changes))
            and isinstance(comparisons, dict) and set(comparisons) <= set(changes), "invalid change index")
    for change in changes:
        for route in saved["required_routes"]:
            try:
                row = comparisons[change][route]
                for side in ("before", "after"):
                    check_pin(strict_json_read(local(row[side], folder)), folder,
                              route, saved["routes"][route], before=(side == "before"))
                require(supplied(row["outcome"]), "missing comparison outcome")
            except native.ERRORS as exc:
                comparison_gaps.append({"change": change, "route": route, "reason": str(exc)})
    missing = sorted(set(requested) - reviewed)
    gaps = list(saved["provenance_gaps"])
    if comparison_gaps:
        gaps.append("missing before and after evidence")
    if missing:
        gaps.append("unread physical pages")
    if any(not row["retryable"] for row in failures):
        gaps.append("invalid review entries")
    if findings:
        gaps.append("unresolved findings or uncertainty")
    return {"schema": "layout-review/v1", "status": "review" if gaps else "scope_documented",
            "mode": saved["mode"], "profile": saved["profile"], "version": saved["version"],
            "source": saved["docx"], "manifest": record(folder / "pages.json"), "reviews": record(reviews),
            "comparison_gaps": comparison_gaps, "comparisons": record(pairs) if pairs.exists() else None,
            "blockers": gaps, "requested": len(requested), "reviewed": len(reviewed), "missing": missing,
            "by_route": {r: {"available": e["count"], "requested": len(e["pages"]),
                             "reviewed": sum(k[0] == r for k in reviewed), "scope": e["scope"],
                             "origin": e["origin"]} for r, e in saved["routes"].items()},
            "by_reviewer": {k: sorted(v) for k, v in people.items()}, "rejected": failures, "findings": findings,
            "native_release": "not_assessed", "school_compliance": "not_assessed", "sync": "not_assessed"}


def readbacks(job_path):
    """Compare already downloaded files. This neither grants nor performs uploads."""
    root = job_path.parent
    job = strict_json_read(job_path)
    result = {"status": "not_checked", "artifacts": [], "gaps": [], "job": record(job_path)}
    if job.get("authorized") is not True:
        result["gaps"].append("writeback not authorized")
        return result
    files, ids = [], set()
    for name in ("docx", "worklog"):
        original = record(local(job["expected"][name], root))
        files.append(Path(original["path"]))
        for service in ("wps", "onedrive"):
            at = service + "." + name
            try:
                item = job["readbacks"][service][name]
                entry = job["original_entries"][service][name]
                require(supplied(entry) and item["entry"] == entry and (service, entry) not in ids,
                        "missing, changed or reused original entry")
                ids.add((service, entry))
                downloaded = datetime.fromisoformat(item["downloaded_at"])
                written = datetime.fromisoformat(item["written_at"])
                require(downloaded.tzinfo and written.tzinfo and written <= downloaded <= datetime.now(timezone.utc),
                        "no post-write download")
                actual = record(local(item["file"], root))
                files.append(Path(actual["path"]))
                same = all(actual[k] == original[k] for k in ("sha256", "bytes"))
                result["artifacts"].append({"endpoint": at, "expected": original, "downloaded": actual, "match": same})
                require(same, "downloaded bytes differ")
            except native.ERRORS as e:
                result["gaps"].append(at + ": " + str(e))
    if native.paths_alias(files):
        result["gaps"].append("readbacks must be independent files")
    result["status"] = "incomplete" if result["gaps"] else "local_readbacks_match"
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("prepare", "crop", "audit", "readback"):
        cmd = commands.add_parser(name)
        if name in ("prepare", "readback"):
            cmd.add_argument("job", type=Path)
        if name != "readback":
            cmd.add_argument("--folder", required=True, type=Path)
        if name == "audit":
            cmd.add_argument("--reviews", type=Path, required=True)
            cmd.add_argument("--personal-delivery", action="store_true")
        elif name == "crop":
            cmd.add_argument("--route", required=True, choices=ROUTES)
            cmd.add_argument("--physical", type=int, required=True)
            cmd.add_argument("--box", type=float, nargs=4, required=True)
            cmd.add_argument("--gray", action="store_true")
            cmd.add_argument("--before", action="store_true")
        if name != "prepare":
            cmd.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        if args.command == "prepare":
            report = book(args.job, args.folder, True)
            print("Prepared", sum(len(e["pages"]) for e in report["routes"].values()), "pages.")
            for gap in report["provenance_gaps"]:
                print(gap)
            return int(bool(report["provenance_gaps"]))
        if args.command == "audit":
            result = audit(args.folder, args.reviews, args.personal_delivery)
        elif args.command == "readback":
            result = readbacks(args.job)
        else:
            require(not args.out.exists() and args.out.suffix == ".json", "use a new .json receipt")
            result = pin(args.folder, args.route, args.physical, args.box, args.out.with_suffix(".png"),
                         gray=args.gray, before=args.before)
        write_new(args.out, result)
        return int(result.get("status") in ("review", "incomplete", "not_checked"))
    except native.ERRORS as err:
        parser.error(str(err))


if __name__ == "__main__":
    raise SystemExit(main())
