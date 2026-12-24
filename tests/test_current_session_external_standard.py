"""Current-session external evidence contract: no automatic school adoption."""
import copy
import json
import os
import sys
from pathlib import Path
from unittest.mock import patch

import pytest
from docx import Document

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import current_session as session
import requirements_engine as engine
from host_agent_bridge import _compact_runtime_context
from semantic_contract import sha256_file
from validation_budget import initialize_campaign


def make_binding(tmp_path):
    work = tmp_path / "work"
    review = work / "review" / "requirements"
    review.mkdir(parents=True)
    source = tmp_path / "synthetic-reviewed.html"
    source.write_text("synthetic only", encoding="utf-8")
    record = {
        "path": str(source), "kind": "independently_reviewed_official_html_snapshot",
        "bytes": source.stat().st_size, "sha256": sha256_file(source),
        "url": "https://std.samr.gov.cn/gb/search/gbDetailedCNF?id=4507EFE13D37CB6AE06397BE0A0A601F",
        "edition": "GB/T 7714-2025", "effective_date": "2026-07-01", "school_adoption": None,
        "registry_schema": "thesis-reviewed-external-standards/v1", "registry_sha256": "a" * 64,
    }
    runtime = {"external_current_standard": record}
    sources = {"external_current_standard": record}
    values = {
        "extraction-manifest.json": {"run_id": "fixture-run", "sources": sources, "runtime_context": runtime},
        "llm-request.json": {"runtime_context": runtime},
        "llm-request-chunks.json": [{"runtime_context": runtime}],
        "host-agent-review-manifest.json": {"runtime_context": runtime},
        "template-reconciliation.json": {"sources": sources},
    }
    for name, value in values.items():
        (review / name).write_text(json.dumps(value))
    manifest = {"run_id": "fixture-run", "requirements_extraction": {
        "manifest": str(review / "extraction-manifest.json"), "sources": sources}}
    return work, review, record, manifest, values


def test_external_context_survives_compaction_without_identity_fields(tmp_path):
    _, _, record, _, _ = make_binding(tmp_path)
    input_context = {"external_current_standard": record,
                     "official_template_reference": {"status": "extracted", "items": [{"id": "TE1"}]}}
    result = _compact_runtime_context(input_context)
    assert result["external_current_standard"] == {k: record[k] for k in
        ("kind", "url", "edition", "effective_date", "school_adoption")}
    assert result["official_template_reference"] == input_context["official_template_reference"]


def test_v5_config_is_exact_and_old_v1_remains_compatible(tmp_path):
    work, _, record, manifest, _ = make_binding(tmp_path)
    base = dict.fromkeys(session.CONFIG_KEYS)
    base["schema_version"] = "thesis-current-session/v1"
    (work / "pipeline-manifest.json").write_text(json.dumps(manifest))
    def write(cfg): (work / session.CONFIG).write_text(json.dumps(cfg))
    write(base)
    assert session.session_context(work)["config"] == base
    config = {**base, "schema_version": "thesis-current-session/v5",
              "style_template": {"path": "/synthetic/style.docx"}, "external_standard_evidence": record}
    write(config)
    assert session.session_context(work)["config"] == config
    for key in ("style_template", "external_standard_evidence"):
        tampered = copy.deepcopy(config); tampered.pop(key); write(tampered)
        with pytest.raises(ValueError): session.session_context(work)
    write({**config, "unknown": True})
    with pytest.raises(ValueError): session.session_context(work)


def test_external_binding_rejects_mismatch_in_each_packet(tmp_path):
    work, review, record, manifest, values = make_binding(tmp_path)
    with patch.object(engine, "verified_external_standard_evidence", return_value=record):
        session.verify_external_standard_binding(record, manifest, work)
        for name in values:
            p = review / name
            previous = p.read_bytes()
            p.write_text("[]")
            with pytest.raises((ValueError, TypeError, AttributeError, KeyError)): session.verify_external_standard_binding(record, manifest, work)
            p.write_bytes(previous)
        bad = copy.deepcopy(manifest)
        bad["requirements_extraction"]["sources"] = {}
        with pytest.raises(ValueError): session.verify_external_standard_binding(record, bad, work)
    with patch.object(engine, "verified_external_standard_evidence", return_value={**record, "registry_sha256":"b"*64}):
        with pytest.raises(ValueError): session.verify_external_standard_binding(record, manifest, work)


def test_formatter_command_passes_bound_external_path(tmp_path):
    work, review, record, _, _ = make_binding(tmp_path)
    (review / "merge-receipt.json").write_text(json.dumps({"merged_response_path": "synthetic.json"}))
    config = {"requirements":"/synthetic/r.docx","input":"/synthetic/in.docx",
              "style_template":{"path":"/synthetic/t.docx"},"external_standard_evidence":record}
    cmd=session.formatter_command(work,config)
    assert cmd[cmd.index("--external-standard-evidence")+1]==record["path"]


