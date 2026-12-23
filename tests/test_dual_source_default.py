"""Two distinct school inputs must remain bound through the ordinary workflow."""
import json
from pathlib import Path
import subprocess
import sys
from docx import Document
from docx.shared import Pt
import pytest

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from current_session import prepare_session,inspect_session
from validation_budget import initialize_campaign
from semantic_contract import sha256_file,sha256_json
from session_review import issue_review,import_review
from host_agent_bridge import compact_model_packet


def make_sources(tmp_path):
    req=tmp_path/'requirements.docx'; style=tmp_path/'template.docx'; inp=tmp_path/'thesis.docx'
    d=Document();d.add_paragraph('正文采用宋体小四号。');d.save(req)
    d=Document();p=d.add_paragraph('第1章 样例',style='Heading 1');p.runs[0].font.size=Pt(16)
    d.sections[0].left_margin=Pt(80);d.save(style)
    d=Document();d.add_paragraph('第1章 合成正文',style='Heading 1');d.add_paragraph('匿名内容');d.save(inp)
    campaign=tmp_path/'campaign';initialize_campaign(campaign)
    return req,style,inp,campaign


def test_default_cli_requires_explicit_school_source_mode(tmp_path):
    result=subprocess.run([sys.executable,str(ROOT/'scripts/current_session.py'),'run',
        str(tmp_path/'requirements.docx'),str(tmp_path/'thesis.docx'),
        '--work-dir',str(tmp_path/'work'),'--campaign',str(tmp_path/'campaign')],
        text=True,capture_output=True)
    assert result.returncode==2 and '--style-template' in result.stderr and '--requirements-only' in result.stderr
    assert not (tmp_path/'work').exists()


def test_real_prepare_pins_both_sources_and_exposes_template_to_model(tmp_path):
    req,style,inp,campaign=make_sources(tmp_path)
    work=tmp_path/'work'
    status=prepare_session(req,inp,work,campaign,style_template=style,author_task_id='synthetic-author')
    assert status['next_action']=='semantic_response'
    assert status['binding']['official_template_sha256']==sha256_file(style)
    assert status['binding']['requirements_sha256']==sha256_file(req)
    review=work/'review/requirements'
    request=json.loads((review/'llm-request.json').read_text())
    ref=request['runtime_context']['official_template_reference']
    assert ref['source_sha256']==sha256_file(style)
    assert any(i.get('property')=='margins_pt.left' and i.get('value')==80 for i in ref['items'])
    chunks=json.loads((review/'llm-request-chunks.json').read_text())
    # The original artifact and its whole template source survive fresh review.
    assert chunks and all(c['runtime_context']['official_template_reference']==ref for c in chunks)
    compact=compact_model_packet(chunks[0])
    assert compact['runtime_context']['official_template_reference']['items']==ref['items']
    assert status['binding']['template_evidence_sha256']==sha256_file(review/'template-evidence.json')
    assert status['binding']['template_reconciliation_sha256']==sha256_file(review/'template-reconciliation.json')
    original=(work/'current-session.json').read_bytes()
    config=json.loads(original);config.pop('style_template');config['schema_version']='thesis-current-session/v1'
    (work/'current-session.json').write_text(json.dumps(config))
    assert 'official_template_changed_or_unbound' in inspect_session(work)['blocked_reasons']
    (work/'current-session.json').write_bytes(original)
    evidence=review/'template-evidence.json';original_evidence=evidence.read_bytes()
    evidence.write_bytes(original_evidence+b' ')
    assert 'official_template_changed_or_unbound' in inspect_session(work)['blocked_reasons']
    # Even if the pipeline top level is adjusted to match substituted evidence,
    # the frozen extraction receipt and request must reject the replacement.
    payload=json.loads(original_evidence);payload['items']=[];evidence.write_text(json.dumps(payload))
    manifest_path=work/'pipeline-manifest.json'
    manifest=json.loads(manifest_path.read_text());manifest['template_evidence']['sha256']=sha256_file(evidence)
    manifest_path.write_text(json.dumps(manifest))
    assert 'official_template_changed_or_unbound' in inspect_session(work)['blocked_reasons']


