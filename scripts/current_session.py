#!/usr/bin/env python3
"""Thin current-conversation adapter over the existing authoritative pipeline."""
from __future__ import annotations
import argparse
from contextlib import redirect_stdout, redirect_stderr
import io
from pathlib import Path
import subprocess
import sys
from semantic_contract import strict_json_read, strict_json_dumps, sha256_file, sha256_json
from validation_budget import atomic_json, read_budget, reserve_operation, record_operation
ROOT=Path(__file__).resolve().parents[1]
CONFIG='current-session.json'
PACKETS=('extraction-manifest.json','host-agent-review-manifest.json','llm-request.json','llm-request-chunks.json')
CONFIG_KEYS={'schema_version','campaign','campaign_id','author_task_id','requirements','input','run_id','code_sha256','packet_hashes'}


def template_record(path: Path) -> dict:
    path=Path(path).resolve(strict=True)
    if not path.is_file() or path.suffix.lower()!='.docx':
        raise ValueError('style template must be a readable DOCX file')
    return {'path':str(path),'bytes':path.stat().st_size,'sha256':sha256_file(path)}


def verify_template_binding(record: dict, manifest: dict) -> dict:
    """Verify the official template and both derived evidence receipts, not a baseline alias."""
    inputs=manifest['inputs']
    if (not isinstance(record,dict) or set(record)!={'path','bytes','sha256'}
        or template_record(Path(record['path']))!=record
        or inputs.get('style_template')!=record
        or inputs.get('official_template_evidence')!=record
        or inputs.get('official_template_source')!='style_template'
        or inputs.get('baseline_authority')!='official_template_evidence'):
        raise ValueError('official style template bytes or provenance changed')
    if record['sha256'] in {inputs['requirements']['sha256'],inputs['source']['sha256']}:
        raise ValueError('written requirements, official template and thesis must be distinct source roles')
    stage=manifest['requirements_extraction']
    extraction_path=Path(stage['manifest']).resolve(strict=True)
    extraction=strict_json_read(extraction_path)
    stage_dir=extraction_path.parent
    if extraction.get('run_id')!=manifest.get('run_id') or extraction.get('source_sha256')!=inputs['requirements']['sha256']:
        raise ValueError('official template extraction stage identity changed')
    work=stage_dir.parent.parent
    if stage_dir not in (work/'review/requirements',work/'execution/requirements'):
        raise ValueError('official template extraction stage location invalid')
    receipts={}
    for name in ('template_evidence','template_reconciliation'):
        receipt=manifest[name]
        path=Path(receipt['path']).resolve(strict=True)
        if path!=stage_dir/(name.replace('_','-')+'.json') or receipt!=stage.get(name) or receipt!=extraction.get(name):
            raise ValueError('official template receipt differs from extraction stage')
        if not path.is_file() or sha256_file(path)!=receipt['sha256']:
            raise ValueError('official template evidence/reconciliation bytes changed')
        payload=strict_json_read(path)
        if payload.get('status')!=receipt.get('status'):
            raise ValueError('official template report status changed')
        source=(payload.get('source') if name=='template_evidence'
                else payload.get('sources',{}).get('official_template_source'))
        if not isinstance(source,dict) or any(source.get(k)!=v for k,v in record.items()):
            raise ValueError('official template report source identity changed')
        if name=='template_evidence':
            if payload.get('status')!='extracted':
                raise ValueError('official template extraction not completed')
            from template_reconciliation import template_review_reference
            projection=template_review_reference(payload)
            # The original review request is immutable in current-session
            # packet_hashes; the execution stage must still cite that projection.
            for request_path in {stage_dir/'llm-request.json',work/'review/requirements/llm-request.json'}:
                request=strict_json_read(request_path)
                if request.get('runtime_context',{}).get('official_template_reference')!=projection:
                    raise ValueError('official template observations differ from frozen semantic request')
        if name=='template_reconciliation':
            written=payload.get('sources',{}).get('requirements_source')
            if not isinstance(written,dict) or written.get('sha256')!=inputs['requirements']['sha256']:
                raise ValueError('reconciliation does not bind the written requirements')
            target=payload.get('sources',{}).get('structure_source')
            if not isinstance(target,dict) or target.get('sha256')!=inputs['structure_source']['sha256']:
                raise ValueError('reconciliation does not bind the target thesis structure')
            if payload.get('status') not in {'pending_semantic_review','reconciled','conflict','needs_clarification'}:
                raise ValueError('two-source reconciliation missing')
        receipts[name]=receipt
    return receipts


