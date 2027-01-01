"""Compile only an exact, source-bound paper/default/TOC spacing conjunction."""
from __future__ import annotations
import copy
import hashlib
import re
from pathlib import Path

from source_table_contract import _bound_clause, _paragraphs
from property_receipts import same_named_multiple

NUMBER = r"[0-9]+(?:\.[0-9]+)?"
_PATTERN = re.compile(
    r"(?:\d+[.．、]\s*)?(?:纸型(?:与页边距)?|纸张(?:大小|尺寸))\s*[：:]\s*"
    r"(?:(?:学位)?论文)?\s*(?:应)?(?:使用|采用|为)\s*"
    r"(?:[^\d（(。；;]{0,20}\d{1,2}\s*开纸型)?\s*[（(]?\s*"
    rf"(?P<w>{NUMBER})\s*(?:mm|毫米)\s*[×xX]\s*(?P<h>{NUMBER})\s*(?:mm|毫米)\s*[）)]?\s*"
    rf"(?:打印)?\s*[，,]\s*行(?:间)?距(?:为|采用|使用)?\s*(?P<body>{NUMBER})\s*(?:磅|pt)\s*"
    rf"[（(]\s*目录\s*(?:为|采用|使用)\s*(?P<toc>{NUMBER})\s*倍行距\s*[）)]\s*[。；;]?",
    re.I,
)
_SIGNAL = re.compile(r"(纸型|纸张).*(行距|行间距).*目录", re.I)

def is_paper_spacing_candidate(text: str) -> bool:
    """Reserve both exact and unsupported combinations for the bound compiler."""
    return bool(_SIGNAL.search(text))


def parse_paper_spacing(text: str):
    m = _PATTERN.fullmatch(text.strip())
    if not m or (text.count("（")+text.count("("))!=(text.count("）")+text.count(")")):
        return None
    w,h,body,toc=(float(m[k]) for k in ("w","h","body","toc"))
    if not (0.009<=w<=558.8 and 0.009<=h<=558.8 and 1<=body<=200 and .25<=toc<=5):
        return None
    return {
        "page":{"size":[w,h]},
        "body_text":{"paragraph":{"line_spacing":{"type":"exact","value":body,"unit":"pt"}}},
        "toc":{"paragraph":{"line_spacing":{"type":"multiple","value":toc,"unit":"multiple"}}},
        "toc_title":{"paragraph":{"line_spacing":{"type":"multiple","value":toc,"unit":"multiple"}}},
    }


def _matches_line_spacing(existing, required):
    """Reject malformed declarations before comparing presets or exact numbers."""
    if (not isinstance(existing, dict) or set(existing) != set(required)
            or type(existing.get("value")) not in (int, float)):
        return False
    return existing == required or same_named_multiple(existing, required)


def compile_source_paper_spacing(source: Path, clauses: list[dict], spec: dict, *, source_binding: dict) -> dict:
    candidates=[c for c in clauses if isinstance(c,dict) and is_paper_spacing_candidate(str(c.get("text","")))]
    if not candidates:return {"status":"not_applicable"}
    blocked=lambda reason:{"status":"blocked","reason":reason}
    if len(candidates)!=1 or source_binding.get("status")!="verified":
        return blocked("multiple competing clauses or unverified requirements source")
    clause=candidates[0]; text=clause["text"]
    compound=parse_paper_spacing(text)
    if compound is None or str((clause.get("source_span") or {}).get("text","")).strip("。；; ")!=text.strip("。；; "):
        return blocked("not an exact supported and bound compound rule")
    source_texts,paragraphs=_paragraphs(source)
    valid,reason=_bound_clause(clause,source_texts,paragraphs)
    if not valid:return blocked(reason)
    edited=copy.deepcopy(spec)
    new=[]
    for role,props in compound.items():
        target=edited.setdefault("page",{}) if role=="page" else edited.setdefault("roles",{}).setdefault(role,{})
        if role=="page":
            existing=target.get("size")
            if existing is not None and existing!=props["size"]:return blocked("paper size conflicts")
            target["size"]=props["size"]
        else:
            target=target.setdefault("paragraph",{})
            value=props["paragraph"]["line_spacing"]
            existing=target.get("line_spacing")
            if existing is not None and not _matches_line_spacing(existing, value):
                return blocked(role+" spacing conflicts")
            target["line_spacing"]=value
        ident="RPS-"+hashlib.sha256((clause["id"]+"\0"+role).encode()).hexdigest()[:16]
        new.append({"id":ident,"role":role,"properties":props,"clause_ids":[clause["id"]],
                    "evidence_ids":list(clause["evidence_ids"]),"source_text":text,
                    "resolved_by":"rule","confidence":1.0,
                    "reason":"Exact paired paper and spacing clause; serialized role and native TOC checks still required."})
    ids={r["id"] for r in new}
    requirements=edited.setdefault("requirements",[])
    if ids & {r.get("id") for r in requirements}:return blocked("derived requirement IDs already present")
    compliance=[r for r in edited.get("clause_compliance",[]) if r.get("clause_id")==clause["id"]]
    if len(compliance)!=1:return blocked("source clause has no unique compliance record")
    row=compliance[0]
    if row.get("status") not in {"input_provided_unverified","pending_execution","unsupported_backend"}:
        return blocked("source clause has an incompatible disposition")
    row["status"]="pending_execution"
    row["reason"]="Bound paper dimensions and both spacing rules; serialized and native evidence are not yet verified."
    row["requirement_ids"]=list(dict.fromkeys([*row.get("requirement_ids",[]),*(r["id"] for r in new)]))
    requirements.extend(new)
    spec.clear();spec.update(edited)
    return {"status":"compiled_pending_execution","clause_id":clause["id"],"roles":list(compound),
            "requirements":[r["id"] for r in new],"native_verified":False}