def test_real_default_entry_with_authorized_reviewed_snapshot(tmp_path):
    """Optional explicit official snapshot, never ship or fetch private inputs in CI."""
    path=os.environ.get("THESIS_TEST_REVIEWED_EXTERNAL_HTML")
    if not path:
        pytest.skip("requires caller-supplied release-reviewed exact HTML")
    external=Path(path).resolve(strict=True)
    req=tmp_path/"requirements.docx";tpl=tmp_path/"template.docx";src=tmp_path/"target.docx"
    a=Document();a.add_paragraph("参考文献著录应采用 GB/T 7714-2015。");a.save(req)
    b=Document();b.add_paragraph("参考文献著录采用 GB/T 7714-2015。");b.save(tpl)
    c=Document();c.add_paragraph("匿名合成正文");c.save(src)
    campaign=tmp_path/"campaign";initialize_campaign(campaign)
    work=tmp_path/"run"
    result=session.prepare_session(req,src,work,campaign,style_template=tpl,external_standard_evidence=external,author_task_id="anonymous-external")
    assert result["next_action"]=="semantic_response", result
    config=session.session_context(work)["config"]
    assert config["schema_version"]=="thesis-current-session/v5"
    assert result["binding"]["external_standard_sha256"]==sha256_file(external)
    record=config["external_standard_evidence"]
    assert record["school_adoption"] is None
    packet=json.loads((work/"review/requirements/llm-request-chunks.json").read_text())[0]
    assert _compact_runtime_context(packet["runtime_context"])["external_current_standard"]["school_adoption"] is None
    assert not (work/"candidate").exists()
    old=(work/session.CONFIG).read_bytes()
    bad=copy.deepcopy(config);bad.pop("external_standard_evidence");bad["schema_version"]="thesis-current-session/v2"
    (work/session.CONFIG).write_text(json.dumps(bad))
    try:
        assert session.inspect_session(work,include_checks=False)["next_action"]=="blocked"
    finally:
        (work/session.CONFIG).write_bytes(old)
    # Invalid nested JSON must give a blocked status, not an AttributeError.
    for filename, key in (("extraction-manifest.json", "sources"), ("llm-request.json", "runtime_context")):
        artifact=work/"review/requirements"/filename
        original=artifact.read_bytes()
        changed=json.loads(original);changed[key]=None
        artifact.write_text(json.dumps(changed))
        try:
            assert session.inspect_session(work,include_checks=False)["next_action"]=="blocked"
        finally:
            artifact.write_bytes(original)


def test_durable_external_binding_rejects_checkpoint_downgrade_and_registry_drift(tmp_path):
    from zipfile import ZipFile
    import hashlib
    import durable_checkpoint as cp
    case = tmp_path / "case"; case.mkdir()
    store = tmp_path / "store"; store.mkdir(mode=0o700)
    work, review, record, manifest, values = make_binding(case)
    camp=case/"campaign"; cid=initialize_campaign(camp)["campaign_id"]
    req=case/"req.docx";req.write_bytes(b"synthetic requirements")
    src=case/"target.docx";src.write_bytes(b"synthetic input")
    tpl=case/"template.docx";tpl.write_bytes(b"synthetic style template")
    registry_name="resources/reviewed-external-standards.json"
    registry={
        "schema":record["registry_schema"],
        "snapshots":[{k:v for k,v in record.items() if k not in {"path","registry_schema","registry_sha256"}}],
    }
    registry_bytes=(json.dumps(registry,sort_keys=True)+"\n").encode()
    record["registry_sha256"]=hashlib.sha256(registry_bytes).hexdigest()
    code_sha=hashlib.sha256((registry_name+"\0"+record["registry_sha256"]+"\n").encode()).hexdigest()
    # The fixture registry is included in and bound to the exact synthetic runtime.
    runtime=case/"runtime.zip"
    with ZipFile(runtime,"w") as z:
        z.writestr(registry_name,registry_bytes)
        z.writestr("bundle-manifest.json",json.dumps({"schema_version":"thesis-skill-bundle/v1",
            "name":"thesis-latex2docx","files":[{"path":registry_name,"sha256":record["registry_sha256"],"size":len(registry_bytes)}]}))
    manifest.update(inputs={"source":{"path":str(src),"sha256":sha256_file(src)},
        "requirements":{"path":str(req),"sha256":sha256_file(req)}},
        code_fingerprint={"sha256":code_sha,"files":[{"path":registry_name,"sha256":record["registry_sha256"],"bytes":len(registry_bytes)}]})
    cfg={"schema_version":"thesis-current-session/v5","campaign_id":cid,"campaign":str(camp),
         "run_id":"fixture-run","input":str(src),"requirements":str(req),"code_sha256":code_sha,
         "style_template":{"path":str(tpl),"sha256":sha256_file(tpl)},"external_standard_evidence":record}
    def write():
        (work/session.CONFIG).write_text(json.dumps(cfg))
        (work/"pipeline-manifest.json").write_text(json.dumps(manifest))
        for name,value in values.items():(review/name).write_text(json.dumps(value))
    def plan():
        return cp.make_plan(case,store,camp,work,runtime,cid,"fixture-run",sha256_file(runtime),())
    write(); original_plan=plan()
    assert Path(record["path"]).name in original_plan["selection"]
    files,_=cp.collect(original_plan)
    ledger=(camp/"validation-budget.json").read_bytes()
    assert cp.check_bindings(original_plan,ledger,files)==code_sha
    cfg.pop("external_standard_evidence");cfg["schema_version"]="thesis-current-session/v2";write()
    with pytest.raises(ValueError):plan()
    with pytest.raises(ValueError):cp.check_bindings(original_plan,ledger,files)
    cfg["external_standard_evidence"]=record;cfg["schema_version"]="thesis-current-session/v5"
    record["registry_sha256"]="a"*64;write()
    with pytest.raises(ValueError):cp.check_bindings(original_plan,ledger,files)