def verify_external_standard_binding(record: dict, manifest: dict, work: Path) -> None:
    """Check the reviewed snapshot and every authoritative packet binding."""
    from requirements_engine import verified_external_standard_evidence
    if not isinstance(record, dict) or not isinstance(record.get('path'), str):
        raise ValueError('external standard evidence record missing')
    if verified_external_standard_evidence(Path(record['path'])) != record:
        raise ValueError('external standard evidence file or registry changed')
    stage = manifest['requirements_extraction']
    extraction_path = Path(stage['manifest']).resolve(strict=True)
    review = work / 'review/requirements'
    stage_dir = extraction_path.parent
    if stage_dir not in (review, work / 'execution/requirements'):
        raise ValueError('external evidence extraction stage location invalid')
    if stage.get('sources', {}).get('external_current_standard') != record:
        raise ValueError('external evidence pipeline manifest differs')
    def bound(value, key):
        return isinstance(value, dict) and isinstance(value.get(key), dict) and value[key].get('external_current_standard') == record
    for directory in {review, stage_dir}:
        extraction = strict_json_read(directory / 'extraction-manifest.json')
        if (not isinstance(extraction, dict) or extraction.get('run_id') != manifest['run_id']
                or not bound(extraction, 'sources') or not bound(extraction, 'runtime_context')):
            raise ValueError('external evidence extraction binding differs')
        if not bound(strict_json_read(directory / 'llm-request.json'), 'runtime_context'):
            raise ValueError('external evidence request binding differs')
        if not bound(strict_json_read(directory / 'template-reconciliation.json'), 'sources'):
            raise ValueError('external evidence reconciliation binding differs')
    chunks = strict_json_read(review / 'llm-request-chunks.json')
    host_manifest = strict_json_read(review / 'host-agent-review-manifest.json')
    if (not isinstance(chunks, list) or not chunks
            or any(not bound(c, 'runtime_context') for c in chunks)
            or not bound(host_manifest, 'runtime_context')):
        raise ValueError('external evidence packet binding differs')


def overlay_record(path: Path) -> dict:
    path=Path(path).resolve(strict=True)
    if not path.is_file() or path.suffix.lower() not in {'.yaml','.yml'}:
        raise ValueError('TeX overlay must be a readable YAML file')
    return {'path':str(path),'bytes':path.stat().st_size,'sha256':sha256_file(path)}


def verify_overlay_binding(record: dict, manifest: dict) -> None:
    if (not isinstance(record,dict) or set(record)!={'path','bytes','sha256'}
        or overlay_record(Path(record['path']))!=record
        or manifest['inputs'].get('tex_overlay')!=record):
        raise ValueError('TeX overlay bytes or pipeline binding changed')
    conversion=manifest['conversion_manifest']
    path=Path(conversion['path'])
    if sha256_file(path)!=conversion['sha256']:
        raise ValueError('conversion manifest changed')
    payload=strict_json_read(path)
    consumed=payload['sources']['input_config']
    from article_number_projection import bound_sources, requested
    sources=bound_sources(payload, authority=manifest.get('article_number_authority'), inputs=manifest['inputs'],
                          expected_docx=path.with_name('source.docx'))
    if sources and any(manifest['intermediate_docx'][k] != payload['artifact'][k] for k in ('path','sha256')):
        raise ValueError('article projection does not bind the saved intermediate')
    if bool(sources)!=requested(Path(record['path'])):
        raise ValueError('article number projection missing or unexpected')
    if consumed!={key:record[key] for key in ('path','sha256')}:
        raise ValueError('converter did not consume the pinned TeX overlay')


def current_code_sha256() -> str:
    from thesis_format_pipeline import runtime_code_fingerprint
    return runtime_code_fingerprint()['sha256']


