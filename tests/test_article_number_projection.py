"""Real conversion and source-binding regressions for the explicit 2025 edition."""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from zipfile import ZipFile

from docx import Document
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
STYLE = ROOT / "csl/china-national-standard-gb-t-7714-2025-numeric.csl"
EDITION = "GB/T 7714-2025"


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def article(key, **fields):
    return {"id": key, "type": "article-journal", "title": "Fixture " + key,
            "author": [{"family": "Example", "given": "Ada"}],
            "container-title": "Fixture Journal", "issued": {"date-parts": [[2025]]},
            "volume": "15", **fields}


def bib(key, fields):
    return ("@article{" + key + ", author={Example, Ada}, title={Fixture " + key +
            "}, journal={Fixture Journal}, year={2025}, volume={15}, " + fields + "}\n")


class XdataCapabilityTests(unittest.TestCase):
    """The inherited journal-identifier path needs a stricter CLI than --version."""

    @staticmethod
    def probe(*, request="article_xdata", banner="biber version: 2.24", strict=None):
        from unittest.mock import patch
        from skill_runtime import probe_capabilities
        commands = []

        def run(command, **options):
            commands.append(command)
            if "--tool" in command:
                if isinstance(strict, Exception):
                    raise strict
                if strict is not None:
                    return subprocess.CompletedProcess(command, *strict)
            return subprocess.CompletedProcess(command, 0, banner + "\n", "")

        with patch("skill_runtime.shutil.which", side_effect=lambda exe: exe), \
                patch("skill_runtime.subprocess.run", side_effect=run):
            return probe_capabilities(ROOT, [request]), commands

    def test_xdata_probe_requires_the_resolver_options_without_reading_a_database(self):
        for release in ("2.23", "2.24", "2.24.1"):
            with self.subTest(release=release):
                report, commands = self.probe(banner="biber version: " + release)
                self.assertEqual(report["status"], "ready")
                self.assertTrue(report["tools"]["biber"]["xdata_options_verified"])
                self.assertIn(["biber", "--tool", "--noconf", "--validate-datamodel", "--dieonwarning",
                               "--output-resolve-xdata", "--output-format=biblatexml", "--version"], commands)

    def test_xdata_probe_rejects_missing_warning_support_and_ambiguous_results(self):
        for banner, strict in (
                ("biber version: 2.20", (2, "", "Unknown option: dieonwarning\n")),
                ("biber version: 2.20", None),
                ("biber version: 2.24", (1, "biber version: 2.24\n", "")),
                ("biber version: 2.24", (0, "biber version: 2.24\n", "unknown option")),
                ("biber version: 2.24", (0, "biber version: 2.24\nunexpected", "")),
                ("biber version: 2.24", (0, "biber version: 2.23\n", "")),
                ("biber version: 2.24\nwarning", (0, "biber version: 2.24\n", "")),
                ("biber version: 2.24", (0, "", "")),
                ("biber version: 2.24", subprocess.TimeoutExpired("biber", 10)),
                ("biber version: 2.24", OSError("unavailable")),
                ("biber version: 2.24", UnicodeError("invalid response")),
                ("", None), ("not a version", None)):
            with self.subTest(banner=banner, strict=str(strict)):
                report, _ = self.probe(banner=banner, strict=strict)
                self.assertEqual(report["status"], "blocked")
                self.assertFalse(report["tools"]["biber"]["xdata_options_verified"])
                self.assertIn("biber --dieonwarning", report["capabilities"]["article_xdata"]["missing"])
                for route in ("article_bibtex", "tex", "docx"):
                    self.assertEqual(report["capabilities"][route]["status"], "available")

    def test_ordinary_routes_do_not_probe_biber(self):
        for route in ("docx", "tex", "article_bibtex"):
            with self.subTest(route=route):
                report, commands = self.probe(request=route)
                self.assertEqual(report["status"], "ready")
                self.assertNotIn("biber", report["tools"])
                self.assertFalse(any(c[0] == "biber" for c in commands))
                self.assertEqual(report["capabilities"]["article_xdata"]["status"], "not_requested")

    def test_incompatible_biber_fails_before_reading_xdata_and_exposes_only_a_fixed_reason(self):
        from unittest.mock import patch
        from article_number_projection import conversion_failure_reason, resolve_xdata
        row = dict(id="a", type="article", xdata="b", eid="", articleno="", **{"article-number": ""})
        base = dict(id="b", type="", xdata="", eid="e0012")
        warning = 'Warning--entry type for "b" isn\'t style-file defined'
        reason = "XDATA requires Biber with --dieonwarning"
        result = subprocess.CompletedProcess(["biber"], 2, "", "unknown option /private/sample.bib")
        with patch("article_number_projection.shutil.which", return_value="biber"), \
                patch("subprocess.run", return_value=result) as call, \
                self.assertRaisesRegex(ValueError, reason):
            resolve_xdata({"a": row, "b": base}, ROOT, warning, "biblatex")
        self.assertEqual(call.call_count, 1)
        self.assertEqual(call.call_args.args[0][-1], "--version")
        self.assertIn(reason, conversion_failure_reason("article-number projection on hold: " + reason))
        self.assertEqual(conversion_failure_reason("article-number projection on hold: " + reason +
                                                   " /private/sample.bib"), "LaTeX to DOCX conversion failed")