def test_same_artifact_cannot_be_both_written_and_template(tmp_path):
    req,style,inp,campaign=make_sources(tmp_path);copied=tmp_path/'copy.docx';copied.write_bytes(req.read_bytes())
    with pytest.raises(ValueError,match='distinct source roles'):
        prepare_session(req,inp,tmp_path/'work',campaign,style_template=copied)
    assert not (tmp_path/'work').exists()


def test_single_source_mode_does_not_promote_thesis_to_official(tmp_path):
    req,style,inp,campaign=make_sources(tmp_path)
    work=tmp_path/'work';status=prepare_session(req,inp,work,campaign)
    assert status['next_action']=='semantic_response' and 'official_template_sha256' not in status['binding']
    manifest=json.loads((work/'pipeline-manifest.json').read_text())
    assert manifest['inputs']['official_template_source']=='not_supplied'
    assert manifest['inputs']['official_template_evidence'] is None


def test_review_requires_template_and_both_derived_records(tmp_path):
    req,style,inp,campaign=make_sources(tmp_path);work=tmp_path/'work'
    prepare_session(req,inp,work,campaign,style_template=style,author_task_id='author')
    # Synthetic protocol fixture: simulate the generation-phase manifest receipt,
    # without representing this dummy candidate or reconciliation as production.
    manifest_path=work/'pipeline-manifest.json'
    manifest=json.loads(manifest_path.read_text())
    # Use the actual deterministic two-source reconciliation engine in its
    # synthetic rule-only mode, separate from the prepared immutable packets.
    execution=work/'execution/requirements';execution.mkdir(parents=True)
    result=subprocess.run([sys.executable,str(ROOT/'scripts/requirements_engine.py'),
        str(req),'--out',str(execution),'--analysis-mode','rule_only',
        '--structure-docx',str(inp),'--official-template-evidence-docx',str(style)],text=True,capture_output=True)
    assert result.returncode==0,result.stderr
    # This is a review-protocol fixture, not an actual completed candidate
    # generation: reuse the original prepared request, with exact dual-source
    # observation projection, in the synthetic execution-stage receipt.
    extraction_path=execution/'extraction-manifest.json'
    extraction=json.loads(extraction_path.read_text());extraction['run_id']=manifest['run_id']
    extraction_path.write_text(json.dumps(extraction))
    (execution/'llm-request.json').write_bytes((work/'review/requirements/llm-request.json').read_bytes())
    for key in ('template_evidence','template_reconciliation'):
        manifest[key]=extraction[key]
        manifest['requirements_extraction'][key]=extraction[key]
    manifest['requirements_extraction']['manifest']=str(extraction_path)
    output=work/'fixture.docx';output.write_bytes(inp.read_bytes())
    manifest['output']=str(output);manifest['output_artifact']={'sha256':sha256_file(output)}
    manifest_path.write_text(json.dumps(manifest))
    task=issue_review(work,'source_format')
    artifacts={a['path']:a['sha256'] for a in task['artifacts']}
    assert artifacts['sources/official-word-template.docx']==sha256_file(style)
    assert artifacts['sources/template-evidence.json']==manifest['template_evidence']['sha256']
    assert artifacts['sources/template-reconciliation.json']==manifest['template_reconciliation']['sha256']
    obs={'schema_version':'thesis-internal-review/v1','task_id':task['task_id'],'role':task['role'],
         'binding':task['binding'],'artifact_manifest_sha256':task['artifact_manifest_sha256'],
         'reviewer_task_id':'independent-reviewer','verdict':'PASS','findings':[],
         'read_artifacts':[{'path':a['path'],'sha256':a['sha256'],'method':'file_read'}
                           for a in task['artifacts'] if a['path']!='sources/official-word-template.docx'],
         'source_kind':'fixture','result_text':'synthetic fixture'}
    assert import_review(work,task['task_id'],obs)['status']=='pending_artifact_review'
    # A forged inventory that drops template artifacts cannot be used either.
    task_path=work/'session-reviews'/task['task_id']/'task.json'
    task['artifacts']=[a for a in task['artifacts'] if a['path']!='sources/official-word-template.docx']
    task['artifact_manifest_sha256']=sha256_json(task['artifacts']);task_path.write_text(json.dumps(task))
    obs['artifact_manifest_sha256']=task['artifact_manifest_sha256']
    with pytest.raises(ValueError,match='dual-source review artifact'):
        import_review(work,task['task_id'],obs)