def session_context(work_dir: Path) -> dict:
    work=Path(work_dir).resolve();config=strict_json_read(work/CONFIG)
    if not isinstance(config,dict):raise ValueError('invalid session configuration')
    version=config.get('schema_version')
    valid={'thesis-current-session/v1':CONFIG_KEYS,'thesis-current-session/v2':CONFIG_KEYS|{'style_template'}}
    keys=set(config)
    if version=='thesis-current-session/v5':
        required=CONFIG_KEYS|{'style_template','external_standard_evidence'}
        if not required<=keys or keys-required-{'source_evidence','tex_overlay'}:
            raise ValueError('invalid external-standard session')
    elif version=='thesis-current-session/v4':
        required=CONFIG_KEYS|{'tex_overlay'}
        if not required<=keys or keys-required-{'style_template','source_evidence'}:
            raise ValueError('invalid TeX-overlay session')
    elif version=='thesis-current-session/v3':
        allowed=CONFIG_KEYS|{'source_evidence'}
        if keys not in (allowed,allowed|{'style_template'}): raise ValueError('invalid source-evidence session')
    elif version not in valid or keys!=valid[version]:
        raise ValueError('invalid session configuration')
    return {'work':work,'config':config,'manifest':strict_json_read(work/'pipeline-manifest.json')}




def _current_pipeline_stage(command: list[str], label: str, *, timeout: int) -> int:
    """Execute only the deterministic pipeline inline; its leaf stages own timeouts.

    The legacy wrapper protocol supplies a whole-pipeline timeout. Do not impose
    that extra deadline here: leaf subprocesses already own their process groups
    and deadlines, so an outer kill would orphan independently grouped children.
    """
    if len(command)<2 or command[0]!=sys.executable or Path(command[1]).resolve()!=ROOT/'scripts/thesis_format_pipeline.py':
        raise ValueError('current-session executor accepts the deterministic pipeline only')
    from thesis_format_pipeline import main as deterministic_main
    if '--prepare-semantic-review-only' in command[2:]:
        return deterministic_main(command[2:], current_session_preflight=True)
    return deterministic_main(command[2:])


def _invoke_pipeline(command: list[str]) -> subprocess.CompletedProcess:
    """Let the existing stage runner own deadlines and process-group cleanup.

    Do not place a shorter subprocess timeout around a wrapper whose children
    own separate process groups. Run that thin wrapper in this process instead.
    """
    from thesis_format import main as pipeline_main
    stdout,stderr=io.StringIO(),io.StringIO()
    with redirect_stdout(stdout),redirect_stderr(stderr):
        try:
            returncode=pipeline_main(command[2:],stage_executor=_current_pipeline_stage)
        except SystemExit as exc:
            returncode=exc.code if isinstance(exc.code,int) else 2
            if not isinstance(exc.code,int):print(str(exc.code),file=stderr)
    return subprocess.CompletedProcess(command,returncode,stdout.getvalue(),stderr.getvalue())