@unittest.skipUnless(shutil.which("pandoc"), "requires Pandoc")
class ArticleNumberConversionTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="article number ")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.tex = self.root / "source.tex"
        self.cfg = self.root / "settings.yml"
        self.style = self.root / "verified.csl"
        shutil.copyfile(STYLE, self.style)
        self.db = self.root / "external.json"
        self.output = self.root / "converted.docx"
        self.manifest = self.root / "conversion.json"
        self.config()

    def config(self, **change):
        opts = {"article_number_edition": EDITION, "database_file": self.db.name,
                "csl_file": self.style.name, **change}
        self.cfg.write_text(yaml.safe_dump({"bibliography": opts}), encoding="utf-8")

    def cite(self, *keys):
        self.tex.write_text("\\documentclass{article}\n\\begin{document}\n"
                            "Test \\cite{" + ",".join(keys) + "}.\n"
                            "\\printbibliography\n\\end{document}\n", encoding="utf-8")

    def json_input(self, *rows):
        self.db.write_text(json.dumps(rows, ensure_ascii=False), encoding="utf-8")
        self.cite(*(row["id"] for row in rows))

    def bib_input(self, entries, *, extra=""):
        self.db = self.root / "external.bib"
        self.db.write_text(extra + "".join(bib(k, v) for k, v in entries.items()), encoding="utf-8")
        self.cite(*entries)
        self.config()

    def convert(self, *extra, legacy=False, error=None):
        before = {p: digest(p) for p in self.root.iterdir() if p.is_file()}
        cmd = ["bash", str(ROOT / "convert.sh"), str(self.tex), str(self.output),
               "--manifest", str(self.manifest)]
        if not legacy:
            cmd += ["--config", str(self.cfg)]
        result = subprocess.run([*cmd, *extra], cwd=ROOT, capture_output=True,
                                text=True, env={**os.environ, "PYTHON": sys.executable}, timeout=120)
        self.assertEqual(before, {p: digest(p) for p in before})
        if error:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn(error, result.stderr)
            self.assertFalse(self.output.exists())
            self.assertFalse(self.manifest.exists())
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        text = "\n".join(p.text for p in Document(self.output).paragraphs)
        data = json.loads(self.manifest.read_text(encoding="utf-8"))
        self.assertEqual(data["artifact"]["sha256"], digest(self.output))
        self.assertEqual(data["sources"]["bibliography"],
                         {"path": str(self.db.resolve()), "sha256": digest(self.db)})
        return text, data

    def test_pinned_json_projects_only_explicit_page_less_journal_identifiers(self):
        self.json_input(article("alpha", issue="4", **{"article-number": "e00901"}),
                        article("beta", **{"article-number": "104321"}),
                        article("gamma", issue="2", page="101-109"),
                        article("delta", issue="3", page="201-209", **{"article-number": "e98765"}),
                        article("epsilon", issue="7"))
        text, data = self.convert()
        for value in ("e00901", "104321", "101-109", "201-209"):
            self.assertEqual(text.count(value), 1, text)
        self.assertNotIn("e98765", text)
        self.assertIn("15（7）.", text)
        self.assertIn("15：104321.", text)
        self.assertEqual(data["sources"]["csl"]["sha256"], digest(self.style))
        proof = data["article_number_projection"]
        self.assertEqual(proof["edition"], EDITION)
        self.assertIsNone(proof["school_adoption"])
        self.assertEqual([r["id"] for r in proof["external_candidates"]], ["alpha", "beta"])
        self.assertNotEqual(proof["display_sha256"], digest(self.db))
        self.assertFalse(proof["native_verified"])
        with ZipFile(self.output) as archive:
            self.assertIn(b"REF0001", archive.read("word/document.xml"))

    @unittest.skipUnless(shutil.which("bibtex"), "requires native BibTeX")
    def test_native_bibtex_disambiguates_three_fields_pages_and_issue(self):
        self.bib_input({"ax": "number={4}, eid={e67890}", "bx": "number={4}, article-number={e67891}",
                        "cx": "number={4}, articleno={e67892}", "dx": "number={4}, pages={12--17}",
                        "ex": "number={104321}", "fx": "number={4}, eid={e67893}, pages={12--17}"})
        text, data = self.convert()
        self.assertEqual([text.count(n) for n in ("e67890", "e67891", "e67892")], [1, 1, 1], text)
        self.assertEqual(text.count("12-17"), 2)
        self.assertIn("15（104321）.", text)
        self.assertNotIn("e67893", text)
        proof = data["article_number_projection"]
        self.assertEqual({r["id"]: r["source_fields"] for r in proof["external_candidates"]},
                         {"ax": ["eid"], "bx": ["article-number"], "cx": ["articleno"]})
        self.assertIn("BibTeX", proof["bibtex"]["version"])

    @unittest.skipUnless(shutil.which("bibtex"), "requires native BibTeX")
    def test_mixed_bibliography_journal_projection_preserves_other_numbers(self):
        other = (
            "@thesis{study,author={Doe, Ada},title={Local study},type={phdthesis},"
            "institution={Sample Institute},location={Test City},year={2025}}\n"
            "@report{brief,author={Doe, Ada},title={Local brief},type={techreport},"
            "institution={Test Lab},number={R-0418},location={Test City},year={2025}}\n"
            "@patent{device,author={Doe, Ada},title={Local device},type={patent},"
            "number={P-0158733},location={Test City},date={2025-02-11}}\n"
        )
        for suffix in (".bib", ".bibtex"):
            with self.subTest(reader=suffix):
                self.output = self.root / ("mixed" + suffix + ".docx")
                self.manifest = self.root / ("mixed" + suffix + ".json")
                self.db = self.root / ("source" + suffix)
                self.db.write_text(other + bib("j", "number={3}, eid={e021734}"), encoding="utf8")
                self.config()
                self.cite("device", "j", "study", "brief")
                text, data = self.convert()
                self.assertIn("study[D]", text)
                self.assertIn("Test City：Sample Institute", text)
                self.assertIn("Test City：Test Lab", text)
                self.assertIn("R-0418[R]", text)
                self.assertIn("P-0158733[P]", text)
                self.assertIn("15（3）：e021734", text)
                for value in ("e021734", "R-0418", "P-0158733"):
                    self.assertEqual(text.count(value), 1, text)
                proof = data["article_number_projection"]
                self.assertEqual(proof["bibtex"]["bst_sha256"], digest(ROOT / "resources/article-identifiers.bst"))
                self.assertEqual(proof["bibtex"]["non_journal_sources"], [
                    {"id": "study", "type": "thesis", "number": None},
                    {"id": "brief", "type": "report", "number": "R-0418"},
                    {"id": "device", "type": "patent", "number": "P-0158733"}])
                self.assertEqual([r["id"] for r in proof["external_candidates"]], ["j"])
                self.assertEqual([(r["id"], r["state"], r["bookmark"]) for r in proof["output_check"]],
                                 [("j", "matched", "REF0002")])
                self.assertFalse(proof["native_verified"] or proof["submission_ready"])

    @unittest.skipUnless(shutil.which("bibtex") and shutil.which("biber"), "requires Biber and BibTeX")
    def test_mixed_bibliography_xdata_parent_is_separate_from_report(self):
        self.bib_input({"j": "number={3}, xdata={base}"}, extra=(
            "@xdata{base,eid={e023456}}\n"
            "@report{brief,author={Doe, Ada},title={Local brief},type={techreport},"
            "institution={Test Lab},number={R-0123},location={Test City},year={2025}}\n"))
        self.cite("brief", "j")
        text, data = self.convert()
        self.assertIn("R-0123[R]", text)
        self.assertIn("15（3）：e023456", text)
        proof = data["article_number_projection"]
        self.assertEqual(proof["bibtex"]["xdata"]["bindings"],
                         [{"child": "j", "parent": "base", "eid": "e023456"}])
        self.assertEqual([(r["id"], r["source_fields"]) for r in proof["external_candidates"]],
                         [("j", ["xdata.eid"])])

    def test_mixed_bibliography_type_and_number_must_survive_import(self):
        from article_number_projection import project
        for kind in ("thesis", "report", "patent"):
            raw = {"id": "other", "type": kind, "number": "0071"}
            row = dict(raw)
            with self.subTest(kind=kind):
                self.assertEqual(project([row], {"other": raw}), ([row], []))
            for updates, reason in (({"type": "book"}, "non-journal source type mismatch"),
                                   ({"type": "article-journal"}, "non-journal source type mismatch"),
                                   ({"number": "71"}, "non-journal source number mismatch"),
                                   ({"number": None}, "non-journal source number mismatch"),
                                   ({"article-number": "A3"}, "ambiguous non-journal fields"),
                                   ({"issue": "4"}, "ambiguous non-journal fields")):
                with self.subTest(kind=kind, updates=updates), self.assertRaisesRegex(ValueError, reason):
                    project([{**row, **updates}], {"other": raw})
            for field in ("eid", "articleno", "article-number", "issue", "unsupported_fields"):
                with self.subTest(kind=kind, field=field), self.assertRaisesRegex(ValueError, "ambiguous non-journal fields"):
                    project([row], {"other": {**raw, field: "e0023"}})

    @unittest.skipUnless(shutil.which("bibtex"), "requires native BibTeX")
    def test_mixed_bibliography_unknown_and_ambiguous_types_still_hold(self):
        for kind, field, reason in (
            ("unreviewed", "number={R-12}", "ambiguous BibTeX input or unsupported entry type"),
            ("report", "eid={e005}", "ambiguous non-journal fields"),
            ("thesis", "article_number={e005}", "ambiguous non-journal fields"),
            ("patent", "issue={5}", "ambiguous non-journal fields"),
        ):
            with self.subTest(kind=kind, field=field):
                self.bib_input({"j": "number={3}, eid={e004}"}, extra=(
                    "@" + kind + "{other,title={Local fixture},author={Doe, Ada},year={2025}," + field + "}\n"))
                self.cite("other", "j")
                self.convert(error=reason)

    @unittest.skipUnless(shutil.which("bibtex"), "requires native BibTeX")
    def test_mixed_bibliography_patent_number_must_not_be_replaced_by_library(self):
        for key, field in (("missing", ""), ("competing", "number={P-00777},library={Q0005},")):
            with self.subTest(key=key):
                self.output = self.root / (key + ".docx")
                self.manifest = self.root / (key + ".json")
                self.bib_input({"j": "number={3}, eid={e004}"}, extra=(
                    "@patent{device,author={Doe, Ada},title={Local device},type={patent},"
                    + field + "location={Test City},date={2025-02-11}}\n"))
                self.cite("device", "j")
                self.convert(error="missing or conflicting patent number")

    def test_mixed_bibliography_no_projection_for_other_document_types(self):
        from article_number_projection import project
        other = [{"id": "doc", "type": "report", "number": "0071", "page": "88-93"},
                 {"id": "pat", "type": "patent", "number": "P-044", "call-number": "P-044"},
                 {"id": "study", "type": "thesis"}]
        source = {"doc": {"id": "doc", "type": "report", "number": "0071", "pages": "88--93"},
                  "pat": {"id": "pat", "type": "patent", "number": "P-044"},
                  "study": {"id": "study", "type": "thesis"}}
        displayed, candidates = project(other, source)
        self.assertEqual((displayed, candidates), (other, []))
        self.assertIsNot(displayed[0], other[0])
        with self.assertRaisesRegex(ValueError, "source page lost"):
            project([{**other[0], "page": None}, *other[1:]], source)
        with self.assertRaisesRegex(ValueError, "non-journal source number mismatch"):
            project([{**other[0], "number": 71}, *other[1:]], source)

    @unittest.skipUnless(shutil.which("bibtex"), "requires native BibTeX")
    def test_mixed_bibliography_real_entry_cannot_become_an_xdata_parent(self):
        self.bib_input({"j": "xdata={source}, number={3}"}, extra="@report{source,eid={e005}}\n")
        self.convert(error="XDATA requires one EID-only parent")

    @unittest.skipUnless(shutil.which("bibtex"), "requires native BibTeX")
    def test_mixed_bibliography_inline_record_does_not_inherit_report_number(self):
        self.bib_input({"j": "number={3}, eid={e023456}"}, extra=(
            "@report{overlap,author={Doe, Ada},title={Local brief},type={techreport},"
            "institution={Test Lab},number={R-0567},location={Test City},year={2025}}\n"))
        self.cite("overlap", "j")
        inline = self.root / "metadata.yml"
        inline.write_text(yaml.safe_dump({"references": [article("overlap", issue="6")]}), encoding="utf8")
        text, data = self.convert("--metadata", str(inline))
        self.assertNotIn("R-0567", text)
        self.assertIn("15（6）.", text)
        self.assertIn("15（3）：e023456", text)
        receipt = data["article_number_projection"]
        self.assertEqual(receipt["inline_same_id"], ["overlap"])
        self.assertEqual(receipt["bibtex"]["non_journal_sources"],
                         [{"id": "overlap", "type": "report", "number": "R-0567"}])

    @unittest.skipUnless(shutil.which("bibtex"), "requires native BibTeX")
    def test_mixed_bibliography_preparation_retains_both_identifiers(self):
        from current_session import inspect_session
        self.bib_input({"j": "number={3}, eid={e023456}"}, extra=(
            "@report{brief,author={Doe, Ada},title={Local brief},type={techreport},"
            "institution={Test Lab},number={R-0123},location={Test City},year={2025}}\n"))
        self.cite("brief", "j")
        original = digest(self.db)
        status = self.prepare_school_session("参考文献著录应采用 GB/T 7714-2025。")
        self.assertFalse(status["blocked_reasons"] or status["submission_ready"])
        work = self.root / "work"
        document = Document(work / "source-conversion/source.docx")
        text = "\n".join(p.text for p in document.paragraphs)
        self.assertIn("R-0123[R]", text)
        self.assertIn("15（3）：e023456", text)
        self.assertEqual(digest(self.db), original)
        self.assertFalse(inspect_session(work)["blocked_reasons"])

    @unittest.skipUnless(shutil.which("bibtex"), "requires native BibTeX")
    def test_mixed_bibliography_preparation_holds_before_competing_patent_output(self):
        self.bib_input({"j": "number={3}, eid={e004}"}, extra=(
            "@patent{device,author={Doe, Ada},title={Local device},type={patent},"
            "number={P-00777},library={Q0005},location={Test City},date={2025-02-11}}\n"))
        self.cite("device", "j")
        reason = "missing or conflicting patent number"
        with self.assertRaisesRegex(ValueError, reason):
            self.prepare_school_session("参考文献著录应采用 GB/T 7714-2025。")
        work = self.root / "work"
        manifest = json.loads((work / "pipeline-manifest.json").read_bytes())
        self.assertEqual(manifest["status"], "failed")
        self.assertIn(reason, manifest["reason"])
        for private in ("P-00777", "Q0005", str(self.root)):
            self.assertNotIn(private, manifest["reason"])
        for path in ("source.docx", "conversion-manifest.json"):
            self.assertFalse((work / "source-conversion" / path).exists())

    @unittest.skipUnless(shutil.which("bibtex"), "requires native BibTeX")
    def test_mixed_bibliography_publisher_place_matches_the_selected_source(self):
        for key, source in (("location", "location={Test City}"), ("address", "address={Test City}"),
                            ("both", "address={Test City},location={Test City}")):
            with self.subTest(source=key):
                self.db = self.root / (key + ".bibtex")
                self.output = self.root / (key + ".docx")
                self.manifest = self.root / (key + ".json")
                self.db.write_text(
                    "@book{book,title={Local book},author={Doe, Lin},year={2025},publisher={Test Press},"
                    + source + "}\n"
                    "@thesis{study,title={Local study},author={Doe, Lin},year={2025},institution={Home Institute},"
                    "type={phdthesis}," + source + "}\n"
                    "@report{brief,title={Local brief},author={Doe, Lin},year={2025},institution={Test Lab},"
                    "type={techreport},number={R-001}," + source + "}\n" + bib("j", "eid={e01234}, number={4}"),
                    encoding="utf8")
                self.config()
                self.cite("j", "study", "brief", "book")
                text, data = self.convert()
                for publisher in ("Test Press", "Home Institute", "Test Lab"):
                    self.assertIn("Test City：" + publisher, text)
                self.assertIn("15（4）：e01234", text)
                receipt = data["article_number_projection"]
                self.assertEqual(receipt["reader"], "bibtex")
                locations = receipt["bibtex"].get("publisher_place_checks", [])
                self.assertEqual([r["id"] for r in locations], ["book", "study", "brief"] if key == "location" else [])
                for r in locations:
                    self.assertEqual((r["source_field"], r["display_field"], r["confirmed_by"]),
                                     ("location", "publisher-place", "biblatex"))
                    self.assertEqual(r["value_sha256"], hashlib.sha256(b"Test City").hexdigest())
                if locations:
                    self.assertEqual([q["state"] for q in receipt["publisher_place_output"]], ["matched"] * 3)
                else:
                    self.assertNotIn("publisher_place_output", receipt)

    @unittest.skipUnless(shutil.which("bibtex"), "requires native BibTeX")
    def test_mixed_bibliography_conflicting_publication_places_hold_before_output(self):
        for ext in (".bib", ".bibtex"):
            orders = ("address={City A},location={City B}", "location={City B},address={City A}")
            for i, order in enumerate(orders):
                with self.subTest(reader=ext, fields=order):
                    stem = f"refs-{i}{ext}"
                    self.db = self.root / stem
                    self.output = self.root / (stem + ".docx")
                    self.manifest = self.root / (stem + ".json")
                    self.db.write_text(
                        "@report{brief,title={Local brief},author={Doe, Lin},year={2025},institution={Test Lab},"
                        "type={techreport},number={R-001}," + order + "}\n" + bib("j", "eid={e01234}, number={4}"),
                        encoding="utf8")
                    self.config()
                    self.cite("j", "brief")
                    self.convert(error="conflicting publication places")

    @unittest.skipUnless(shutil.which("bibtex"), "requires native BibTeX")
    def test_mixed_bibliography_preserves_ordinary_book_imports(self):
        from article_number_projection import bibtex_records, project
        for field, address in (("address", "Main | South"), ("location", "Main | South"),
                               ("address", "Southern California International University Medical Department")):
            with self.subTest(field=field, value=address), tempfile.TemporaryDirectory() as tmp:
                source = ("@book{b,title={Sample},author={Doe, Lin},year={2025},publisher={Sample Press},"
                          + field + "={" + address + "}}\n" + bib("j", "eid={e12345}")).encode()
                rows, native, proof = bibtex_records(source, Path(tmp), Path(shutil.which("pandoc")), "bibtex")
                self.assertNotIn("publisher_place_checks", proof)
                self.assertNotIn("location", native["b"])
                display, _ = project(rows, native)
                self.assertEqual(display[0], rows[0])
                if field == "address":
                    self.assertEqual(display[0]["publisher-place"], address)

    @unittest.skipUnless(shutil.which("bibtex"), "requires native BibTeX")
    def test_mixed_bibliography_place_check_uses_saved_reference_after_marker(self):
        from article_number_projection import verify_conversion
        self.db = self.root / "source.bibtex"
        self.db.write_text(
            "@report{brief,title={Test City record},author={Doe, Lin},year={2025},institution={Test Lab},"
            "type={techreport},number={R-001},location={Test City}}\n"
            "@book{book,title={Uncited book},author={Doe, Lin},year={2025},publisher={Test Press},"
            "location={London}}\n"
            "@thesis{study,title={Thesis},author={Doe, Lin},year={2025},institution={Study Institute},"
            "type={phdthesis},location={Beijing}}\n" + bib("j", "eid={e12345}"), encoding="utf8")
        self.config()
        self.cite("j", "study", "brief")
        meta = self.root / "metadata.yaml"
        meta.write_text(yaml.safe_dump({"references": [article("study", issue="6")]}), encoding="utf8")
        text, data = self.convert("--metadata", str(meta))
        self.assertIn("[R]. Test City：Test Lab", text)
        self.assertNotIn("Beijing", text)
        self.assertNotIn("London", text)
        receipt = data["article_number_projection"]
        self.assertEqual([(row["id"], row["state"]) for row in receipt["publisher_place_output"]],
                         [("brief", "matched"), ("book", "absent_from_bibliography"),
                          ("study", "inline_precedence")])
        self.assertEqual(receipt["publisher_place_output"][0]["bookmark"], "REF0003")
        verify_conversion(data, expected_docx=self.output)
        # A place in the title must not substitute for a deleted publication place.
        revised = self.root / "changed.docx"
        item = Document(self.output)
        row = next(p for p in item.paragraphs if "[R]" in p.text)
        row.text = row.text.replace("Test City：", "")
        self.assertIn("test city", row.text.lower())
        item.save(revised)
        data["artifact"].update(path=str(revised), sha256=digest(revised))
        with self.assertRaisesRegex(ValueError, "publication place changed or missing"):
            verify_conversion(data, expected_docx=revised)

    @unittest.skipUnless(shutil.which("bibtex"), "requires native BibTeX")
    def test_mixed_bibliography_uncited_thesis_allows_verified_article(self):
        self.db = self.root / "source.bib"
        self.db.write_text(
            "@article{a, author={Example, Juno}, title={Blind Composite}, journal={Synthetic Journal}, "
            "volume={6}, year={2025}, eid={e007}}\n"
            "@thesis{b,author={Example, Joe},title={Thesis},year={2024},institution={Synthetic Labs}}\n",
            encoding="utf8")
        self.config()
        self.cite("a")
        text, data = self.convert()
        self.assertIn("Synthetic Journal，2025，6：e007.", text)
        self.assertNotIn("Synthetic Labs", text)
        receipt = data["article_number_projection"]
        self.assertEqual(receipt["bibtex"]["non_journal_sources"], [{"id": "b", "type": "thesis", "number": None}])
        self.assertEqual([(e["id"], e["state"], e["bookmark"]) for e in receipt["output_check"]],
                         [("a", "matched", "REF0001")])
        self.assertNotIn("publisher_place_output", receipt)

    def test_mixed_bibliography_saved_place_needs_a_complete_location(self):
        from article_number_projection import check_place_text
        place = "Test City"
        record = {"source_type": "book", "length": len(place),
                  "value_sha256": hashlib.sha256(place.encode()).hexdigest()}
        for value in ("Test City：Press", "Test City，2025", "Test City.", "3rd ed. Test City：Press"):
            check_place_text(record, "Title[M]. " + value)
        for value in ("Test City.Other：Press", "Test City West：Press", "Other：Test City，2025",
                      "Other：Press，2025", "Test City-East：Press"):
            with self.subTest(value=value), self.assertRaisesRegex(ValueError, "publication place changed"):
                check_place_text(record, "Test City[M]. " + value)

    def test_mixed_bibliography_place_confirmation_needs_a_single_exact_difference(self):
        from article_number_projection import verify_publisher_places, project
        first = {"id": "k", "type": "report", "title": "First"}
        source = {"id": "k", "type": "report", "location": "City A"}
        second = {**first, "publisher-place": "City A"}
        for other in ({**second, "title": "Second"}, {**second, "type": "book"},
                      {**second, "publisher-place": "City B"}, {**second, "id": "h"},
                      {**second, "number": "R-8"}, {**second, "author": [{"family": "Other"}]}, first):
            with self.subTest(row=other), self.assertRaisesRegex(ValueError, "unverified publication place"):
                verify_publisher_places([first], {"k": dict(source)}, "bibtex", lambda: [other])
        with self.assertRaisesRegex(ValueError, "unverified publication place"):
            verify_publisher_places([first], {"k": dict(source)}, "biblatex", lambda: [second])
        with self.assertRaisesRegex(ValueError, "duplicate or missing source ID"):
            verify_publisher_places([first], {"k": dict(source)}, "bibtex", lambda: [second, second])
        records = {"k": dict(source)}
        proof = verify_publisher_places([first], records, "bibtex", lambda: [second])
        self.assertEqual([q["id"] for q in proof], ["k"])
        self.assertEqual(project([first], records), ([second], []))
        self.assertNotIn("publisher-place", first)
        self.assertNotIn("verified_publisher_place", source)
        for bad in (" ", "\u200b", "City\nA", "{City}", "<i>City</i>"):
            with self.subTest(value=bad), self.assertRaisesRegex(ValueError, "unverified publication place"):
                verify_publisher_places([first], {"k": {**source, "location": bad}}, "bibtex",
                                        lambda: [{**second, "publisher-place": bad}])

    def test_legacy_2015_remains_default_even_with_article_number(self):
        self.json_input(article("legacy", issue="4", **{"article-number": "e00901"}))
        text, data = self.convert("--bibliography", str(self.db), legacy=True)
        self.assertNotIn("e00901", text)
        self.assertNotIn("article_number_projection", data)
        self.assertEqual(data["sources"]["csl"]["sha256"],
                         digest(ROOT / "csl/china-national-standard-gb-t-7714-2015-numeric.csl"))

    def test_incompatible_style_no_projection_or_docx(self):
        self.json_input(article("example", **{"article-number": "e111"}))
        self.style.write_bytes((ROOT / "csl/gb-t-7714-2015-numeric.csl").read_bytes())
        self.convert(error="2025 numeric CSL")

    def test_edition_is_explicit_not_inferred_from_style_filename(self):
        self.json_input(article("example", **{"article-number": "e111"}))
        self.config(article_number_edition="GB/T 7714-2015")
        self.convert(error="explicit GB/T 7714-2025")

    @unittest.skipUnless(shutil.which("bibtex"), "requires native BibTeX")
    def test_inline_metadata_keeps_precedence_over_external_bibtex(self):
        self.bib_input({"samekey": "eid={e67890}"})
        inline = self.root / "inline.yaml"
        inline.write_text(yaml.safe_dump({"references": [article("samekey", title="Inline wins")]}),
                          encoding="utf-8")
        text, data = self.convert("--metadata", str(inline))
        self.assertIn("Inline wins", text)
        self.assertNotIn("e67890", text)
        self.assertEqual(data["sources"]["metadata"]["sha256"], digest(inline))
        self.assertEqual(data["article_number_projection"]["external_candidates"][0]["id"], "samekey")
        self.assertNotIn("rendered", data["article_number_projection"])

    @unittest.skipUnless(shutil.which("bibtex"), "requires native BibTeX")
    def test_conflicting_aliases_and_xdata_overrides_hold(self):
        self.bib_input({"conflict": "eid={A01}, article-number={B01}"})
        self.convert(error="conflicting article identifiers")
        self.bib_input({"inherited": "xdata={base}, number={4}",
                        "override": "xdata={base}, eid={e00456}, number={4}"},
                       extra="@xdata{base, eid={e00123}}\n")
        self.convert(error="XDATA")

    def prepare_school_session(self, written, template=None, *, with_inventory=False):
        from current_session import prepare_session
        from validation_budget import initialize_campaign
        req, work, campaign = (self.root / name for name in ("written.docx", "work", "campaign"))
        document = Document()
        document.add_paragraph(written)
        document.save(req)
        options = {}
        if template is not None:
            doc = Document()
            doc.add_paragraph(template)
            options["style_template"] = self.root / "official.docx"
            doc.save(options["style_template"])
        if with_inventory:
            inventory = self.root / "inventory.json"
            inventory.write_text(json.dumps({"schema": "thesis-source-evidence-input/v1",
                                             "figures": [], "audits": []}), encoding="utf-8")
            options["source_evidence_contract"] = inventory
        initialize_campaign(campaign)
        return prepare_session(req, self.tex, work, campaign, tex_overlay=self.cfg, **options)

    def test_school_2015_stops_even_when_overlay_requests_2025(self):
        self.json_input(article("example", **{"article-number": "e111"}))
        with self.assertRaisesRegex(ValueError, "school bibliography edition"):
            self.prepare_school_session("参考文献著录按 GB/T 7714—2015。")
        self.assertFalse((self.root / "work/source-conversion/source.docx").exists())

    def test_conflicting_actual_template_stops_before_conversion(self):
        self.json_input(article("example", **{"article-number": "e111"}))
        with self.assertRaisesRegex(ValueError, "school bibliography edition"):
            self.prepare_school_session("参考文献采用 GB/T 7714-2025。", "参考文献采用 GB/T 7714-2015。")
        self.assertFalse((self.root / "work/source-conversion/source.docx").exists())

    def test_example_alone_does_not_authorize_an_edition(self):
        self.json_input(article("example", **{"article-number": "e111"}))
        with self.assertRaisesRegex(ValueError, "school bibliography edition"):
            self.prepare_school_session("[1] 某标准 GB/T 7714-2025[S].")

    def test_current_session_binds_external_database_and_style_at_resume(self):
        from current_session import inspect_session, session_context
        self.json_input(article("example", **{"article-number": "e111"}))
        status = self.prepare_school_session("参考文献著录应采用 GB/T 7714-2025。")
        self.assertFalse(status["blocked_reasons"])
        work = self.root / "work"
        ctx = session_context(work)
        self.assertEqual(ctx["manifest"]["article_number_authority"]["written_edition"], EDITION)
        self.assertIn("e111", "\n".join(p.text for p in Document(work / "source-conversion/source.docx").paragraphs))
        self.assertFalse(status["submission_ready"])
        for path in (self.db, self.style):
            with self.subTest(file=path.name):
                original = path.read_bytes()
                path.write_bytes(original + b"\n")
                self.assertIn("tex_overlay_changed_or_unbound", inspect_session(work)["blocked_reasons"])
                path.write_bytes(original)
        self.assertFalse(inspect_session(work)["blocked_reasons"])

    def test_review_inventory_includes_original_database_and_csl(self):
        from current_session import session_context
        from source_review_inventory import session_source_inventory
        self.json_input(article("example", **{"article-number": "e111"}))
        status = self.prepare_school_session("参考文献著录应采用 GB/T 7714-2025。", with_inventory=True)
        self.assertFalse(status["blocked_reasons"])
        work = self.root / "work"
        ctx = session_context(work)
        inventory, payload = session_source_inventory(work, ctx["config"], ctx["manifest"])
        files = dict(payload)
        self.assertEqual(files["sources/inputs/external.json"], self.db.read_bytes())
        self.assertEqual(files["sources/inputs/verified.csl"], self.style.read_bytes())
        self.assertIn("sources/inputs/settings.yml", files)
        self.assertNotIn("sources/inputs/display.json", files)

    @unittest.skipUnless(shutil.which("bibtex") and shutil.which("biber"),
                         "requires native BibTeX and Biber")
    def test_single_eid_xdata_and_local_control_are_separate_sources(self):
        self.bib_input({"inherited": "xdata={parent}, number={4}",
                        "local": "eid={e00456}, number={4}"},
                       extra="@xdata{parent, eid={e00123}}\n")
        text, data = self.convert()
        self.assertEqual([text.count(n) for n in ("e00123", "e00456")], [1, 1], text)
        self.assertNotIn("parent", text)
        proof = data["article_number_projection"]
        self.assertEqual(proof["source_rows"], 2)
        self.assertEqual(proof["bibtex"]["xdata"]["bindings"],
                         [{"child": "inherited", "parent": "parent", "eid": "e00123"}])
        self.assertIn("biber", proof["bibtex"]["xdata"]["version"].lower())
        self.assertEqual(proof["external_candidates"][0]["source_fields"], ["xdata.eid"])

    @unittest.skipUnless(shutil.which("bibtex"), "requires native BibTeX")
    def test_multiple_xdata_bases_and_source_page_conflicts_are_not_guessed(self):
        self.bib_input({"child": "xdata={base,other}"},
                       extra="@xdata{base,eid={e123}}\n@xdata{other,eid={e234}}\n")
        self.convert(error="XDATA")
        self.bib_input({"child": "xdata={base}"}, extra="@xdata{base,eid={e123},pages={3--9}}\n")
        self.convert(error="XDATA")

    def test_malformed_and_duplicate_json_never_emit_output(self):
        self.cite("example")
        self.db.write_text('[{"id":"example","id":"other","type":"article-journal"}]')
        self.convert(error="duplicate JSON object key")
        self.json_input(article("example"), article("example"))
        self.convert(error="duplicate or missing source ID")
        self.json_input(article("example", **{"article-number": "x|bad"}))
        self.convert(error="unsupported CSL article identifier")
        self.json_input(article("example", **{"page-first": "001", "article-number": "e111"}))
        self.convert(error="incomplete source pagination")

    def test_durable_checkpoint_includes_external_source_bytes(self):
        from current_session import session_context
        from durable_checkpoint import make_plan
        self.json_input(article("example", **{"article-number": "e111"}))
        self.prepare_school_session("参考文献采用 GB/T 7714-2025。")
        work = self.root / "work"
        cfg = session_context(work)["config"]
        runtime = self.root / "runtime.zip"
        runtime.write_bytes(b"anonymous plan only")
        with tempfile.TemporaryDirectory() as store:
            plan = make_plan(self.root, store, self.root / "campaign", work, runtime,
                             cfg["campaign_id"], cfg["run_id"], digest(runtime), [])
        self.assertIn("external.json", plan["selection"])
        self.assertIn("verified.csl", plan["selection"])

    def test_ambiguous_duplicate_overlay_must_not_select_a_later_edition(self):
        self.json_input(article("example", **{"article-number": "e111"}))
        self.cfg.write_text("bibliography:\n  article_number_edition: GB/T 7714-2015\n"
                            "  article_number_edition: GB/T 7714-2025\n"
                            "  database_file: external.json\n  csl_file: verified.csl\n")
        self.convert(error="duplicate projection setting")

    def test_duplicate_cli_bibliography_cannot_silently_choose_last_source(self):
        self.json_input(article("example", **{"article-number": "e111"}))
        other = self.root / "other.json"
        other.write_bytes(self.db.read_bytes())
        self.convert("--bibliography", str(other), "--bibliography", str(self.db),
                     error="multiple bibliography options")

    def test_metadata_cannot_reintroduce_an_unbound_database(self):
        self.json_input(article("example", **{"article-number": "e111"}))
        inline = self.root / "extra.yaml"
        inline.write_text("bibliography: ignored.bib\n")
        self.convert("--metadata", str(inline), error="another bibliography or style")

    def test_unbound_page_first_or_different_id_candidate_must_hold(self):
        from article_number_projection import project
        row = article("journal", issue="2", **{"article-number": "e007"})
        raw = {"id": "journal", "type": "article", "eid": "e009", "number": "2", "pages": ""}
        with self.assertRaisesRegex(ValueError, "source ID mismatch"):
            project([row], {"other": raw})
        with self.assertRaisesRegex(ValueError, "conflicting article identifiers"):
            project([row], {"journal": raw})
        with self.assertRaisesRegex(ValueError, "source issue mismatch"):
            project([row], {"journal": {**raw, "eid": "e007", "number": "9"}})
        with self.assertRaisesRegex(ValueError, "source page lost"):
            project([row], {"journal": {**raw, "eid": "e007", "pages": "3--4"}})

    @unittest.skipUnless(shutil.which("bibtex"), "requires native BibTeX")
    def test_bibtex_string_macro_is_read_natively_not_as_a_token(self):
        self.bib_input({"macro": "eid=known, number={4}"},
                       extra='@string{known = "e00072"}\n')
        text, data = self.convert()
        self.assertEqual(text.count("e00072"), 1)
        self.assertNotIn("known", text)
        self.assertEqual(data["article_number_projection"]["external_candidates"][0]["identifier"], "e00072")

    def test_edition_preflight_rejects_indirect_contradictions_and_negative_clauses(self):
        from article_number_projection import school_authority
        self.json_input(article("proof", **{"article-number": "e012345"}))
        positive = "参考文献须按 GB/T 7714—2025 著录。"
        req = self.root / "requirements.docx"
        template = self.root / "template.docx"
        def write(path, *lines):
            doc = Document()
            for line in lines:
                doc.add_paragraph(line)
            doc.save(path)
        for line in ("参考文献暂不允许采用 GB/T 7714—2025。",
                     "参考文献采用 GB/T 7714—2025 的做法一律禁止。",
                     "参考文献格式示例 1 采用 GB/T 7714—2025。",
                     "张甲. 基于 GB/T 7714—2025 的参考文献著录研究中采用的新模式[J]. 模拟期刊，2025。",
                     "参考文献仅建议采用 GB/T 7714—2025，最终版本待定。"):
            with self.subTest(text=line):
                write(req, line)
                with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                    school_authority(self.cfg, req)
        for other in ("参考文献一律使用 GB/T 7714—2015。", "参考文献仅适用 GB/T 7714-2015。",
                      "参考文献格式执行 GB/T 7714（2015 版）。", "参考文献应采用 GB／T 7714—2015。",
                      "参考文献不允许采用 GB/T 7714—2025。"):
            for where in ("written", "template"):
                with self.subTest(text=other, where=where):
                    write(req, positive, other) if where == "written" else write(req, positive)
                    write(template, other)
                    with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                        school_authority(self.cfg, req, None if where == "written" else template)
        write(req, positive)
        self.assertEqual(school_authority(self.cfg, req)["written_edition"], EDITION)

    def test_tampered_school_receipt_is_not_reusable(self):
        from current_session import inspect_session
        self.json_input(article("proof", **{"article-number": "e012345"}))
        self.prepare_school_session("参考文献采用 GB/T 7714-2025。")
        work = self.root / "work"
        manifest = work / "pipeline-manifest.json"
        original = json.loads(manifest.read_text())
        for field, value in (("clause_ids", ["unknown"]), ("requirements_sha256", "a" * 64),
                             ("official_template_sha256", "a" * 64), ("observations_sha256", "a" * 64)):
            with self.subTest(field=field):
                edited = json.loads(json.dumps(original))
                edited["article_number_authority"][field] = value
                manifest.write_text(json.dumps(edited))
                self.assertIn("tex_overlay_changed_or_unbound", inspect_session(work)["blocked_reasons"])
        manifest.write_text(json.dumps(original))
        self.assertFalse(inspect_session(work)["blocked_reasons"])

    def test_duplicate_config_cannot_disable_projection(self):
        self.json_input(article("proof", **{"article-number": "e012345"}))
        old = self.root / "legacy.yaml"
        old.write_text("{}\n")
        self.convert("--config", str(old), error="more than one config")

    def test_ambiguous_inline_metadata_is_rejected(self):
        self.json_input(article("proof", **{"article-number": "e012345"}))
        inline = self.root / "inline.yml"
        inline.write_text("references:\n- id: proof\n  id: other\n  type: article-journal\n")
        self.convert("--metadata", str(inline), error="duplicate projection setting")

    def test_expanded_identifier_cannot_be_reported_as_preserved(self):
        self.json_input(article("expanded", **{"article-number": "09987-3"}),
                        article("short", **{"article-number": "124-8"}))
        text, data = self.convert()
        self.assertIn("15：09987-3.", text)
        self.assertIn("15：124-8.", text)
        self.assertNotIn("09987-09983", text)
        self.assertNotIn("124-128", text)
        self.assertEqual([r["state"] for r in data["article_number_projection"]["output_check"]],
                         ["matched", "matched"])

    def test_unresolved_citation_does_not_create_projected_artifact(self):
        self.json_input(article("valid", **{"article-number": "e00001"}))
        self.cite("valid", "missing")
        self.convert(error="citation missing not found")

    def test_latex_manual_bibliography_cannot_be_silently_discarded(self):
        self.json_input(article("samekey", **{"article-number": "e00001"}))
        self.tex.write_text(self.tex.read_text().replace(
            "\\printbibliography", "\\begin{thebibliography}{9}\n\\bibitem{samekey}Manual entry.\n"
                                   "\\end{thebibliography}"))
        self.convert(error="manual bibliography")

    def test_document_check_distinguishes_cited_inline_and_uncited_records(self):
        self.json_input(article("first", **{"article-number": "00123"}),
                        article("second", **{"article-number": "e00999"}),
                        article("shadow", **{"article-number": "e00888"}),
                        article("unused", **{"article-number": "e00777"}))
        self.cite("second", "shadow", "first")
        inline = self.root / "inline.yml"
        inline.write_text(yaml.safe_dump({"references": [article("shadow", title="Inline wins")]}))
        text, data = self.convert("--metadata", str(inline))
        self.assertIn("Inline wins", text)
        self.assertNotIn("e00888", text)
        self.assertNotIn("e00777", text)
        review = data["article_number_projection"]["output_check"]
        self.assertEqual({r["id"]: r["state"] for r in review},
                         {"first": "matched", "second": "matched", "shadow": "inline_precedence",
                          "unused": "absent_from_bibliography"})
        self.assertEqual([r["bookmark"] for r in review if r["state"] == "matched"],
                         ["REF0003", "REF0001"])

    def test_ambiguous_csl_number_and_bibtex_aliases_cannot_become_implicit_article_ids(self):
        for fields in ({"issue": "3", "number": "3"}, {"number": "01234"},
                       {"eid": "e00123"}, {"articleno": "e0091"},
                       {"eid": "e00999", "article-number": "e00012"}):
            with self.subTest(fields=fields):
                self.json_input(article("journal", **fields))
                self.convert(error="ambiguous CSL journal")

    def test_inline_missing_identifier_support_is_explicit_instead_of_silent_loss(self):
        self.json_input(article("samekey", **{"article-number": "external"}))
        inline = self.root / "metadata.yml"
        inline.write_text(yaml.safe_dump({"references": [article("samekey", **{"article-number": "inline"})]}))
        self.convert("--metadata", str(inline), error="inline article identifier")

    def test_output_and_manifest_paths_are_exclusive(self):
        self.json_input(article("key", **{"article-number": "001234"}))
        self.output.write_bytes(b"unrelated prior version")
        cmd = ["bash", str(ROOT/"convert.sh"), str(self.tex), str(self.output),
               "--config", str(self.cfg), "--manifest", str(self.manifest)]
        result = subprocess.run(cmd, capture_output=True, text=True,
                                env={**os.environ, "PYTHON": sys.executable}, timeout=120)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("separate output", result.stderr)
        self.assertFalse(self.manifest.exists())
        self.assertEqual(self.output.read_bytes(), b"unrelated prior version")

    @unittest.skipUnless(shutil.which("bibtex") and shutil.which("biber"), "requires Biber + BibTeX")
    def test_xdata_unrecognized_metadata_cannot_disappear_before_approval(self):
        self.bib_input({"child": "xdata={parent}, number={4}"},
                       extra="@xdata{parent,eid={e0091},unrelated={E501}}\n")
        self.convert(error="Biber")

    @unittest.skipUnless(shutil.which("bibtex"), "requires BibTeX")
    def test_native_journal_eid_cannot_disappear_after_type_change(self):
        self.bib_input({"mag": "entrysubtype={magazine},eid={e0017}"})
        self.convert(error="non-journal")

    def test_xdata_without_biber_is_a_hold(self):
        from unittest.mock import patch
        from article_number_projection import resolve_xdata
        row = dict(id="a", type="article", xdata="b", eid="", articleno="", **{"article-number": ""})
        base = dict(id="b", type="", xdata="", eid="e0012")
        warning = 'Warning--entry type for "b" isn\'t style-file defined'
        with patch("article_number_projection.shutil.which", return_value=None):
            with self.assertRaisesRegex(ValueError, "requires Biber"):
                resolve_xdata({"a": row, "b": base}, self.root, warning, "biblatex")

    @unittest.skipUnless(shutil.which("bibtex"), "requires BibTeX")
    def test_biblatex_issue_must_not_silently_disappear(self):
        self.bib_input({"numeric": "issue={6}, eid={e737}", "season": "issue={Fall}, eid={e738}"})
        self.convert(error="source issue mismatch")

    @unittest.skipUnless(shutil.which("bibtex"), "requires BibTeX")
    def test_native_misspelled_identifiers_and_pages_must_not_vanish(self):
        for field in ("article_number", "ArticleNumber", "article-no", "article_no",
                      "page", "PageFirst", "page-first", "page_first"):
            with self.subTest(field=field):
                self.output = self.root / (field + '.docx')
                self.manifest = self.root / (field + '.manifest.json')
                if field.lower().startswith("article"):
                    data = "number={5}, " + field + "={D382}"
                else:
                    data = "number={6}, eid={I097}, " + field + "={42}"
                self.bib_input({"alias": data})
                self.convert(error="unsupported BibTeX article field")

    def test_csl_misspelled_pagination_must_not_allow_identifier_fallback(self):
        for field in ("pages", "Page", "Page_First", "page first"):
            with self.subTest(field=field):
                self.output = self.root / (field + '.docx')
                self.manifest = self.root / (field + '.manifest.json')
                self.json_input(article("alias", **{"article-number": "I097", field: "42"}))
                self.convert(error="unsupported pagination alias")

    def test_blank_pagination_cannot_mask_an_article_number(self):
        self.json_input(article("blank", **{"article-number":"e003", "page": "  "}))
        self.convert(error="blank pagination")

    def test_duplicate_inline_keys_hold_but_external_shadowing_is_allowed(self):
        self.json_input(article("samekey", **{"article-number": "e888"}))
        inline = self.root / "inline.yml"
        inline.write_text(yaml.safe_dump({"references": [article("samekey"),article("samekey")]}))
        self.convert("--metadata", str(inline), error="duplicate or missing source ID")

    def test_last_duplicate_section_cannot_remove_the_edition_gate(self):
        from article_number_projection import requested
        self.json_input(article("proof", **{"article-number": "e012345"}))
        self.cfg.write_text(self.cfg.read_text() + "bibliography:\n  citation_format: numeric\n")
        self.convert(error="duplicate projection setting")
        with self.assertRaisesRegex(ValueError, "duplicate projection setting"):
            requested(self.cfg)

    def auxiliary_files(self, name):
        main = self.root / name
        child = self.root / "chapter.aux"
        main.write_text("\\relax\n\\@input{chapter.aux}\n")
        child.write_text("\\newlabel{sec:a}{{6}{4}}\n")
        self.json_input(article("cited", **{"article-number": "e0211"}))
        self.tex.write_text(self.tex.read_text().replace("\\printbibliography",
                            "见第\\ref{sec:a}章。\n\\printbibliography"))
        return main, child

    def test_auxiliary_graph_includes_actual_explicit_nested_inputs(self):
        main, child = self.auxiliary_files("explicit.aux")
        text, data = self.convert("--aux", str(main))
        self.assertIn("第6章", text)
        aux = [r for r in data["source_dependencies"]["files"] if r.get("role") == "aux"]
        self.assertEqual([x["sha256"] for x in aux], [digest(main), digest(child)])
        self.assertEqual([x["path"] for x in aux], [str(main.resolve()), str(child.resolve())])

    def test_discovered_nested_auxiliary_inputs_rechecked_after_resume(self):
        from current_session import inspect_session, session_context
        from durable_checkpoint import projection_inputs
        main, child = self.auxiliary_files("source.aux")
        status = self.prepare_school_session("参考文献著录应采用 GB/T 7714-2025。")
        self.assertFalse(status["blocked_reasons"])
        work = self.root / "work"
        ctx = session_context(work)
        selected = projection_inputs(work, ctx["config"], ctx["manifest"])
        self.assertIn(str(child.resolve()), selected)
        self.assertIn(str(main.resolve()), selected)
        for path in (main, child):
            with self.subTest(file=path.name):
                original = path.read_bytes()
                path.write_bytes(original + b"\n")
                self.assertIn("tex_overlay_changed_or_unbound", inspect_session(work)["blocked_reasons"])
                path.write_bytes(original)
        self.assertFalse(inspect_session(work)["blocked_reasons"])

    def test_explicit_projection_must_not_validate_as_a_legacy_bibliography(self):
        from validate_artifact import validate
        self.json_input(article("lookup", **{"article-number":"e073"}))
        _, manifest = self.convert()
        report = validate(self.output, self.tex, self.cfg, run_manifest=self.manifest)
        self.assertTrue(report["valid"], report["errors"])
        self.assertEqual(report["citation"]["mode"], "citeproc")
        self.assertEqual(report["hashes"]["bibliography_sha256"], digest(self.db))
        self.assertEqual(report["hashes"]["csl_sha256"], digest(self.style))
        self.assertFalse(validate(self.output, self.tex, self.cfg)["valid"])
        self.db.write_bytes(self.db.read_bytes() + b"\n")
        changed = validate(self.output, self.tex, self.cfg, run_manifest=self.manifest)
        self.assertFalse(changed["valid"])
        self.assertIn("changed projection source", " ".join(changed["errors"]))

    def test_rejected_or_missing_receipt_cannot_validate_as_a_render(self):
        from validate_artifact import validate
        self.json_input(article("proof", **{"article-number":"e103"}))
        _, original = self.convert()
        for mutation in ("missing", "unbound", "incorrect_display", "missing_locator", "wrong_id"):
            with self.subTest(mutation=mutation):
                manifest = json.loads(json.dumps(original))
                receipt = manifest["article_number_projection"]
                if mutation == "missing":
                    del manifest["article_number_projection"]
                elif mutation == "unbound":
                    receipt["sources"]["bibliography"]["sha256"] = "0"*64
                elif mutation == "incorrect_display":
                    receipt["external_candidates"][0]["identifier"] = "E000"
                elif mutation == "missing_locator":
                    receipt["output_check"] = []
                elif mutation == "wrong_id":
                    receipt["output_check"][0]["id"] = "other"
                self.manifest.write_text(json.dumps(manifest))
                self.assertFalse(validate(self.output, self.tex, self.cfg, run_manifest=self.manifest)["valid"])

    def test_bibtex_and_xdata_tool_requirements_have_separate_runtime_probes(self):
        from unittest.mock import patch
        from skill_runtime import probe_capabilities
        real_which = shutil.which
        def only_biber_missing(name):
            return None if name == "biber" else real_which(name)
        with patch("skill_runtime.shutil.which", side_effect=only_biber_missing):
            report = probe_capabilities(ROOT, ["article_xdata"])
        self.assertEqual(report["status"], "blocked")
        self.assertIn("biber", report["capabilities"]["article_xdata"]["missing"])
        self.assertNotIn("biber", report["capabilities"]["article_bibtex"]["missing"])
        self.assertNotIn("bibtex", report["capabilities"]["tex"]["missing"])
        self.assertEqual(report["capabilities"]["word_release"]["status"], "unavailable")

    def test_projection_cannot_silently_accept_a_changed_intermediate(self):
        from current_session import inspect_session
        self.json_input(article("proof", **{"article-number": "e012345"}))
        self.prepare_school_session("参考文献采用 GB/T 7714-2025。")
        work = self.root / "work"
        dest = work / "source-conversion/source.docx"
        original = dest.read_bytes()
        dest.write_bytes(original+b"\n")
        self.assertIn("tex_overlay_changed_or_unbound", inspect_session(work)["blocked_reasons"])
        dest.write_bytes(original)
        self.assertFalse(inspect_session(work)["blocked_reasons"])


    def test_escaped_yaml_keys_still_require_school_edition_authority(self):
        from article_number_projection import requested, school_authority
        self.cfg.write_text('bibliography:\n  "\\u0061rticle_number_edition": "GB/T 7714-2025"\n'
                            '  "\\u0064atabase_file": external.json\n  csl_file: verified.csl\n')
        self.assertTrue(requested(self.cfg))
        school = self.root / "written.docx"
        doc = Document()
        doc.add_paragraph("参考文献采用 GB/T 7714-2015。")
        doc.save(school)
        with self.assertRaisesRegex(ValueError, "edition"):
            school_authority(self.cfg, school)

    def test_article_locator_must_not_match_title_or_identifier_prefix(self):
        from article_number_projection import confirmed_rows
        from lxml import etree
        self.json_input(article("one", title="Title：e110", **{"article-number": "e110"}))
        text, data = self.convert()
        self.assertEqual(text.count("e110"), 2)
        receipt = data["article_number_projection"]
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        with ZipFile(self.output) as z:
            parts = {k: z.read(k) for k in z.namelist()}
        for replacement in ("missing", "e110.7", "e110.7b", "e110-5"):
            with self.subTest(replacement=replacement):
                raw = etree.fromstring(parts["word/document.xml"])
                nodes = [n for n in raw.iter(ns + "t") if "e110" in (n.text or "")]
                left, sep, right = nodes[-1].text.rpartition("e110")
                self.assertEqual(sep, "e110")
                nodes[-1].text = left + replacement + right
                changed = self.root / (replacement + ".docx")
                with ZipFile(changed, "w") as z:
                    for name, original in parts.items():
                        z.writestr(name, etree.tostring(raw) if name == "word/document.xml" else original)
                with self.assertRaisesRegex(ValueError, "article identifier changed"):
                    confirmed_rows(receipt, changed)

    def check_locator_controls(self, rows, replacements):
        """Keep the original pair intact. Change only the printed locator in each test copy."""
        from article_number_projection import confirmed_rows, verify_conversion
        from lxml import etree

        self.json_input(*rows)
        _, data = self.convert()
        receipt = data["article_number_projection"]
        expected = receipt["output_check"]
        self.assertEqual(len(expected), len(rows))
        self.assertTrue(all(c["state"] == "matched" for c in expected))
        self.assertEqual(confirmed_rows(receipt, self.output), expected)
        before = digest(self.output)
        ns = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        with ZipFile(self.output) as z:
            parts = {name: z.read(name) for name in z.namelist()}
        for row in rows:
            key = row["id"]
            bookmark = receipt["citation_bookmarks"][key]
            ident = row["article-number"]
            for i, pattern in enumerate(replacements):
                replacement = pattern.format(ident)
                with self.subTest(id=key, replacement=replacement):
                    doc = etree.fromstring(parts["word/document.xml"])
                    mark, = [q for q in doc.iter(ns + "bookmarkStart") if q.get(ns + "name") == bookmark]
                    para = mark.getnext()
                    values = list(para.iter(ns + "t"))
                    line = "".join(q.text or "" for q in values)
                    segment = "，2025，15：" + ident
                    self.assertEqual(line.count(segment), 1)
                    position = line.index(segment) + len(segment) - len(ident)
                    offset = 0
                    for q in values:
                        end = offset + len(q.text or "")
                        if offset <= position and position + len(ident) <= end:
                            start = position - offset
                            q.text = q.text[:start] + replacement + q.text[start + len(ident):]
                            break
                        offset = end
                    self.assertEqual("".join(q.text or "" for q in values),
                                     line[:position] + replacement + line[position + len(ident):])
                    altered = self.root / f"control-{key}-{i}.docx"
                    with ZipFile(altered, "x") as output:
                        for part, raw in parts.items():
                            output.writestr(part, etree.tostring(doc) if part == "word/document.xml" else raw)
                    with self.assertRaisesRegex(ValueError, "article identifier changed or missing"):
                        confirmed_rows(receipt, altered)
        self.assertEqual(digest(self.output), before)
        self.assertTrue(verify_conversion(data, expected_docx=self.output))

    def test_article_locator_is_not_a_number_in_the_container_title(self):
        self.check_locator_controls([
            article("western", **{"container-title": "Synthetic Review: e018", "article-number": "e018"}),
            article("chinese", **{"container-title": "匿名刊名：72345", "article-number": "72345"}),
        ], ["z000", "{}.7"])

    def test_article_locator_is_not_a_doi_or_url_suffix(self):
        self.check_locator_controls([
            article("doi", DOI="10.0000/synthetic:e024", **{"article-number": "e024"}),
            article("url", URL="https://example.invalid/series:e025", **{"article-number": "e025"}),
            article("both", DOI="10.0000/synthetic:e026", URL="https://example.invalid/doc",
                    **{"container-title": "Synthetic Review：e026", "article-number": "e026"}),
        ], ["z000", "{}-5"])

    def test_article_locator_must_end_the_publication_block(self):
        self.check_locator_controls([
            article("suffix", **{"article-number": "123.004-A"}),
            article("leadingzero", **{"article-number": "00432"}),
        ], ["{} extra", "{}（4）", "{}，9：z000", "{}. Other text"])

    def test_article_locator_stops_and_source_spelling(self):
        # The two dotted renderings can look identical. Keep the source spelling
        # in the receipt and require exactly the punctuation emitted by this CSL.
        self.check_locator_controls([
            article("plain", **{"article-number": "e10"}),
            article("dot", **{"article-number": "e10."}),
            article("dotdoi", DOI="10.0000/synthetic:092821", **{"article-number": "e10."}),
            article("dotboth", DOI="10.0000/synthetic:092821", URL="https://example.invalid/path",
                    **{"article-number": "e10."}),
            article("twodots", **{"article-number": "e10.."}),
        ], ["{}.", " {}", "", "{} text"])
        saved = json.loads(self.manifest.read_text(encoding="utf-8"))["article_number_projection"]
        self.assertEqual({row["id"]: row["identifier"] for row in saved["external_candidates"]},
                         {"plain": "e10", "dot": "e10.", "dotdoi": "e10.",
                          "dotboth": "e10.", "twodots": "e10.."})

    def test_article_locator_split_across_runs_and_excluding_link_text(self):
        from article_number_projection import article_locator_matches
        from lxml import etree

        w = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
        p = etree.Element(w + "p")

        def chunk(owner, text):
            run = etree.SubElement(owner, w + "r")
            etree.SubElement(run, w + "t").text = text
            return run

        chunk(p, "[1] Example A. Title[J/OL]. Journal，2025，8（4）：e")
        tail = chunk(p, "09_A")
        chunk(p, ". ")
        url = etree.SubElement(p, w + "hyperlink")
        chunk(url, "https://example.invalid/series")
        chunk(url, "：e09_A")
        chunk(p, ". DOI:")
        doi = etree.SubElement(p, w + "hyperlink")
        chunk(doi, "10.0000/synthetic：e09_A")
        chunk(p, ".")
        self.assertTrue(article_locator_matches(p, "e09_A", w))
        tail.find(w + "t").text = "08_A"
        self.assertFalse(article_locator_matches(p, "e09_A", w))
        tail.find(w + "t").text = "09_A"
        link = etree.Element(w + "hyperlink")
        p.replace(tail, link)
        link.append(tail)
        self.assertFalse(article_locator_matches(p, "e09_A", w))

    def test_projection_evidence_cannot_drop_candidates_or_change_source_attribution(self):
        from validate_artifact import validate
        self.json_input(article("test", **{"article-number": "e67890"}))
        _, original = self.convert()
        for mutation in ("drop_candidates", "change_source", "change_reader", "change_scope",
                         "change_display", "change_inline", "invent_biber_result"):
            with self.subTest(mutation=mutation):
                payload = json.loads(json.dumps(original))
                receipt = payload["article_number_projection"]
                if mutation == "drop_candidates":
                    receipt.update(external_candidates=[], output_check=[])
                elif mutation == "change_source":
                    receipt["external_candidates"][0]["source_fields"] = ["eid"]
                elif mutation == "change_reader":
                    receipt["reader"] = "biblatex"
                elif mutation == "change_scope":
                    receipt["scope"] = "unknown"
                elif mutation == "change_display":
                    receipt["display_sha256"] = "f" * 64
                elif mutation == "change_inline":
                    receipt["inline_ids"] = ["unexpected"]
                else:
                    receipt["bibtex"] = {"xdata": {"version": "missing"}}
                self.manifest.write_text(json.dumps(payload))
                report = validate(self.output, self.tex, self.cfg, run_manifest=self.manifest)
                self.assertFalse(report["valid"], report["errors"])

    def test_session_cannot_redirect_an_intermediate_with_identical_bytes(self):
        from current_session import inspect_session
        self.json_input(article("proof", **{"article-number": "e05555"}))
        self.prepare_school_session("参考文献采用 GB/T 7714-2025。")
        work = self.root / "work"
        manifest = work / "pipeline-manifest.json"
        conversion = work / "source-conversion/conversion-manifest.json"
        copied = work / "different.docx"
        shutil.copyfile(work / "source-conversion/source.docx", copied)
        record = json.loads(conversion.read_text())
        record["artifact"]["path"] = str(copied)
        conversion.write_text(json.dumps(record))
        report = json.loads(manifest.read_text())
        report["conversion_manifest"].update(sha256=digest(conversion), bytes=conversion.stat().st_size)
        manifest.write_text(json.dumps(report))
        self.assertIn("tex_overlay_changed_or_unbound", inspect_session(work)["blocked_reasons"])

    def test_surrounding_prohibitions_examples_or_withdrawal_require_review(self):
        from article_number_projection import school_authority
        req = self.root / "written.docx"
        tmpl = self.root / "template.docx"
        rule = "参考文献采用 GB/T 7714—2025。"
        def create(path, *rows):
            doc = Document()
            doc.add_heading("模拟大学研究生学位论文写作要求", level=1)
            for row in rows:
                if isinstance(row, tuple):
                    t = doc.add_table(rows=1, cols=len(row))
                    for k, label in enumerate(row):
                        t.cell(0, k).text = label
                else:
                    doc.add_paragraph(row)
            doc.save(path)
        for context in (("示例", rule), ("以下为错误示例，不得采用：", rule), ("禁止使用以下规定。", rule),
                        ("以下为未审定的征求意见稿，未经批准不得执行。", rule),
                        (rule, "以上条款已废止，不得执行。"), ("以下规定已废止，请勿使用。", rule),
                        ("以下条款禁止采用。", "参考文献标准", rule),
                        (("反例，禁止使用", rule),),
                        (rule, "上述要求仅为样例。"), ("Example only", "References shall use GB/T 7714-2025.")):
            for role in ("requirement", "template"):
                with self.subTest(context=context, role=role):
                    create(req, rule)
                    create(req if role == "requirement" else tmpl, *context)
                    with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                        school_authority(self.cfg, req, tmpl if role == "template" else None)
        create(req, "参考文献标准", rule, "正文用小四号。")
        create(tmpl, rule)
        self.assertEqual(school_authority(self.cfg, req, tmpl)["written_edition"], EDITION)

    def test_mandatory_use_and_explicit_standard_style_stay_distinct(self):
        from article_number_projection import school_authority
        req = self.root / "required.docx"
        for verb in ("必须使用", "应当使用", "一律使用", "须使用"):
            with self.subTest(verb=verb):
                d = Document()
                d.add_paragraph("参考文献" + verb + " GB/T 7714—2025。")
                d.save(req)
                self.assertEqual(school_authority(self.cfg, req)["written_edition"], EDITION)

    def test_headers_and_unreviewed_markup_cannot_alone_authorize_edition(self):
        from article_number_projection import school_authority
        req = self.root / "required.docx"
        for part in ("header", "footer", "hidden"):
            with self.subTest(part=part):
                rule = "参考文献采用 GB/T 7714-2025。"
                d = Document()
                d.add_paragraph("模拟大学学位论文统一要求。")
                if part == "hidden":
                    d.add_paragraph().add_run(rule).font.hidden = True
                else:
                    getattr(d.sections[0], part).paragraphs[0].text = rule
                d.save(req)
                with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                    school_authority(self.cfg, req)

    def test_partial_or_blank_pagination_cannot_hide_an_article_in_either_source(self):
        inline = self.root / "metadata.yml"
        for fields, cause in [({"page": "  ", "article-number": "E111"}, "blank pagination"),
                              ({"page": "\t", "number": "4", "issue": "4"}, "pagination"),
                              ({"page-first": "17"}, "incomplete source pagination"),
                              ({"article_number": "E100"}, "unsupported article identifier alias")]:
            for via in ("inline", "external"):
                with self.subTest(source=via, fields=fields):
                    row = article("same", **fields)
                    if via == "inline":
                        self.json_input(article("same", **{"article-number": "external"}))
                        inline.write_text(yaml.safe_dump({"references": [row]}))
                        self.convert("--metadata", str(inline), error=cause)
                    else:
                        self.json_input(row)
                        self.convert(error=cause)

    def test_inline_real_page_beats_identifier_without_touching_external_database(self):
        self.json_input(article("same", **{"article-number": "e04444"}))
        inline = self.root / "metadata.yml"
        row = article("same", page="41-45", issue="4", **{"article-number": "I009"})
        inline.write_text(yaml.safe_dump({"references": [row]}))
        text, manifest = self.convert("--metadata", str(inline))
        self.assertIn("41-45", text)
        self.assertNotIn("I009", text)
        self.assertNotIn("e04444", text)
        self.assertEqual(manifest["article_number_projection"]["inline_same_id"], ["same"])

    @unittest.skipUnless(shutil.which("bibtex"), "requires native BibTeX")
    def test_explicit_tex_database_cannot_be_replaced_by_a_different_overlay_database(self):
        self.bib_input({"same": "number={1}, eid={e123}"})
        (self.root / "authored.bib").write_text(bib("same", "number={1},eid={e777}"))
        source = self.tex.read_text()
        for command in (r"\addbibresource{authored.bib}", r"\bibliography{authored}",
                        r"\addbibresource{external.bib}\addbibresource{authored.bib}",
                        r"\bibliography{external,authored}", r"\addbibresource{\dbfile}",
                        r"\addglobalbib{authored.bib}"):
            with self.subTest(command=command):
                (self.root / "child.tex").write_text(command + "\n")
                self.tex.write_text(source.replace(r"\begin{document}", "\\input{child}\n\\begin{document}"))
                self.convert(error="bibliography declaration")

    @unittest.skipUnless(shutil.which("bibtex"), "requires native BibTeX")
    def test_matching_tex_database_is_recorded_after_opaque_text_and_includes(self):
        self.bib_input({"same": "number={1}, eid={e123}"})
        child = self.root / "included.tex"
        child.write_text("% \\addbibresource{unrelated.bib}\n\\addbibresource{./external.bib}\n")
        self.tex.write_text(self.tex.read_text().replace(r"\begin{document}", "\\input{included}\n\\begin{document}"))
        text, result = self.convert()
        self.assertIn("e123", text)
        decl = result["article_number_projection"]["tex_bibliography"]
        self.assertEqual(decl["command"], "addbibresource")
        self.assertEqual(decl["literal"], "./external.bib")
        self.assertEqual(decl["source"], result["sources"]["bibliography"])
        self.assertIn(str(child), [x["path"] for x in result["source_dependencies"]["files"]])

    def test_earlier_example_heading_or_conflict_in_content_control_holds(self):
        from article_number_projection import school_authority
        from docx.oxml import OxmlElement
        req = self.root / "required.docx"
        for mode in ("separate-example", "content-control", "nested-table", "split-standard"):
            with self.subTest(mode=mode):
                d = Document()
                d.add_heading("模拟院校参考文献要求", 1)
                if mode == "separate-example":
                    d.add_heading("下列为反例，禁止采用", 2)
                    for n in range(3):
                        d.add_paragraph(f"第 {n+1} 条格式说明。")
                d.add_paragraph("参考文献采用 GB/T 7714-2025。")
                old = "参考文献必须执行 GB/T 7714—2015。"
                if mode == "content-control":
                    p = d.add_paragraph(old)
                    block = OxmlElement("w:sdt")
                    content = OxmlElement("w:sdtContent")
                    p._p.addprevious(block)
                    block.append(content)
                    content.append(p._p)
                elif mode == "nested-table":
                    d.add_table(rows=1, cols=1).cell(0, 0).add_table(rows=1, cols=1).cell(0, 0).text = old
                elif mode == "split-standard":
                    d.add_paragraph("参考文献必须执行 GB/T 77")
                    d.add_paragraph("14—2015。")
                d.save(req)
                with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                    school_authority(self.cfg, req)

    def test_packaged_pytest_collection_is_self_contained(self):
        from importlib.util import find_spec
        from skill_bundle import build_bundle, verify_bundle
        if find_spec("pytest") is None:
            self.skipTest("requires the test dependencies")
        archive = self.root / "portable.zip"
        dest = self.root / "fresh package"
        build_bundle(ROOT, archive)
        with ZipFile(archive) as bundle:
            bundle.extractall(dest)
        env = {**os.environ, "PYTHONPATH": "", "PYTEST_ADDOPTS": "",
               "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTHONDONTWRITEBYTECODE": "1"}
        result = subprocess.run([sys.executable, "-I", "-B", "-m", "pytest", "-q", "--collect-only",
                                 "-p", "no:cacheprovider", "tests"], cwd=dest, capture_output=True,
                                text=True, env=env, timeout=200)
        self.assertEqual(result.returncode, 0, (result.stdout + result.stderr)[-1400:])
        for module in ("test_closed_uniform_table_atom", "test_reconstructed_header_deferral",
                       "test_reconstructed_nonraster_visibility"):
            self.assertIn(module + ".py::", result.stdout)
        self.assertTrue((dest / "requirements-test.txt").is_file())
        self.assertEqual(verify_bundle(dest)["status"], "pass")

    def test_pipeline_failure_carries_a_specific_review_reason_to_current_session(self):
        self.json_input(article("badpage", **{"article-number": "e003", "page": "  "}))
        with self.assertRaisesRegex(ValueError, "blank pagination or invalid pagination"):
            self.prepare_school_session("参考文献著录应采用 GB/T 7714-2025。")
        work = self.root / "work"
        manifest = json.loads((work / "pipeline-manifest.json").read_bytes())
        self.assertEqual(manifest["status"], "failed")
        self.assertIn("blank pagination or invalid pagination", manifest["reason"])
        self.assertFalse((work / "source-conversion/source.docx").exists())
        self.assertFalse((work / "source-conversion/conversion-manifest.json").exists())

    def test_projection_diagnostic_exposes_only_reviewed_messages(self):
        from article_number_projection import conversion_failure_reason
        marker = "article-number projection on hold: "
        generic = "LaTeX to DOCX conversion failed"
        for detail in ("source issue mismatch", "blank pagination or invalid pagination",
                       "XDATA conflicting explicit article identifier", "XDATA requires Biber",
                       "non-journal source type mismatch", "non-journal source number mismatch",
                       "ambiguous non-journal fields", "missing or conflicting patent number",
                       "unverified publication place", "conflicting publication places",
                       "publication place changed or missing after citeproc",
                       "unsupported BibTeX article field article_number"):
            self.assertIn(detail, conversion_failure_reason("other message\n" + marker + detail + "\n"))
        for line in ("arbitrary details", marker + "/anonymous/private/input.bib",
                     marker + "source issue mismatch in /anonymous/private",
                     marker + "unsupported BibTeX article field unreviewed",
                     marker + "source issue mismatch\nunrelated later failure",
                     marker + "source issue mismatch\n" + marker + "XDATA requires Biber"):
            self.assertEqual(conversion_failure_reason(line), generic)

    def test_relocated_skill_validates_a_real_projected_artifact_without_checkout(self):
        from skill_bundle import build_bundle, verify_bundle
        self.json_input(article("test", **{"article-number": "e67890"}))
        archive = self.root / "bundle.zip"
        dest = self.root / "relocated skill"
        build_bundle(ROOT, archive)
        with ZipFile(archive) as bundle:
            bundle.extractall(dest)
        env = {**os.environ, "PYTHONPATH": "", "PYTHONDONTWRITEBYTECODE": "1", "PYTHON": sys.executable}
        convert = subprocess.run(["bash", str(dest / "convert.sh"), str(self.tex), str(self.output),
                                  "--config", str(self.cfg), "--manifest", str(self.manifest)],
                                 cwd=self.root, env=env, timeout=120, capture_output=True, text=True)
        self.assertEqual(convert.returncode, 0, convert.stderr)
        check = self.root / "checked.json"
        result = subprocess.run([sys.executable, "-I", "-B", str(dest / "scripts/validate_artifact.py"),
                                 str(self.output), "--source", str(self.tex), "--config", str(self.cfg),
                                 "--manifest", str(self.manifest), "--out", str(check)],
                                cwd=self.root, env=env, timeout=120, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(check.read_text())
        self.assertTrue(report["valid"], report["errors"])
        self.assertEqual(report["hashes"]["bibliography_sha256"], digest(self.db))
        self.assertEqual(verify_bundle(dest)["status"], "pass")

    def test_exact_docx_extractor_is_the_only_auxiliary_source_allowed(self):
        from skill_bundle import _relative
        self.assertEqual(_relative("redteam/extract_docx.py"), "redteam/extract_docx.py")
        for name in ("redteam", "redteam/compare.py", "redteam/report.md", "redteam/baseline/page.json"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                _relative(name)

    def test_withdrawal_and_ordinary_example_introductions_survive_context_windows(self):
        from article_number_projection import school_authority
        req = self.root / "written.docx"
        intro = "以下为反例，禁止使用。"
        rule = "参考文献采用 GB/T 7714—2025。"
        for lines in ((rule, "该条款已撤销，不再执行。"),
                      (rule, "撤回以上参考文献要求。"),
                      (rule, "该要求已取消。"),
                      (rule, "本条不再执行。"),
                      (intro, "排版说明一", "排版说明二", rule),
                      ("以下是错误示例。", "说明甲", "说明乙", "说明丙", "说明丁", rule)):
            with self.subTest(lines=lines):
                d = Document()
                for text in lines:
                    d.add_paragraph(text)
                d.save(req)
                with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                    school_authority(self.cfg, req)

    def test_nonprinting_page_data_does_not_suppress_an_article_identifier(self):
        from article_number_projection import check_journal_input
        for value in ("\u00ad", "\u00a0", "\u200b", "\u2060", "\ufeff", " \u200b ",
                      "&nbsp;", "&#8203;", "&#x200B;", "<span></span>", "** **", "\u200b-\u2060"):
            with self.subTest(page=repr(value)), self.assertRaisesRegex(ValueError, "pagination"):
                check_journal_input(article("invisible", page=value, **{"article-number": "e12345"}))
        for value in ("622-627", "S12–S15", "x–xii", "", "24, 27", 87):
            check_journal_input(article("present", page=value, **{"article-number": "e12345"}))

    def test_no_zero_width_or_encoded_blank_both_inline_and_external(self):
        for source, value in (("external", "\u00ad"), ("external", "\u2060"), ("inline", "\u200b"),
                              ("inline", "&nbsp;")):
            with self.subTest(source=source, value=repr(value)):
                inline = self.root / "metadata.yml"
                rec = article("journal", page=value, **{"article-number": "e21390"})
                if source == "external":
                    self.json_input(rec)
                    self.convert(error="pagination")
                else:
                    self.json_input(article("journal", **{"article-number": "e88888"}))
                    inline.write_text(yaml.safe_dump({"references": [rec]}))
                    self.convert("--metadata", str(inline), error="pagination")

    def test_rule_scopes_split_at_real_headings_and_include_draft_language(self):
        from article_number_projection import school_authority
        from docx.shared import RGBColor
        req = self.root / "written.docx"
        rule = "参考文献采用 GB/T 7714—2025。"
        for prompt in ("以下写法错误，切勿照用。", "以下内容尚未批准，仅供讨论。",
                       "仅适用于往届学生，本届不得采用。", "The following rule is no longer in force.",
                       "下述内容已被撤销。", "下列内容已过期。", "下文纯属举例，不作执行依据。"):
            with self.subTest(prompt=prompt):
                d = Document()
                d.add_paragraph(prompt)
                d.add_paragraph(rule)
                d.save(req)
                with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                    school_authority(self.cfg, req)
        for effect in ("hidden", "strike", "double_strike", "white"):
            with self.subTest(effect=effect):
                d = Document()
                run = d.add_paragraph().add_run(rule)
                if effect == "white":
                    run.font.color.rgb = RGBColor(255, 255, 255)
                else:
                    setattr(run.font, effect, True)
                d.save(req)
                with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                    school_authority(self.cfg, req)
        for lead in ("section", "paragraph"):
            with self.subTest(origin=lead):
                d = Document()
                if lead == "section":
                    d.add_heading("过期示例", level=1)
                else:
                    d.add_paragraph("书写格式示例如下。")
                d.add_heading("正式执行要求", level=1)
                d.add_paragraph(rule)
                d.save(req)
                self.assertEqual(school_authority(self.cfg, req)["written_edition"], EDITION)

    def test_school_rule_must_be_visible_in_implicit_style_chains(self):
        from article_number_projection import school_authority
        from docx.enum.style import WD_STYLE_TYPE
        from docx.shared import RGBColor
        req = self.root / "written.docx"
        for kind, name in ((WD_STYLE_TYPE.PARAGRAPH, "Normal"),
                           (WD_STYLE_TYPE.CHARACTER, "Default Paragraph Font")):
            for inherited in (False, True):
                for effect in ("strike", "double_strike", "white", "hidden"):
                    with self.subTest(style=name, inherited=inherited, effect=effect):
                        doc = Document()
                        target = doc.styles[name]
                        if inherited:
                            parent = doc.styles.add_style("Rule base", kind)
                            target.base_style = parent
                            target = parent
                        if effect == "white":
                            target.font.color.rgb = RGBColor(255, 255, 255)
                        else:
                            setattr(target.font, effect, True)
                        doc.add_paragraph("参考文献采用 GB/T 7714—2025。")
                        doc.save(req)
                        before = digest(req)
                        with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                            school_authority(self.cfg, req)
                        self.assertEqual(digest(req), before)

    def test_school_rule_style_conflicts_and_revisions_need_review(self):
        from article_number_projection import school_authority
        from docx.oxml import OxmlElement
        from docx.oxml.ns import qn
        from copy import deepcopy
        req = self.root / "written.docx"
        for effect in ("duplicate", "unknown-parent", "wrong-kind", "broken-ancestor",
                       "multiple-parents", "revision", "run-revision"):
            with self.subTest(effect=effect):
                doc = Document()
                p = doc.add_paragraph("参考文献采用 GB/T 7714—2025。")
                root = doc.styles.element
                normal = doc.styles["Normal"].element
                if effect == "duplicate":
                    extra = deepcopy(normal)
                    extra.attrib.pop(qn("w:default"))
                    root.append(extra)
                elif effect == "revision":
                    p._p.get_or_add_pPr().append(OxmlElement("w:pPrChange"))
                elif effect == "run-revision":
                    p.runs[0]._r.get_or_add_rPr().append(OxmlElement("w:rPrChange"))
                else:
                    if effect == "broken-ancestor":
                        p.style = "Heading 2"
                    bases = {"unknown-parent": ["Missing"], "wrong-kind": ["DefaultParagraphFont"],
                             "broken-ancestor": ["Missing"], "multiple-parents": ["Missing", "Missing"]}
                    for value in bases[effect]:
                        based = OxmlElement("w:basedOn")
                        based.set(qn("w:val"), value)
                        normal.append(based)
                doc.save(req)
                with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                    school_authority(self.cfg, req)

    def test_school_rule_does_not_use_unrelated_style_or_inactive_strike(self):
        from article_number_projection import school_authority
        from docx.shared import RGBColor
        req = self.root / "written.docx"
        for name in ("Normal", "Default Paragraph Font"):
            with self.subTest(default=name):
                doc = Document()
                doc.styles[name].font.strike = False
                doc.styles[name].font.double_strike = False
                doc.styles[name].font.color.rgb = RGBColor(0, 0, 0)
                doc.styles["Heading 2"].font.strike = True
                doc.styles["Heading 2 Char"].font.color.rgb = RGBColor(255, 255, 255)
                doc.add_paragraph("参考文献采用 GB/T 7714—2025。")
                doc.save(req)
                self.assertEqual(school_authority(self.cfg, req)["written_edition"], EDITION)

    def test_implicit_strike_stops_actual_session_before_intermediate(self):
        from current_session import prepare_session
        from validation_budget import initialize_campaign
        self.json_input(article("example", **{"article-number": "e111"}))
        req, work, campaign = (self.root / name for name in ("written.docx", "work", "campaign"))
        school = Document()
        school.styles["Normal"].font.strike = True
        school.add_paragraph("参考文献采用 GB/T 7714—2025。")
        school.save(req)
        initialize_campaign(campaign)
        with self.assertRaisesRegex(ValueError, "school bibliography edition"):
            prepare_session(req, self.tex, work, campaign, tex_overlay=self.cfg)
        for name in ("source.docx", "conversion-manifest.json"):
            self.assertFalse((work / "source-conversion" / name).exists())

    def test_split_short_edition_veto_respects_subject_boundaries(self):
        from article_number_projection import school_authority
        req = self.root / "written.docx"
        active = "参考文献采用 GB/T 7714—2025。"
        for lines in ((active, "本届仍执行 2015 版。"),
                      (active, "本届统一按2015年修订版执行。"),
                      (active, "本届一律按二〇一五年版执行。"),
                      (active, "中文文献按2015版，外文文献按2025版。"),
                      (active, "文后引文的著录须使用2015版规范。"),
                      (active, "本届学生的参考文献格式须按二〇一五版执行。"),
                      (active, "For references follow the 2015 national standard."),
                      (active, "Use the 2015 edition for all bibliographic entries.")):
            with self.subTest(line=lines[-1]):
                d = Document()
                for v in lines:
                    d.add_paragraph(v)
                d.save(req)
                with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                    school_authority(self.cfg, req)
        for previous_title in ("学位论文写作规范（征求意见稿）", "研究生学位论文撰写要求（已废止）"):
            with self.subTest(title=previous_title):
                d = Document()
                d.add_paragraph(previous_title)
                d.add_heading("参考文献要求", 1)
                d.add_paragraph(active)
                d.save(req)
                with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                    school_authority(self.cfg, req)
        for outside in ("本届仍执行2015版。", "2015版继续执行。"):
            with self.subTest(outside=outside):
                d = Document()
                d.add_heading("参考文献要求", 1)
                d.add_paragraph(active)
                d.add_heading("院徽尺寸", 1)
                d.add_paragraph(outside)
                d.save(req)
                self.assertEqual(school_authority(self.cfg, req)["written_edition"], EDITION)

    def test_nonstandard_dated_bibliography_rule_never_overrides_2015(self):
        from article_number_projection import school_authority
        req, tmpl = self.root / "written.docx", self.root / "template.docx"
        rule = "参考文献采用 GB/T 7714—2025。"
        for line in ("参考文献著录规则必须执行 2015 版。",
                     "本校统一采用《信息与文献 参考文献著录规则》（2015 版）。",
                     "References must use the 2015 edition of the national standard.",
                     "按 2015 年版《参考文献著录规则》编写。", "本届参考文献沿用二〇一五年版。",
                     "以上参考文献要求不执行，仍按 2015 版。", "参考文献使用2015年修订版。",
                     "按二零零五年版引用格式执行。", "参考文献按2015年国标执行。"):
            for role in ("requirements", "template"):
                with self.subTest(text=line, role=role):
                    written, template = Document(), Document()
                    written.add_paragraph(rule)
                    target = written if role == "requirements" else template
                    target.add_paragraph(line)
                    written.save(req)
                    template.save(tmpl)
                    with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                        school_authority(self.cfg, req, tmpl if role == "template" else None)

    def test_nonstandard_dated_bibliography_rule_across_stories_and_runs(self):
        from article_number_projection import school_authority
        req, tmpl = self.root / "written.docx", self.root / "template.docx"
        d = Document()
        d.add_paragraph("参考文献采用 GB/T 7714—2025。")
        d.save(req)
        for location in ("header", "footer", "row", "split", "heading", "nested"):
            with self.subTest(location=location):
                other = Document()
                if location in ("header", "footer"):
                    story = getattr(other.sections[0], location)
                    story.paragraphs[0].text = "参考文献要求使用 2015 版规范。"
                elif location == "row":
                    table = other.add_table(rows=1, cols=2)
                    table.cell(0, 0).text = "参考文献"
                    table.cell(0, 1).text = "应使用2015版。"
                elif location == "heading":
                    other.add_heading("参考文献", 1)
                    other.add_paragraph("本届统一采用2015版。")
                elif location == "nested":
                    table = other.add_table(rows=1, cols=1).cell(0, 0).add_table(1, 1)
                    table.cell(0, 0).text = "参考文献采用2015版本。"
                else:
                    p = other.add_paragraph()
                    for span in ("参考", "文献使用 20", "15", " 版。"):
                        p.add_run(span)
                other.save(tmpl)
                with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                    school_authority(self.cfg, req, tmpl)

    def test_nonstandard_dated_bibliography_conflict_stops_actual_session(self):
        self.json_input(article("example", **{"article-number": "e111"}))
        with self.assertRaisesRegex(ValueError, "school bibliography edition"):
            self.prepare_school_session("参考文献采用 GB/T 7714—2025。",
                                        "本校统一采用《信息与文献 参考文献著录规则》（2015 版）。",
                                        with_inventory=True)
        for name in ("source.docx", "conversion-manifest.json"):
            self.assertFalse((self.root / "work/source-conversion" / name).exists())

    def test_document_status_and_explicit_withdrawal_reach_across_headings(self):
        from article_number_projection import school_authority
        req = self.root / "written.docx"
        for style, before, after in (
                ("Title", "毕业论文规范（征求意见稿）", ""),
                ("Subtitle", "学校写作要求草案", ""),
                (None, "本文件已废止，所有条款禁止使用。", ""),
                (None, "下列所有章节均为反面示例，不得作为正式要求。", ""),
                (None, "", "上述参考文献要求已经撤销。"),
                (None, "", "撤回此前参考文献规定。"),
                (None, "", "本届参考文献仍执行 2015 版。")):
            with self.subTest(left=before, right=after):
                d = Document()
                if before:
                    d.add_paragraph(before, style)
                d.add_heading("正式执行要求", 1)
                d.add_paragraph("参考文献采用 GB/T 7714—2025。")
                if after:
                    d.add_heading("补充通知", 1)
                    d.add_paragraph(after)
                d.save(req)
                with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                    school_authority(self.cfg, req)

    def test_document_status_scope_keeps_unrelated_years_and_earlier_examples_separate(self):
        from article_number_projection import school_authority
        req = self.root / "written.docx"
        for line in ("论文封面须按2015版院徽尺寸制作。", "参考文献出版年2015，卷号22。",
                     "标题字号要求自2015年起生效。", "正文中引用2015年年报。", "样式最早于2015年发布。"):
            with self.subTest(extra=line):
                d = Document()
                d.add_paragraph("学位论文撰写规范（2025年12月）", "Title")
                d.add_heading("上届附录草案", 1)
                d.add_paragraph("附录页先留空。")
                d.add_heading("正式执行要求", 1)
                d.add_paragraph("参考文献采用 GB/T 7714—2025。")
                d.add_paragraph(line)
                d.save(req)
                self.assertEqual(school_authority(self.cfg, req)["written_edition"], EDITION)

    def test_bare_revision_date_follows_only_the_active_rule_without_crossing_headings(self):
        from article_number_projection import school_authority
        req = self.root / "written.docx"
        for text in ("本届仍按2015年发布的国标执行。", "仍执行二〇一五年修订的国家标准。",
                     "采用 2015 年 5 月颁布的国标。"):
            for changed_section in (False, True):
                with self.subTest(line=text, changed_section=changed_section):
                    d = Document()
                    d.add_heading("格式要求", 1)
                    d.add_paragraph("参考文献采用 GB/T 7714—2025。")
                    if changed_section:
                        d.add_heading("纸张尺寸", 1)
                    d.add_paragraph(text)
                    d.save(req)
                    if changed_section:
                        self.assertEqual(school_authority(self.cfg, req)["written_edition"], EDITION)
                    else:
                        with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                            school_authority(self.cfg, req)

    def test_named_standard_and_revision_dates_veto_without_a_catalogue_number(self):
        from article_number_projection import school_authority
        req, tmpl = self.root / "written.docx", self.root / "template.docx"
        for text in (
                "本届统一执行《信息与文献 参考文献著录规则》（2015）。",
                "采用《文后参考文献著录规则》（2005 年修订）。",
                "本校要求使用 2015 年修订的《信息与文献 参考文献著录规则》。",
                "本届参考文献仍按 2015 年发布的国标著录。",
                "参考文献按 2015 年的国家标准执行。",
                "参考文献仍用二〇一五年修订的国家标准。",
                "文献引用采用 2015 年 5 月发布的国家标准。",
                "References must follow the 2015 ed. of the national standard.",
                "References shall use the national standard (edition: 2015).",
                "参考文献要求已取消，请按学院最新通知办理。",
                "引用格式一律沿用旧版，禁用 2025 版。"):
            for role in ("written", "template"):
                with self.subTest(source=role, line=text):
                    written, other = Document(), Document()
                    written.add_paragraph("参考文献采用 GB/T 7714—2025。")
                    dst = written if role == "written" else other
                    p = dst.add_paragraph()
                    p.add_run(text[:8])
                    p.add_run(text[8:])
                    written.save(req)
                    other.save(tmpl)
                    with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                        school_authority(self.cfg, req, tmpl if role == "template" else None)

    def test_named_edition_context_does_not_convert_publication_dates_to_school_rules(self):
        from article_number_projection import school_authority
        req, tmpl = self.root / "written.docx", self.root / "template.docx"
        written = Document()
        written.add_paragraph("参考文献采用 GB/T 7714—2025。")
        written.save(req)
        for text in ("采用《学位论文封面制作规范》（2015）。",
                     "参考文献标明 2015 年出版的文献所用的卷号。",
                     "本校执行《信息与文献 参考文献著录规则》（2025）。",
                     "2015 年入学学生的参考文献格式与其他学生相同。",
                     "参考文献的出版日期为 2015 年 5 月。",
                     "参考文献有 2015 年发表的期刊文章，请按国家标准著录。",
                     "参考文献来自 2015 年修订的教材。",
                     "参考文献中的期刊名须完整。"):
            with self.subTest(text=text):
                other = Document()
                other.add_paragraph(text)
                other.save(tmpl)
                result = school_authority(self.cfg, req, tmpl)
                self.assertEqual(result["scope"], "render_preflight_only")
                with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                    school_authority(self.cfg, tmpl)

    def test_named_standard_cannot_be_hidden_in_an_unextracted_story(self):
        from article_number_projection import school_authority
        req, tmpl = self.root / "written.docx", self.root / "template.docx"
        written = Document()
        written.add_paragraph("参考文献采用 GB/T 7714—2025。")
        written.save(req)
        for kind in ("header", "footer", "table"):
            with self.subTest(kind=kind):
                other = Document()
                if kind == "table":
                    row = other.add_table(rows=1, cols=2).rows[0]
                    row.cells[0].text = "参考文献"
                    p = row.cells[1].paragraphs[0]
                    p.add_run("采用 2015 年发布的国标。")
                else:
                    p = getattr(other.sections[0], kind).paragraphs[0]
                    for chunk in ("执行《信息与文献 参考", "文献著录规则》（20", "15）。"):
                        p.add_run(chunk)
                other.save(tmpl)
                with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                    school_authority(self.cfg, req, tmpl)

    def test_named_standard_date_conflict_stops_actual_session_before_conversion(self):
        self.json_input(article("example", **{"article-number": "e111"}))
        with self.assertRaisesRegex(ValueError, "school bibliography edition"):
            self.prepare_school_session("参考文献采用 GB/T 7714—2025。",
                                        "本校执行《信息与文献 参考文献著录规则》（2015）。",
                                        with_inventory=True)
        for name in ("source.docx", "conversion-manifest.json"):
            self.assertFalse((self.root / "work/source-conversion" / name).exists())

    def test_separate_bibliography_labels_bind_their_edition_within_each_story(self):
        from article_number_projection import school_authority
        from docx.oxml import OxmlElement
        req, tmpl = self.root / "written.docx", self.root / "template.docx"
        active = "参考文献采用 GB/T 7714—2025。"
        for story, lines in (
            ("plain", ["参考文献著录要求", "本校执行标准版本为 2015 年版。"]),
            ("plain", ["参考文献格式补充通知", "本届适用版本：二〇一五版。"]),
            ("plain", ["参考文献著录要求", "标点及标注方式另见附录。", "本届执行2015年版。"]),
            ("plain", ["Bibliography requirements", "Required edition: 2015."]),
            ("plain", ["参考文献格式要求", "执行版本：", "2015年版。"]),
            ("sdt", ["参考文献著录要求", "执行标准版本：2015年版。"]),
            ("header", ["参考文献格式规定", "本届统一执行2015版。"]),
            ("footer", ["参考文献", "版本：2015年版。"]),
            ("cell", ["参考文献格式要求", "执行标准版本为2015年版。"]),
        ):
            for as_template in (True, False):
                with self.subTest(story=story, lines=lines, template=as_template):
                    school = Document()
                    school.add_paragraph(active)
                    school.add_heading("附录补充规定", 1)
                    other = Document() if as_template else school
                    if story == "plain":
                        for t in lines:
                            other.add_paragraph(t)
                    elif story == "sdt":
                        box = OxmlElement("w:sdt")
                        content = OxmlElement("w:sdtContent")
                        box.append(content)
                        for t in lines:
                            content.append(other.add_paragraph(t)._p)
                        other._element.body.insert(-1, box)
                    else:
                        part = (other.add_table(1, 1).cell(0, 0) if story == "cell"
                                else getattr(other.sections[0], story))
                        part.paragraphs[0].text = lines[0]
                        for t in lines[1:]:
                            part.add_paragraph(t)
                    school.save(req)
                    if as_template:
                        other.save(tmpl)
                    with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                        school_authority(self.cfg, req, tmpl if as_template else None)

    def test_table_editions_bind_by_row_and_column_only(self):
        from article_number_projection import school_authority
        req, tmpl = self.root / "written.docx", self.root / "template.docx"
        school = Document()
        school.add_paragraph("参考文献采用 GB/T 7714—2025。")
        school.save(req)
        for permit, rows in (
            (False, [["项目", "参考文献"], ["标准版本", "2015年版"]]),
            (False, [["项目", "标准版本"], ["参考文献", "2015"]]),
            (False, [["项目", "参考文献", "封面装订"], ["执行版本", "2015年版", "2025年版"]]),
            (False, [["项目", "参考文献著录要求"], ["标点", "参照例文"], ["执行标准", "2015年版。"]]),
            (True, [["项目", "参考文献著录要求", "封面装订"], ["执行版本", "2025年版", "2015年版"]]),
            (True, [["项目", "封面装订", "参考文献著录要求"], ["执行版本", "2015年版", "2025年版"]]),
            (True, [["项目", "执行版本"], ["参考文献", "2025年版"], ["封面装订", "2015年版"]]),
            (True, [["项目", "参考文献"], ["引用文章出版年", "2015"]]),
            (True, [["项目", "封面装订"], ["版本", "2015年版"]]),
        ):
            with self.subTest(rows=rows):
                other = Document()
                table = other.add_table(len(rows), len(rows[0]))
                for i, row in enumerate(rows):
                    for j, value in enumerate(row):
                        table.cell(i, j).text = value
                other.save(tmpl)
                if not permit:
                    with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                        school_authority(self.cfg, req, tmpl)
                else:
                    self.assertEqual(school_authority(self.cfg, req, tmpl)["scope"], "render_preflight_only")

    def test_plain_subject_boundaries_do_not_attach_other_editions_or_dates(self):
        from article_number_projection import school_authority
        req, tmpl = self.root / "written.docx", self.root / "template.docx"
        school = Document()
        school.add_paragraph("参考文献采用 GB/T 7714—2025。")
        school.save(req)
        for lines in (["参考文献著录要求", "文章出版日期为 2015 年。"],
                      ["参考文献格式要求", "执行版本：2025年版。", "封面格式要求", "执行标准版本：2015年版。"],
                      ["参考文献著录要求", "书名须完整。", "封面装订规范", "执行标准版本：2015年版。"],
                      ["参考文献", "2015年入学的同学遵循相同规范。"],
                      ["参考文献格式", "当前版本：2025年版。"],
                      ["封面设计", "版本：2015年版。"]):
            with self.subTest(lines=lines):
                other = Document()
                for t in lines:
                    other.add_paragraph(t)
                other.save(tmpl)
                self.assertEqual(school_authority(self.cfg, req, tmpl)["scope"], "render_preflight_only")
                with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                    school_authority(self.cfg, tmpl)
        other = Document()
        other.add_paragraph("参考文献著录要求")
        other.add_heading("院徽尺寸", 1)
        other.add_paragraph("执行标准版本：2015年版。")
        other.save(tmpl)
        self.assertEqual(school_authority(self.cfg, req, tmpl)["scope"], "render_preflight_only")

    def test_numbered_labels_and_table_boundaries_survive_saved_office_layout(self):
        from article_number_projection import school_authority
        req, tmpl = self.root / "written.docx", self.root / "template.docx"
        school = Document()
        school.add_paragraph("参考文献采用 GB/T 7714—2025。")
        school.save(req)
        for label, value in (("三、参考文献著录要求", "标准版本：2015。"),
                             ("（四）参考文献", "执行标准：2015年版。"),
                             ("3.1 Bibliography", "Required edition: 2015."),
                             ("参考文献格式", "采用 2015 年发布的国标。"),
                             ("参考文献著录要求", "须执行国家标准（2015）。"),
                             ("参考文献格式", "版本：2015（修订）。"),
                             ("参考文献", "标准版本：二〇一五。")):
            with self.subTest(label=label, value=value):
                other = Document()
                other.add_paragraph(label)
                other.add_paragraph(value)
                other.save(tmpl)
                with self.assertRaisesRegex(ValueError, "school bibliography edition"):
                    school_authority(self.cfg, req, tmpl)
        for boundary in ("二、封面装订规范", "（四）封面格式要求", "3.2 Cover design"):
            with self.subTest(boundary=boundary):
                other = Document()
                other.add_paragraph("参考文献著录要求")
                other.add_paragraph(boundary)
                other.add_paragraph("标准版本：2015年版。")
                other.save(tmpl)
                self.assertEqual(school_authority(self.cfg, req, tmpl)["scope"], "render_preflight_only")
        other = Document()
        grid = other.add_table(2, 3)
        grid.cell(0, 0).text = "项目"
        grid.cell(0, 1).merge(grid.cell(0, 2)).text = "参考文献"
        grid.cell(1, 0).text = "执行版本"
        grid.cell(1, 1).text = "2015年版"
        grid.cell(1, 2).text = "2025年版"
        other.save(tmpl)
        with self.assertRaisesRegex(ValueError, "school bibliography edition"):
            school_authority(self.cfg, req, tmpl)

    def test_split_template_rule_stops_session_before_intermediate_output(self):
        from current_session import prepare_session
        from validation_budget import initialize_campaign
        self.json_input(article("example", **{"article-number": "e111"}))
        req, tmpl, work, campaign, inventory = (
            self.root / name for name in ("written.docx", "official.docx", "work", "campaign", "inventory.json"))
        school, other = Document(), Document()
        school.add_paragraph("参考文献采用 GB/T 7714—2025。")
        school.save(req)
        other.add_paragraph("参考文献著录要求")
        other.add_paragraph("本校执行标准版本为 2015 年版。")
        other.save(tmpl)
        inventory.write_text(json.dumps({"schema": "thesis-source-evidence-input/v1",
                                         "figures": [], "audits": []}), encoding="utf-8")
        initialize_campaign(campaign)
        with self.assertRaisesRegex(ValueError, "school bibliography edition"):
            prepare_session(req, self.tex, work, campaign, tex_overlay=self.cfg,
                            style_template=tmpl, source_evidence_contract=inventory)
        for name in ("source.docx", "conversion-manifest.json"):
            self.assertFalse((work / "source-conversion" / name).exists())

    def test_relocated_bilingual_checks_have_their_pinned_local_fixture(self):
        from skill_bundle import build_bundle
        archive = self.root / "fixture.zip"
        dest = self.root / "detached"
        build_bundle(ROOT, archive)
        with ZipFile(archive) as bundle:
            bundle.extractall(dest)
        snippet = ("import sys\nfrom pathlib import Path\n"
                   "base=Path(sys.argv[1])\nsys.path.insert(0, str(base))\n"
                   "from tests import test_bilingual_clause_scope as checks\n"
                   "from tests import test_host_review_v3 as helper\n"
                   "assert Path(helper.__file__).resolve().is_relative_to(base)\n"
                   "assert Path(checks.__file__).resolve().is_relative_to(base)\n")
        result = subprocess.run([sys.executable, "-I", "-B", "-c", snippet, str(dest)], cwd=self.root,
                                capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_package_import_validates_projection_without_global_scripts_path(self):
        self.json_input(article("test", **{"article-number": "e67890"}))
        self.convert()
        snippet = ("from scripts.validate_artifact import validate\n"
                   "from pathlib import Path\n"
                   "import sys\n"
                   "base = Path(sys.argv[1])\n"
                   "v = validate(base/'converted.docx', base/'source.tex', base/'settings.yml', "
                   "run_manifest=base/'conversion.json')\n"
                   "assert v['valid'], v['errors']\n")
        proc = subprocess.run([sys.executable, "-c", snippet, str(self.root)], cwd=ROOT,
                              capture_output=True, text=True, timeout=60, env={**os.environ, "PYTHONPATH": ""})
        self.assertEqual(proc.returncode, 0, proc.stderr)
