"""An existing ordered target is located in the thesis, not cited as school law."""
from __future__ import annotations

import copy
import json
from io import BytesIO
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from docx import Document

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from apply_format_spec import (
    _verified_ordered_target_anchors, apply_content_instance_overrides, apply_declarations,
    audit_serialized_content_instance_targets, validate_content_instance_source_bindings,
)
from host_review_contract import validate_response
from format_spec_validation import validate_clause_contract
import requirements_engine as engine
from semantic_contract import evidence_payload, sha256_file, sha256_json
from source_scope_binding import (
    VERIFIED_ORDERED_SCOPE_BINDINGS, ordered_scope_binding_sha256,
    resolve_ordered_field_targets, validate_source_scope_binding,
)


ROLES = {"cover_field_label", "cover_field_value"}


def load(path: Path):
    return json.loads(path.read_bytes())


class ScopedExistingConfirmationTest(unittest.TestCase):
    maxDiff = None

    def setUp(self) -> None:
        temp = self.enterContext(tempfile.TemporaryDirectory(prefix="scoped-current-review-"))
        self.path = Path(temp)
        self.rules = self.path / "formatting-rules.docx"
        self.target = self.path / "fictional-thesis.docx"
        doc = Document()
        doc.add_paragraph("（一）封面")
        doc.add_paragraph("签名栏自上而下为：专业名称、作者学号、论文作者、指导教师，最末一行为提交论文日期")
        doc.add_paragraph(
            "专业名称至指导教师标题中文字体为宋体，西文字体为Times New Roman，四号，"
            "分散对齐，无缩进，单倍行距"
        )
        doc.add_paragraph("对应填写的内容为宋体，四号，居中对齐，无缩进，单倍行距")
        doc.save(self.rules)

        doc = Document()
        labels = ("专业名称：", "作者学号：", "论文作者：", "指导教师：")
        for heading, suffix in (("（一）封面", "封面模拟"), ("（二）扉页", "扉页模拟")):
            doc.add_paragraph(heading)
            table = doc.add_table(rows=4, cols=2)
            for row, label in enumerate(labels):
                table.cell(row, 0).text = label
                table.cell(row, 1).text = f"{suffix}值" + "甲乙丙丁"[row]
        doc.save(self.target)
        self.prepared = self.path / "prepared"
        self.run_engine(self.prepared, "--prepare-host-review", "--host-review-chunk-size", "1")
        self.request = load(self.prepared / "llm-request.json")

    def run_engine(self, out: Path, *args: str) -> None:
        result = subprocess.run([
            sys.executable, str(ROOT / "scripts" / "requirements_engine.py"), str(self.rules),
            "--out", str(out), "--structure-docx", str(self.target),
            "--run-id", "fictional-scoped-confirmation", "--strict-provenance", *args,
        ], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout[-1200:] + result.stderr[-1200:])

    @staticmethod
    def confirmation(request: dict) -> dict:
        existing = {
            item["source_text"]: item for item in request["rule_spec"]["requirements"]
            if item["role"] in ROLES
        }
        requirements, reviews = [], []
        for clause in request["clauses"]:
            candidate = existing.get(clause["text"])
            if not candidate:
                reviews.append({
                    "clause_id": clause["id"], "classification": "informational",
                    "reason": "记录封面结构上下文，不在这里授予全局样式。",
                })
                continue
            requirements.append({
                "existing_requirement_id": candidate["id"], "role": candidate["role"],
                "properties": copy.deepcopy(candidate["properties"]),
                "clause_ids": [clause["id"]], "evidence_ids": list(clause["evidence_ids"]),
                "confidence": .98, "reason": "确认本次提取的样式规则和固定范围，不添加新目标。",
            })
            reviews.append({
                "clause_id": clause["id"], "classification": "verify_existing",
                "normative_basis": "explicit_normative_text", "reason": "规范原句明示字段样式。",
                "obligations": [{
                    "id": "O-preserve-ordered-scope", "status": "covered",
                    "reason": "沿用经源文档核验的现有规则。",
                    "source_quote": clause["text"], "force": "required",
                    "applicability": "applicable", "route": "check_only",
                }],
            })
        return {
            "contract_version": "3.0", "provenance": copy.deepcopy(request["provenance"]),
            "requirements": requirements, "clause_reviews": reviews,
            "unsupported_items": [], "reported_conflicts": [],
        }

    def test_official_confirmation_keeps_normative_citations_and_binds_eight_runtime_cells(self) -> None:
        response = self.confirmation(self.request)
        self.assertEqual({item["role"] for item in response["requirements"]}, ROLES)
        self.assertEqual(validate_response(response, self.request), [])
        for item in response["requirements"]:
            self.assertEqual(len(item["clause_ids"]), 1)
            self.assertTrue(all(not value.startswith("STRUCT-") for value in (
                *item["clause_ids"], *item["evidence_ids"],
            )))
        for chunk in load(self.prepared / "llm-request-chunks.json"):
            reply = self.confirmation(chunk)
            self.assertEqual(validate_response(reply, chunk), [])
            if reply["requirements"]:
                self.assertTrue(any("confirmation-only" in detail for detail in chunk["instructions"]))
            (self.prepared / chunk["batch"]["response_filename"]).write_text(
                json.dumps(reply, ensure_ascii=False), encoding="utf-8",
            )
        path = self.path / "confirmed.json"
        joined = subprocess.run([
            sys.executable, str(ROOT / "scripts" / "merge_host_agent_review.py"),
            str(self.prepared), "--response-out", str(path),
        ], capture_output=True, text=True)
        self.assertEqual(joined.returncode, 0, joined.stdout[-1200:] + joined.stderr[-1200:])
        self.assertEqual(len(load(path)["requirements"]), 2)
        out = self.path / "merged"
        self.run_engine(out, "--llm-response", str(path))

        spec = load(out / "format-spec.json")
        audit = load(out / "llm-merge-audit.json")
        self.assertEqual(spec["status"], "semantic_resolved", load(out / "conflicts.json"))
        self.assertEqual(validate_clause_contract(spec), [])
        self.assertEqual({item["role"] for item in spec["requirements"]}, ROLES)
        for requirement in spec["requirements"]:
            self.assertTrue(all(not value.startswith("STRUCT-") for value in (
                *requirement["clause_ids"], *requirement["evidence_ids"],
            )))
        self.assertTrue(ROLES.isdisjoint(spec["roles"]))
        self.assertEqual(len(spec["content_instances"]), 8)
        self.assertEqual(len([row for row in audit if row.get("accepted") is True]), 2)
        self.assertTrue(all(not row["clause_id"].startswith("STRUCT-") for row in spec["clause_compliance"]))
        manifest = load(out / "extraction-manifest.json")
        clauses, evidence, context = (out / name for name in (
            "requirement-clauses.json", "document-evidence.json", "evidence-context.json",
        ))
        def bind(current=spec, receipt=manifest):
            return validate_content_instance_source_bindings(
                current, load(clauses), load(evidence), receipt, load(context),
                clause_artifact_sha256=sha256_file(clauses),
                document_evidence_artifact_sha256=sha256_file(evidence),
                evidence_context_artifact_sha256=sha256_file(context),
            )

        errors, bindings = bind()
        self.assertEqual(errors, [])
        self.assertEqual(len(bindings), 8)
        editable = Document(self.target)
        rendered = apply_content_instance_overrides(
            editable, spec, {}, bindings, target_source_document=self.target,
        )
        self.assertEqual(sum(item["applied_count"] for item in rendered), 8)
        self.assertEqual({item["binding_policy"] for item in rendered},
                         {"verified_ordered_scope_exact_target_only"})
        self.assertAlmostEqual(editable.tables[0].cell(0, 0).paragraphs[0].runs[0].font.size.pt, 14)
        self.assertIsNone(editable.tables[1].cell(0, 0).paragraphs[0].runs[0].font.size)

        # Assembly is a different source. Its title page can contain the only
        # remaining occurrence of the label; uniqueness is not authority.
        changed = Document(self.target)
        original_cover = changed.tables[0]._tbl
        original_cover.getparent().remove(original_cover)
        different = self.path / "unbound-assembled.docx"
        changed.save(different)
        with self.assertRaisesRegex(ValueError, "ordered scope requires the exact verified target"):
            apply_content_instance_overrides(changed, spec, {}, bindings, target_source_document=different)
        self.assertIsNone(changed.tables[0].cell(0, 0).paragraphs[0].runs[0].font.size)
        late_style_change = copy.deepcopy(spec)
        late_style_change["content_instances"][0]["style_properties"]["font"]["size_pt"] = 31
        fresh = Document(self.target)
        with self.assertRaisesRegex(ValueError, "ordered scope properties differ from verified source"):
            apply_content_instance_overrides(fresh, late_style_change, {}, bindings,
                                             target_source_document=self.target)
        self.assertIsNone(fresh.tables[0].cell(0, 0).paragraphs[0].runs[0].font.size)
        for binding in (item for group in bindings.values() for item in group):
            self.assertEqual(binding["source_document"], str(self.target.resolve()))
            self.assertEqual(binding["source_document_sha256"], sha256_file(self.target))
            self.assertEqual(binding["location"]["table_child_index"], 1)
            self.assertTrue(binding["clause_id"].startswith("STRUCT-"))
            self.assertIn(binding["source_scope_requirement_id"],
                          {item["id"] for item in spec["requirements"]})
        receipts = manifest[VERIFIED_ORDERED_SCOPE_BINDINGS]
        self.assertEqual(receipts, {
            item["requirement_ids"][0]: item["inherited_scope_binding_sha256"]
            for item in audit if item.get("accepted") is True
        })
        requirement_id = spec["requirements"][0]["id"]
        omitted = copy.deepcopy(manifest)
        omitted.pop(VERIFIED_ORDERED_SCOPE_BINDINGS)
        bad = copy.deepcopy(manifest)
        bad[VERIFIED_ORDERED_SCOPE_BINDINGS][requirement_id] = "0" * 64
        expanded = copy.deepcopy(spec)
        expanded["requirements"][0]["source_scope"]["target_clause_ids"].append("STRUCT-C00010")
        order_swap = copy.deepcopy(spec)
        order_swap["requirements"][0]["field_instance_ids"].reverse()
        missing_instances = copy.deepcopy(spec)
        missing_instances["content_instances"] = []
        for changed_spec, changed_receipt, code in (
            (spec, omitted, "source_scope_references_uncited_clause"),
            (spec, bad, "ordered_scope_confirmation_digest_mismatch"),
            (expanded, manifest, "ordered_scope_confirmation_invalid_current_target"),
            (order_swap, manifest, "ordered_scope_confirmation_digest_mismatch"),
            (missing_instances, manifest, "ordered_scope_confirmation_instances_missing"),
        ):
            with self.subTest(runtime_denial=code):
                rejected, located = bind(changed_spec, changed_receipt)
                self.assertIn(code, "\n".join(rejected))
                self.assertFalse(any(row.get("source_scope_requirement_id") == requirement_id
                                     for group in located.values() for row in group))


    def test_authentic_declaration_inserts_before_but_does_not_rebind_scope(self) -> None:
        reply = self.path / "authentic-scope.json"
        reply.write_text(json.dumps(self.confirmation(self.request), ensure_ascii=False), encoding="utf-8")
        out = self.path / "authentic-scope-merge"
        self.run_engine(out, "--llm-response", str(reply))
        spec = load(out / "format-spec.json")
        manifest = load(out / "extraction-manifest.json")
        clauses, evidence, context = (out / name for name in (
            "requirement-clauses.json", "document-evidence.json", "evidence-context.json",
        ))
        errors, bindings = validate_content_instance_source_bindings(
            spec, load(clauses), load(evidence), manifest, load(context),
            clause_artifact_sha256=sha256_file(clauses),
            document_evidence_artifact_sha256=sha256_file(evidence),
            evidence_context_artifact_sha256=sha256_file(context),
        )
        self.assertEqual(errors, [])
        self.assertEqual(len(bindings), 8)
        editable = Document(self.target)
        document_sha = sha256_file(self.target)
        def capture(doc):
            return _verified_ordered_target_anchors(doc, spec, bindings, self.target.resolve(), document_sha)

        anchors = capture(editable)
        self.assertEqual(len(anchors), 8)
        changes = apply_declarations(editable, {
            "before_role": "document_start", "items": [{"resource_id": "FictionalStatement"}],
        }, {"FictionalStatement": {"heading": "测试声明", "body_parts": ["一段无关的虚构声明。"]}})
        self.assertEqual(changes["items_written"], 1)
        self.assertEqual(editable._body._element.index(editable.tables[0]._tbl), 3)
        rendered = apply_content_instance_overrides(
            editable, spec, {}, bindings, target_source_document=self.target,
            ordered_scope_anchors=anchors,
        )
        self.assertEqual(sum(item["applied_count"] for item in rendered), 8)
        self.assertEqual(sha256_file(self.target), document_sha)
        serialized = BytesIO()
        editable.save(serialized)
        read_back = Document(serialized)
        self.assertEqual(len(audit_serialized_content_instance_targets(read_back, rendered)), 8)
        self.assertEqual({item["serialized_target_status"] for item in rendered}, {"verified"})
        for row in range(4):
            for col in range(2):
                self.assertEqual(read_back.tables[0].cell(row, col).paragraphs[0].runs[0].font.size.pt, 14)
                self.assertIsNone(read_back.tables[1].cell(row, col).paragraphs[0].runs[0].font.size)

        for mutation, detail in (("replace", "original cover paragraph"), ("move", "original cover heading")):
            with self.subTest(mutation=mutation):
                changed = Document(self.target)
                authentic = capture(changed)
                same_cover = changed.tables[0]._tbl
                if mutation == "replace":
                    same_cover.getparent().replace(same_cover, copy.deepcopy(same_cover))
                else:
                    changed.tables[1]._tbl.addnext(same_cover)
                with self.assertRaisesRegex(ValueError, detail):
                    apply_content_instance_overrides(
                        changed, spec, {}, bindings, target_source_document=self.target,
                        ordered_scope_anchors=authentic,
                    )
                self.assertTrue(all(
                    table.cell(r, c).paragraphs[0].runs[0].font.size is None
                    for table in changed.tables for r in range(4) for c in range(2)
                ))

    def test_host_cannot_change_scope_payload_or_promote_it_to_a_shared_style(self) -> None:
        response = self.confirmation(self.request)
        candidate = self.request["rule_spec"]["requirements"][0]
        self.assertEqual(candidate["clause_ids"], response["requirements"][0]["clause_ids"])
        self.assertNotIn("source_scope", candidate)
        self.assertNotIn("field_instance_ids", candidate)
        self.assertRegex(candidate["_scoped_existing_binding_sha256"], r"^[0-9a-f]{64}$")

        cases = {
            "inject_target": (
                {"source_scope": {"kind": "explicit_clause_set", "anchor_clause_ids": [],
                                  "target_clause_ids": ["STRUCT-C00003"]}},
                "scoped_existing_confirmation_cannot_change_binding",
            ),
            "declare_instance": ({"field_key": "another-covered-field"},
                                 "scoped_existing_confirmation_cannot_change_binding"),
            "change_property": ({"properties": {"font": {"size_pt": 42}}},
                                "existing_requirement_payload_mismatch"),
            "replace_with_global": ({"existing_requirement_id": None, "role": "all_text"},
                                    "scoped_existing_confirmation_requires_verified_selector"),
            "change_normative_occurrence": ({"clause_ids": ["C00002"]},
                                           "existing_requirement_clause_mismatch"),
            "cite_structural_sample": ({"evidence_ids": ["STRUCT-E00004"]},
                                       "existing_requirement_evidence_mismatch"),
        }
        for name, (updates, diagnostic) in cases.items():
            with self.subTest(name=name):
                altered = copy.deepcopy(response)
                altered["requirements"][0].update(updates)
                self.assertIn(diagnostic, "\n".join(validate_response(altered, self.request)))

        wrong_class = copy.deepcopy(response)
        verified = next(item for item in wrong_class["clause_reviews"]
                        if item["classification"] == "verify_existing")
        verified["classification"] = "executable"
        self.assertIn("scoped_existing_confirmation_requires_verify_existing",
                      "\n".join(validate_response(wrong_class, self.request)))
        duplicate = copy.deepcopy(response)
        duplicate["requirements"].append(copy.deepcopy(duplicate["requirements"][0]))
        self.assertIn("scoped_existing_confirmation_duplicate_selector",
                      "\n".join(validate_response(duplicate, self.request)))

    def test_compiled_scope_and_instances_are_rechecked_not_trusted_from_id(self) -> None:
        response = self.confirmation(self.request)
        clauses = load(self.prepared / "requirement-clauses.json")
        evidence = load(self.prepared / "document-evidence.json")
        target_projection = evidence["structure_source_document_evidence"]
        baseline, _, _ = engine.build_rule_result(
            self.rules, clauses, target_clauses=target_projection["clauses"],
        )
        altered_fields = {
            "scope": lambda model, row: row["source_scope"]["target_clause_ids"].pop(),
            "instance": lambda model, row: next(
                item for item in model["content_instances"]
                if item["id"] == row["field_instance_ids"][0]
            ).update(text="不在目标正文中的虚构值"),
            "ambiguous": lambda model, row: model["content_instances"].append({
                **copy.deepcopy(next(item for item in model["content_instances"]
                                     if item["id"] == row["field_instance_ids"][0])),
                "id": "unverified-second-instance",
            }),
            "formatting": lambda model, row: row["properties"]["font"].update(size_pt=28),
        }
        for name, alter in altered_fields.items():
            with self.subTest(name=name):
                modified = copy.deepcopy(baseline)
                row = next(item for item in modified["requirements"] if item["role"] == "cover_field_label")
                alter(modified, row)
                spec, conflicts, _ = engine.merge_llm_primary(
                    self.rules, modified, clauses, response,
                    {item["id"] for item in evidence["evidence"]},
                    expected_provenance=self.request["provenance"], require_provenance=True,
                    contract_errors=validate_response(response, self.request),
                    structure_target_projection=target_projection,
                )
                self.assertTrue(conflicts)
                self.assertFalse(any(item.get("role") == "cover_field_label"
                                     for item in spec["requirements"] + spec["content_instances"]))
                self.assertTrue(ROLES.isdisjoint(spec["roles"]))

    def test_review_from_previous_target_bytes_cannot_be_replayed(self) -> None:
        reply = self.path / "previous-response.json"
        reply.write_text(json.dumps(self.confirmation(self.request), ensure_ascii=False), encoding="utf-8")
        doc = Document(self.target)
        doc.tables[0].cell(0, 1).text = "新版本的模拟值"
        doc.save(self.target)
        out = self.path / "new-target"
        self.run_engine(out, "--llm-response", str(reply))
        spec = load(out / "format-spec.json")
        self.assertEqual(spec["status"], "needs_clarification")
        self.assertEqual(spec["requirements"], [])
        self.assertEqual(spec["content_instances"], [])
        self.assertIn("provenance_request_sha256_mismatch", str(load(out / "conflicts.json")))

    def test_duplicate_eligible_cover_tables_offer_no_scoped_confirmation(self) -> None:
        doc = Document(self.target)
        top = doc.tables[0]._tbl
        top.addnext(copy.deepcopy(top))
        doc.save(self.target)
        out = self.path / "ambiguous-target"
        self.run_engine(out, "--prepare-host-review")
        request = load(out / "llm-request.json")
        self.assertFalse(any(item["role"] in ROLES for item in request["rule_spec"]["requirements"]))


    def test_declined_scope_cannot_leave_baseline_instances_executable(self) -> None:
        response = self.confirmation(self.request)
        label = next(item for item in response["requirements"] if item["role"] == "cover_field_label")
        response["requirements"].remove(label)
        review = next(item for item in response["clause_reviews"] if item["clause_id"] in label["clause_ids"])
        review["classification"] = "unresolved"
        review.pop("obligations")
        self.assertEqual(validate_response(response, self.request), [])
        file = self.path / "one-confirmed.json"
        file.write_text(json.dumps(response, ensure_ascii=False), encoding="utf-8")
        out = self.path / "partially-reviewed"
        self.run_engine(out, "--llm-response", str(file))
        spec = load(out / "format-spec.json")
        self.assertEqual(spec["status"], "needs_clarification")
        self.assertEqual(len(spec["content_instances"]), 4)
        self.assertEqual({item["role"] for item in spec["requirements"] + spec["content_instances"]},
                         {"cover_field_value"})
        self.assertTrue(ROLES.isdisjoint(spec["roles"]))
        manifest = load(out / "extraction-manifest.json")
        self.assertEqual(list(manifest[VERIFIED_ORDERED_SCOPE_BINDINGS]), [spec["requirements"][0]["id"]])

    def test_invalid_current_host_contract_cannot_mint_scope_receipts(self) -> None:
        response = self.confirmation(self.request)
        review = next(item for item in response["clause_reviews"]
                      if item["classification"] == "verify_existing")
        review["obligations"][0]["route"] = "automatic"
        self.assertIn("responsibility_route_conflict", "\n".join(validate_response(response, self.request)))
        file = self.path / "invalid-current-contract.json"
        file.write_text(json.dumps(response, ensure_ascii=False), encoding="utf-8")
        out = self.path / "refused-current-contract"
        self.run_engine(out, "--llm-response", str(file))
        spec = load(out / "format-spec.json")
        self.assertEqual(spec["status"], "needs_clarification")
        self.assertEqual(spec["requirements"], [])
        self.assertEqual(spec["content_instances"], [])
        self.assertNotIn(VERIFIED_ORDERED_SCOPE_BINDINGS, load(out / "extraction-manifest.json"))


    def test_joint_rehash_cannot_substitute_nonexistent_target_evidence(self) -> None:
        reply = self.path / "authentic.json"
        reply.write_text(json.dumps(self.confirmation(self.request), ensure_ascii=False), encoding="utf-8")
        out = self.path / "authentic-merge"
        self.run_engine(out, "--llm-response", str(reply))
        spec = load(out / "format-spec.json")
        manifest = load(out / "extraction-manifest.json")
        clauses = load(out / "requirement-clauses.json")
        evidence = load(out / "document-evidence.json")
        context = evidence_payload(evidence)
        target = evidence["structure_source_document_evidence"]
        # Artifact metadata alone must not authorize a changed extraction.
        target["evidence"][1]["style_name"] = "not-in-the-bound-target-docx"
        current_target_hash = sha256_file(self.target)
        target["source"]["projection_sha256"] = sha256_json({
            "evidence": target["evidence"], "clauses": target["clauses"],
        })
        manifest["sources"]["structure_source"] = copy.deepcopy(target["source"])
        manifest["document_evidence_sha256"] = sha256_json(evidence)
        combined = [*clauses, *target["clauses"]]
        by_instance = {row["id"]: row for row in spec["content_instances"]}
        for requirement in spec["requirements"]:
            clause = next(row for row in clauses if row["id"] == requirement["clause_ids"][0])
            resolved = resolve_ordered_field_targets(clause, combined, requirement["role"])
            errors, scope = validate_source_scope_binding(requirement["source_scope"], combined)
            self.assertEqual(errors, [])
            manifest[VERIFIED_ORDERED_SCOPE_BINDINGS][requirement["id"]] = ordered_scope_binding_sha256(
                requirement, clause, target["source"], scope, resolved["field_list_clause_ids"],
                [by_instance[i] for i in requirement["field_instance_ids"]],
            )
        errors, located = validate_content_instance_source_bindings(
            spec, clauses, evidence, manifest, context,
            clause_artifact_sha256=sha256_file(out / "requirement-clauses.json"),
            document_evidence_artifact_sha256=manifest["document_evidence_sha256"],
            evidence_context_artifact_sha256=sha256_file(out / "evidence-context.json"),
        )
        self.assertEqual(sha256_file(self.target), current_target_hash)
        self.assertIn("ordered_scope_confirmation_live_structure_projection_mismatch", errors)
        self.assertFalse(any(item.get("source_scope_requirement_id")
                             for group in located.values() for item in group))

        # The requirements side must also be re-extracted, not accepted
        # merely because the self-reported evidence context was rehashed.
        true_manifest = load(out / "extraction-manifest.json")
        forged_normative = load(out / "document-evidence.json")
        forged_normative["evidence"][0]["style_name"] = "not-in-the-bound-rules-docx"
        forged_context = evidence_payload(forged_normative)
        forged_context_hash = sha256_json(forged_context)
        real_normative_hash = sha256_file(self.rules)
        true_manifest["document_evidence_sha256"] = sha256_json(forged_normative)
        true_manifest["evidence_sha256"] = forged_context_hash
        true_manifest["semantic_review_provenance"]["evidence_sha256"] = forged_context_hash
        forged_spec = copy.deepcopy(spec)
        forged_spec["semantic_review_provenance"]["evidence_sha256"] = forged_context_hash
        errors, located = validate_content_instance_source_bindings(
            forged_spec, clauses, forged_normative, true_manifest, forged_context,
            clause_artifact_sha256=sha256_file(out / "requirement-clauses.json"),
            document_evidence_artifact_sha256=true_manifest["document_evidence_sha256"],
            evidence_context_artifact_sha256=forged_context_hash,
        )
        self.assertEqual(sha256_file(self.rules), real_normative_hash)
        self.assertIn("ordered_scope_confirmation_live_normative_projection_mismatch", errors)
        self.assertFalse(any(item.get("source_scope_requirement_id")
                             for group in located.values() for item in group))

    def test_passthrough_rules_cannot_claim_a_different_normative_docx(self) -> None:
        reply = self.path / "authentic-scope.json"
        reply.write_text(json.dumps(self.confirmation(self.request), ensure_ascii=False), encoding="utf-8")
        out = self.path / "authentic-scope-merge"
        self.run_engine(out, "--llm-response", str(reply))
        spec = load(out / "format-spec.json")
        manifest = load(out / "extraction-manifest.json")
        clauses, evidence, context = (out / name for name in (
            "requirement-clauses.json", "document-evidence.json", "evidence-context.json",
        ))
        unrelated = self.path / "unrelated-normative.docx"
        other = Document()
        other.add_paragraph("本合成文件并不包含已确认的封面格式规范。")
        other.save(unrelated)
        sha = sha256_file(unrelated)
        spec["source_document"] = manifest["source_document"] = str(unrelated)
        manifest["source_bytes"] = unrelated.stat().st_size
        manifest["source_sha256"] = sha
        spec["semantic_review_provenance"]["source_sha256"] = sha
        manifest["semantic_review_provenance"]["source_sha256"] = sha
        errors, located = validate_content_instance_source_bindings(
            spec, load(clauses), load(evidence), manifest, load(context),
            clause_artifact_sha256=sha256_file(clauses),
            document_evidence_artifact_sha256=sha256_file(evidence),
            evidence_context_artifact_sha256=sha256_file(context),
        )
        self.assertIn("ordered_scope_confirmation_normalized_rules_not_original", errors)
        self.assertFalse(any(row.get("source_scope_requirement_id")
                             for group in located.values() for row in group))

    def test_missing_target_cannot_become_document_wide_but_an_actual_structure_rule_can(self) -> None:
        Document().save(self.target)
        rules = Document(self.rules)
        rules.add_paragraph("（二）论文结构")
        rules.add_paragraph("整篇论文按中文摘要、正文、参考文献的顺序排列。")
        rules.save(self.rules)
        prepared = self.path / "no-target-prepared"
        self.run_engine(prepared, "--prepare-host-review")
        request = load(prepared / "llm-request.json")
        response = self.confirmation(request)
        by_id = {row["clause_id"]: row for row in response["clause_reviews"]}
        intended = next(c for c in request["clauses"] if c["text"].startswith("整篇论文"))
        ordered_label = next(c for c in request["clauses"] if c["text"].startswith("专业名称至指导教师"))

        def add_structure(candidate: dict) -> None:
            response["requirements"].append({
                "role": "document_structure",
                "properties": {"ordered_roles": ["abstract_title_zh", "body_text", "heading_references"]},
                "clause_ids": [candidate["id"]], "evidence_ids": candidate["evidence_ids"],
                "confidence": .95, "reason": "审查本文章节结构。",
            })
            by_id[candidate["id"]].update(
                classification="executable", normative_basis="explicit_normative_text",
                obligations=[{"id": "O-order", "status": "covered", "reason": "声明章节顺序。",
                              "source_quote": candidate["text"], "force": "required",
                              "applicability": "applicable", "route": "automatic"}],
            )

        add_structure(intended)
        self.assertEqual(validate_response(response, request), [])
        add_structure(ordered_label)
        self.assertIn("scoped_existing_confirmation_requires_verified_selector",
                      "\n".join(validate_response(response, request)))
        reply = self.path / "must-not-widen.json"
        reply.write_text(json.dumps(response, ensure_ascii=False), encoding="utf-8")
        out = self.path / "must-not-widen"
        self.run_engine(out, "--llm-response", str(reply))
        result = load(out / "format-spec.json")
        self.assertEqual(result["status"], "needs_clarification")
        self.assertEqual([row["clause_ids"] for row in result["requirements"]], [[intended["id"]]])

    def test_ambiguous_normative_field_lists_still_require_scoped_resolution(self) -> None:
        rules = Document(self.rules)
        rules.add_paragraph("另一个封面字段序列依次为：专业名称、作者学号、论文作者、指导教师。")
        rules.save(self.rules)
        prepared = self.path / "ambiguous-list-prepared"
        self.run_engine(prepared, "--prepare-host-review", "--host-review-chunk-size", "1")
        request = load(prepared / "llm-request.json")
        rule_only = self.path / "ambiguous-list-rule-only"
        self.run_engine(rule_only, "--analysis-mode", "rule_only")
        questions = load(rule_only / "questions.json")
        scope_questions = [q for q in questions if q.get("candidate_roles", [None])[0] in ROLES]
        self.assertEqual(len(scope_questions), 2)
        self.assertEqual({q["source_scope_resolution"]["reason"] for q in scope_questions},
                         {"ordered_field_list_not_unique"})
        held = {q["clause_id"] for q in scope_questions}

        def broad_response(packet: dict) -> dict:
            answer = self.confirmation(packet)
            for clause, review in zip(packet["clauses"], answer["clause_reviews"], strict=True):
                if clause["id"] not in held:
                    continue
                answer["requirements"].append({
                    "role": "document_structure", "properties": {"ordered_roles": ["body_text"]},
                    "clause_ids": [clause["id"]], "evidence_ids": clause["evidence_ids"],
                    "confidence": .95, "reason": "审查文档排列。",
                })
                review.update(classification="executable", normative_basis="explicit_normative_text",
                              obligations=[{"id": "O-order", "status": "covered", "reason": "声明顺序。",
                                            "source_quote": clause["text"], "force": "required",
                                            "applicability": "applicable", "route": "automatic"}])
            return answer

        response = broad_response(request)
        error = "scoped_existing_confirmation_requires_verified_selector"
        self.assertIn(error, "\n".join(validate_response(response, request)))
        self.assertEqual(set(request["unbound_ordered_scope_clause_ids"]), held)
        for q in scope_questions:
            self.assertEqual(len(q["source_scope_resolution"]["candidate_field_list_clause_ids"]), 2)
        for packet in load(prepared / "llm-request-chunks.json"):
            if {c["id"] for c in packet["clauses"]} & held:
                self.assertIn(error, "\n".join(validate_response(broad_response(packet), packet)))
        path = self.path / "mistakenly-broad.json"
        path.write_text(json.dumps(response, ensure_ascii=False), encoding="utf-8")
        result = self.path / "ambiguous-list-merge"
        self.run_engine(result, "--llm-response", str(path))
        spec = load(result / "format-spec.json")
        self.assertEqual(spec["status"], "needs_clarification")
        self.assertEqual(spec["requirements"], [])

    def test_runtime_receipt_cannot_self_authorize_different_source_properties(self) -> None:
        file = self.path / "authentic-review.json"
        file.write_text(json.dumps(self.confirmation(self.request), ensure_ascii=False), encoding="utf-8")
        out = self.path / "authoritative-styles"
        self.run_engine(out, "--llm-response", str(file))
        spec = load(out / "format-spec.json")
        manifest = load(out / "extraction-manifest.json")
        clauses = load(out / "requirement-clauses.json")
        evidence = load(out / "document-evidence.json")
        context = load(out / "evidence-context.json")
        target = evidence["structure_source_document_evidence"]
        requirement = spec["requirements"][0]
        self.assertEqual(requirement["properties"]["font"]["size_pt"], 14)
        requirement["properties"]["font"]["size_pt"] = 31
        instances = {value["id"]: value for value in spec["content_instances"]}
        for instance_id in requirement["field_instance_ids"]:
            instances[instance_id]["style_properties"]["font"]["size_pt"] = 31
        all_clauses = [*clauses, *target["clauses"]]
        clause = next(value for value in clauses if value["id"] == requirement["clause_ids"][0])
        resolved = resolve_ordered_field_targets(clause, all_clauses, requirement["role"])
        _, scope = validate_source_scope_binding(requirement["source_scope"], all_clauses)
        manifest[VERIFIED_ORDERED_SCOPE_BINDINGS][requirement["id"]] = ordered_scope_binding_sha256(
            requirement, clause, target["source"], scope, resolved["field_list_clause_ids"],
            [instances[i] for i in requirement["field_instance_ids"]],
        )
        errors, located = validate_content_instance_source_bindings(
            spec, clauses, evidence, manifest, context,
            clause_artifact_sha256=sha256_file(out / "requirement-clauses.json"),
            document_evidence_artifact_sha256=sha256_file(out / "document-evidence.json"),
            evidence_context_artifact_sha256=sha256_file(out / "evidence-context.json"),
        )
        self.assertTrue(any("ordered_scope_confirmation_digest_mismatch" in value for value in errors))
        self.assertFalse(any(item.get("source_scope_requirement_id") == requirement["id"]
                             for group in located.values() for item in group))