def prepare_session(requirements: Path,input: Path,work_dir: Path,campaign: Path,*,author_task_id: str | None=None,style_template: Path | None=None,source_evidence_contract: Path | None=None,tex_overlay: Path | None=None,external_standard_evidence: Path | None=None) -> dict:
    requirements,input,work,campaign=(Path(p).resolve() for p in (requirements,input,work_dir,campaign))
    if work.exists():raise ValueError('existing work directory must use resume; never overwrite it')
    budget=read_budget(campaign)
    template=template_record(style_template) if style_template is not None else None
    if template and template['sha256'] in {sha256_file(requirements),sha256_file(input)}:
        raise ValueError('written requirements, official template and thesis must be distinct source roles')
    from requirements_engine import verified_external_standard_evidence
    external=verified_external_standard_evidence(external_standard_evidence)
    if external and not template:raise ValueError('external standard evidence requires an actual official style template')
    overlay=overlay_record(tex_overlay) if tex_overlay is not None else None
    if overlay and input.suffix.lower()!='.tex':
        raise ValueError('TeX overlay requires TeX input')
    for source in (requirements,input)+tuple(Path(record['path']) for record in (template,overlay,external) if record):
        if not source.is_file():raise ValueError(f'missing source: {source}')
        if work==source or work in source.parents:raise ValueError('sources must remain outside work directory')
    command=[sys.executable,str(ROOT/'scripts/thesis_format.py'),str(requirements),str(input),'--work-dir',str(work)]
    if template:command+=['--style-template',template['path']]
    if external:command+=['--external-standard-evidence',external['path']]
    if overlay:command+=['--tex-overlay',overlay['path']]
    result=_invoke_pipeline(command)
    if result.returncode:raise ValueError(f'preparation failed ({result.returncode}); retain {work} for diagnosis: {result.stderr[-1500:]} {result.stdout[-1500:]}')
    manifest=strict_json_read(work/'pipeline-manifest.json');review=work/'review/requirements'
    config={'schema_version':'thesis-current-session/v1','campaign':str(campaign),'campaign_id':budget['campaign_id'],
            'author_task_id':author_task_id,'requirements':str(requirements),'input':str(input),
            'run_id':manifest['run_id'],'code_sha256':current_code_sha256(),
            'packet_hashes':{name:sha256_file(review/name) for name in PACKETS}}
    if template:
        verify_template_binding(template,manifest)
        config.update(schema_version='thesis-current-session/v2',style_template=template)
    if source_evidence_contract is not None:
        contract=Path(source_evidence_contract).resolve(strict=True)
        if input.suffix.lower()!='.tex' or work in contract.parents:
            raise ValueError('source-evidence contract requires external TeX source evidence')
        config.update(schema_version='thesis-current-session/v3',
                      source_evidence={'path':str(contract),'sha256':sha256_file(contract),
                                       'conversion_sha256':manifest['conversion_manifest']['sha256']})
        from source_review_inventory import session_source_inventory
        session_source_inventory(work,config,manifest)
    if overlay:
        verify_overlay_binding(overlay,manifest)
        config.update(schema_version='thesis-current-session/v4',tex_overlay=overlay)
    if external:
        verify_external_standard_binding(external,manifest,work)
        config.update(schema_version='thesis-current-session/v5',external_standard_evidence=external)
    atomic_json(work/CONFIG,config)
    return inspect_session(work)


def inspect_session(work_dir: Path, *, include_checks: bool=True) -> dict:
    status={'schema_version':'thesis-session-status/v1','binding':None,'next_action':'blocked','blocked_reasons':[],
            'internal_review':{'status':'not_verified'},'native_checks':{'wps':{'status':'not_verified'}},
            'word_release':{'status':'not_verified'},'budgets':None,
            'submission_ready':False,'provider_model_verified':False,'independent_review_verified':False}
    try:
        ctx=session_context(work_dir);work,config,manifest=ctx['work'],ctx['config'],ctx['manifest'];review=work/'review/requirements'
        source_records=manifest['inputs'];reasons=status['blocked_reasons']
        for field,record_name in (('requirements','requirements'),('input','source')):
            record=source_records[record_name];path=Path(config[field])
            if str(path)!=record['path'] or not path.is_file() or sha256_file(path)!=record['sha256']:reasons.append(f'{field}_bytes_changed')
        official_receipts=None
        if 'style_template' in config or source_records.get('official_template_source')=='style_template' or source_records.get('official_template_evidence') is not None:
            try:official_receipts=verify_template_binding(config['style_template'],manifest)
            except (OSError,ValueError,KeyError,TypeError,AttributeError):reasons.append('official_template_changed_or_unbound')
        external_record=config.get('external_standard_evidence')
        external_bound=None
        def object_field(value, key):
            if not isinstance(value, dict) or not isinstance(value.get(key, {}), dict):
                raise ValueError('invalid external-evidence packet shape')
            return value.get(key, {})
        stage_has_external=object_field(object_field(manifest,'requirements_extraction'),'sources').get('external_current_standard') is not None
        review_extract=strict_json_read(review/'extraction-manifest.json')
        review_request=strict_json_read(review/'llm-request.json')
        review_has_external=object_field(review_extract,'sources').get('external_current_standard') is not None or object_field(review_request,'runtime_context').get('external_current_standard') is not None
        if external_record is not None or stage_has_external or review_has_external:
            try:
                if 'style_template' not in config or external_record is None:
                    raise ValueError('external evidence missing from current session')
                verify_external_standard_binding(external_record,manifest,work)
                external_bound=external_record
            except (OSError,ValueError,KeyError,TypeError,AttributeError):
                reasons.append('external_standard_changed_or_unbound')
        if 'tex_overlay' in config or source_records.get('tex_overlay') is not None:
            try:verify_overlay_binding(config['tex_overlay'],manifest)
            except (OSError,ValueError,KeyError,TypeError):reasons.append('tex_overlay_changed_or_unbound')
        if 'source_evidence' in config:
            try:
                from source_review_inventory import session_source_inventory
                session_source_inventory(work,config,manifest)
            except (OSError,ValueError,KeyError,TypeError):
                reasons.append('source_review_evidence_changed_or_unverified')
        if config['run_id']!=manifest.get('run_id'):reasons.append('run_identity_changed')
        if current_code_sha256()!=config['code_sha256'] or manifest.get('code_fingerprint',{}).get('sha256')!=config['code_sha256']:reasons.append('code_changed')
        status['budgets']=read_budget(Path(config['campaign']))
        if status['budgets']['campaign_id']!=config['campaign_id']:reasons.append('campaign_changed')
        for name in PACKETS:
            if not (review/name).is_file() or sha256_file(review/name)!=config['packet_hashes'].get(name):reasons.append(f'packet_changed:{name}')
        output=Path(manifest['output']);candidate_sha=None
        if output.is_file():
            candidate_sha=sha256_file(output)
            if manifest.get('output_artifact',{}).get('sha256')!=candidate_sha:reasons.append('candidate_bytes_unbound_or_changed')
        status['binding']={'run_id':config['run_id'],'requirements_sha256':source_records['requirements']['sha256'],
                           'input_sha256':source_records['source']['sha256'],'code_sha256':config['code_sha256'],'candidate_sha256':candidate_sha}
        if external_bound:
            status['binding'].update(external_standard_sha256=external_bound['sha256'],
                                     external_standard_registry_sha256=external_bound['registry_sha256'])
        if official_receipts:
            status['binding'].update(official_template_sha256=config['style_template']['sha256'],
                                     template_evidence_sha256=official_receipts['template_evidence']['sha256'],
                                     template_reconciliation_sha256=official_receipts['template_reconciliation']['sha256'])
            if candidate_sha and official_receipts['template_reconciliation']['status'] in {'pending_semantic_review','needs_clarification'}:
                reasons.append('official_template_reconciliation_pending')
        if reasons:return status
        if candidate_sha:
            from separated_delivery import inspect_paper
            status['delivery']=inspect_paper(output)
            status['delivery']['next_action']='export_and_verify_separate_review_package'
            status['next_action']='independent_review'
            if include_checks:
                status['toc']=toc_routing(output)
                from session_review import evaluate_reviews
                status['internal_review']=evaluate_reviews(work)
                from native_acceptance import evaluate_acceptance
                native=evaluate_acceptance(work)
                status['native_checks']=native['native_checks']
                if status['internal_review']['status']=='host_observed_scoped':
                    status['next_action']='complete_scoped' if native['native_checks']['wps']['status']=='pass_scoped' else 'native_acceptance'
            return status
        if manifest.get('status') not in {'host_review_required','semantic_review_request_ready'}:
            reasons.append('pipeline_not_ready:'+str(manifest.get('status')));return status
        packet_manifest=strict_json_read(review/'host-agent-review-manifest.json')
        from requirements_engine import validate_host_review_chunk_source_projection
        validate_host_review_chunk_source_projection(strict_json_read(review/'llm-request.json'),strict_json_read(review/'llm-request-chunks.json'),packet_manifest)
        response_names=packet_manifest['response_files']
        for name in response_names:
            path=(review/name).resolve()
            if review.resolve() not in path.parents:raise ValueError('response path escapes packet directory')
        missing=[name for name in response_names if not (review/name).is_file()]
        status['semantic_task']={'review_dir':str(review),'missing_responses':missing}
        if missing:status['next_action']='semantic_response'
        elif not (review/'merge-receipt.json').is_file():status['next_action']='merge_response'
        else:
            receipt=strict_json_read(review/'merge-receipt.json')
            from offline_review_receipt import validate_offline_merge_receipt
            validate_offline_merge_receipt(response_path=Path(receipt['merged_response_path']),receipt_path=review/'merge-receipt.json',extraction_manifest=strict_json_read(review/'extraction-manifest.json'),work=work)
            if manifest['status']=='host_review_required':
                status['next_action']='prepare_semantic_review'
            else:
                request=read_semantic_request(work,config,manifest)
                status['semantic_review_request']={'path':str(semantic_request_path(work)),
                                                   'checks':len(request['checks'])}
                status['next_action']='generate_candidate'
    except (ValueError,KeyError,TypeError,OSError) as exc:
        status['blocked_reasons'].append(str(exc));status['next_action']='blocked'
    return status



def toc_routing(candidate: Path) -> dict:
    """Read-only native-refresh routing, not pagination proof or a field update."""
    import re
    from zipfile import ZipFile
    from lxml import etree
    from toc_materializer import _effective_page_numbering, NS
    with ZipFile(candidate) as archive:
        members = {name: archive.read(name) for name in archive.namelist()}
    root = etree.fromstring(members['word/document.xml'], parser=etree.XMLParser(resolve_entities=False, no_network=True))
    from types import SimpleNamespace
    from toc_refresh import collect_field_ranges, flatten_fields, toc_cache_state
    body = root.find('w:body', NS)
    if body is None:
        return {'toc_action': 'native_refresh_required', 'reasons': ['Missing document body; field scope cannot be established.']}
    # Word may split an opcode over several instrText nodes. Parse each
    # complete field rather than matching a token inside an arbitrary argument.
    fields, malformed = collect_field_ranges(SimpleNamespace(_element=SimpleNamespace(body=body)))
    simple_instructions = body.xpath('.//w:fldSimple/@w:instr', namespaces=NS)
    parsed_fields = list(flatten_fields(fields))
    has_toc = any(field['opcode'] == 'TOC' for field in parsed_fields) or any(
        re.match(r'\s*TOC(?:\s|$)', text, re.I) for text in simple_instructions)
    # Simple TOCs are handled by the existing materializer eligibility gates.
    # Other malformed fields cannot establish that no dynamic TOC is present.
    structural_errors = set(malformed) - {'simple_toc_field_not_supported'}
    # A complete PAGE/REF/etc. field may legitimately omit its cached result
    # and separator. The mutation-oriented parser flags that as incomplete,
    # but its known opcode still proves this document has no TOC.
    if not has_toc and parsed_fields and all(field['opcode'] for field in parsed_fields):
        structural_errors.discard('incomplete_field')
    structural_errors = sorted(structural_errors)
    if structural_errors:
        return {'toc_action': 'native_refresh_required',
                'reasons': ['Field structure unresolved: ' + ', '.join(structural_errors)]}
    if not has_toc:
        return {'toc_action': 'not_present', 'reasons': []}
    cache_states = [toc_cache_state(field) for field in parsed_fields if field['opcode'] == 'TOC']
    if not cache_states:
        cache_states = ['unresolved']
    reasons = []
    try:
        _effective_page_numbering(root, members)
    except ValueError as exc:
        reasons.append(str(exc))
    if root.xpath('.//w:object | .//w:drawing | .//w:pict', namespaces=NS):
        reasons.append('Complex embedded or drawing objects require native pagination observation.')
    return {'toc_action': 'native_refresh_required' if reasons else 'safe_subset_eligible',
            'reasons': reasons, 'toc_cache_states': cache_states,
            'page_numbers_only_eligible': all(state == 'entry_cache_present' for state in cache_states),
            'bootstrap_required': 'empty' in cache_states, 'scope': 'Eligibility only; existing materializer source and geometry gates still apply. No renderer called.'}


def next_action(work_dir: Path) -> dict:
    result=inspect_session(work_dir)
    return {'next_action':result['next_action'],'blocked_reasons':result['blocked_reasons'],'binding':result['binding']}


def resume_session(work_dir: Path) -> dict:
    # Deliberately read-only. Pending tasks and uncertain side effects are not reissued.
    return inspect_session(work_dir)


def semantic_request_path(work: Path) -> Path:
    return work/'application/semantic-review-request-only.json'


def read_semantic_request(work: Path, config: dict, manifest: dict) -> dict:
    path=semantic_request_path(work)
    record=manifest.get('semantic_request_record')
    if (manifest.get('semantic_request_only') is not True
        or not isinstance(record,dict) or path.resolve()!=path
        or str(path)!=record.get('path') or not path.is_file()
        or sha256_file(path)!=record.get('sha256')):
        raise ValueError('semantic request evidence missing or changed')
    envelope=strict_json_read(path)
    request=envelope.get('request') if isinstance(envelope,dict) else None
    if (not isinstance(request,dict)
        or envelope.get('protocol')!='thesis-semantic-request-only/v1'
        or envelope.get('candidate_generated') is not False
        or envelope.get('submission_ready') is not False
        or envelope.get('code_fingerprint_sha256')!=config['code_sha256']
        or request.get('run_id')!=config['run_id']
        or request.get('case_id')!=(manifest.get('case_id') or 'standalone')
        or request.get('protocol')!='native_semantic_content_review_v1'
        or not isinstance(request.get('checks'),list)
        or envelope.get('request_sha256')!=sha256_json(request)):
        raise ValueError('semantic request has incorrect phase, identity, or content binding')
    application=Path(manifest['application_input'])
    spec=Path(manifest['format_spec_record']['path'])
    original=manifest.get('inputs',{}).get('source',{}).get('path')
    if (application.resolve()!=application or spec.resolve()!=spec
        or work not in spec.parents
        or (work not in application.parents and str(application)!=original)):
        raise ValueError('semantic request staging path is unbound')
    if (spec.stat().st_size!=manifest['format_spec_record']['bytes']
        or sha256_file(spec)!=manifest['format_spec_record']['sha256']
        or request['format_spec_sha256']!=manifest['format_spec_record']['sha256']
        or sha256_file(application)!=request['source_sha256']):
        raise ValueError('semantic request staged inputs changed')
    return request


def formatter_command(work: Path, config: dict, output: Path | None=None) -> list[str]:
    receipt=strict_json_read(work/'review/requirements/merge-receipt.json')
    command=[sys.executable,str(ROOT/'scripts/thesis_format.py'),config['requirements'],config['input']]
    if output is not None:command.append(str(output))
    command+=['--work-dir',str(work),'--llm-response',receipt['merged_response_path'],'--offline-review-draft']
    if 'style_template' in config:command+=['--style-template',config['style_template']['path']]
    if 'external_standard_evidence' in config:command+=['--external-standard-evidence',config['external_standard_evidence']['path']]
    if 'tex_overlay' in config:command+=['--tex-overlay',config['tex_overlay']['path']]
    return command


def prepare_semantic_review(work_dir: Path) -> dict:
    work=Path(work_dir).resolve();status=inspect_session(work)
    if status['next_action']!='prepare_semantic_review':return status
    config=session_context(work)['config']
    result=_invoke_pipeline(formatter_command(work,config)+['--prepare-semantic-review-only'])
    atomic_json(work/'semantic-review-preflight-execution.json',
                {'returncode':result.returncode,'stdout':result.stdout,'stderr':result.stderr})
    if result.returncode:
        status['next_action']='blocked'
        status['blocked_reasons'].append('semantic_request_preparation_failed')
        return status
    from durable_checkpoint import save_if_protected
    save_if_protected(work)
    return inspect_session(work)


def generate_candidate(work_dir: Path,operation_id: str,*,semantic_response: Path | None=None,local_only: bool=False) -> dict:
    work=Path(work_dir).resolve()
    from durable_checkpoint import require_protected_work
    try:
        require_protected_work(work, local_only=local_only)
    except (ValueError,KeyError,TypeError,OSError) as exc:
        return {'next_action':'blocked','blocked_reasons':['durable_checkpoint_required',str(exc)],'can_execute':False}
    status=inspect_session(work)
    if status['next_action']!='generate_candidate':return status
    ctx=session_context(work);config=ctx['config'];campaign=Path(config['campaign'])
    if 'style_template' in config:verify_template_binding(config['style_template'],ctx['manifest'])
    if 'external_standard_evidence' in config:verify_external_standard_binding(config['external_standard_evidence'],ctx['manifest'],work)
    if 'tex_overlay' in config:verify_overlay_binding(config['tex_overlay'],ctx['manifest'])
    request=read_semantic_request(work,config,ctx['manifest'])
    if request['checks']:
        if semantic_response is None:
            status['next_action']='semantic_review_response'
            return status
        from current_session_semantic_review import validate_current_session_semantic_review_response
        try:
            validate_current_session_semantic_review_response(
                semantic_response,request,code_fingerprint_sha256=config['code_sha256'],
                output_policy='review_draft')
        except (ValueError,TypeError,KeyError,OSError) as exc:
            status['next_action']='blocked'
            status['blocked_reasons'].append('semantic_response_rejected:'+str(exc))
            return status
    elif semantic_response is not None:
        status['next_action']='blocked'
        status['blocked_reasons'].append('semantic_response_supplied_without_checks')
        return status
    output=work/'candidate/review.docx'
    command=formatter_command(work,config,output)
    if semantic_response is not None:
        command+=['--current-session-semantic-review-response',str(semantic_response.resolve())]
    reservation=reserve_operation(campaign,config['run_id'],'candidate',operation_id)
    if not reservation['can_execute']:
        status['next_action']='blocked';status['blocked_reasons'].append('generation_not_reissued:'+reservation['status']);return status
    output.parent.mkdir(exist_ok=True)
    try:
        result=_invoke_pipeline(command)
    except (OSError,subprocess.TimeoutExpired,KeyboardInterrupt) as exc:
        record_operation(campaign,operation_id,'unknown',{'evidence_refs':[str(work/'pipeline-manifest.json')],'error':str(exc)})
        raise
    atomic_json(work/'generation-execution.json',{'command':command,'returncode':result.returncode,'stdout':result.stdout,'stderr':result.stderr})
    record_operation(campaign,operation_id,'completed' if result.returncode==0 else 'failed',{'evidence_refs':[str(work/'generation-execution.json'),str(work/'pipeline-manifest.json')]})
    return inspect_session(work)


def main():
    p=argparse.ArgumentParser(description=__doc__);sub=p.add_subparsers(dest='command',required=True)
    run=sub.add_parser('run');run.add_argument('requirements',type=Path);run.add_argument('input',type=Path);run.add_argument('--work-dir',type=Path,required=True);run.add_argument('--campaign',type=Path,required=True);run.add_argument('--author-task-id');school=run.add_mutually_exclusive_group(required=True);school.add_argument('--style-template',type=Path,help='actual supplied school Word template, alongside written requirements');school.add_argument('--requirements-only',action='store_true',help='declare no official Word template was supplied/available');run.add_argument('--source-evidence-contract',type=Path);run.add_argument('--tex-overlay',type=Path);run.add_argument('--external-standard-evidence',type=Path,help='optional file matching a release-reviewed external standard snapshot; never school adoption')
    for command in ('status','next','resume','prepare-semantic-review','generate'):
        child=sub.add_parser(command);child.add_argument('--work-dir',type=Path,required=True)
        if command=='generate':
            child.add_argument('--local-only',action='store_true',help='explicitly accept a single-host unprotected run');child.add_argument('--operation-id',required=True);child.add_argument('--semantic-response',type=Path)
    a=p.parse_args()
    if a.command=='run':r=prepare_session(a.requirements,a.input,a.work_dir,a.campaign,author_task_id=a.author_task_id,style_template=a.style_template,source_evidence_contract=a.source_evidence_contract,tex_overlay=a.tex_overlay,external_standard_evidence=a.external_standard_evidence)
    elif a.command=='prepare-semantic-review':r=prepare_semantic_review(a.work_dir)
    elif a.command=='generate':r=generate_candidate(a.work_dir,a.operation_id,semantic_response=a.semantic_response,local_only=a.local_only)
    elif a.command=='next':r=next_action(a.work_dir)
    else:r=inspect_session(a.work_dir)
    print(strict_json_dumps(r,indent=2));return 1 if r['next_action']=='blocked' else 0

if __name__=='__main__':raise SystemExit(main())
