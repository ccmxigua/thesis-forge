"""Conversion paths stay in private receipts, outside the document's custom properties."""
from __future__ import annotations

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from xml.etree import ElementTree as ET
from zipfile import ZipFile

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
CUSTOM = "docProps/custom.xml"
PATHS = {"source_document", "tjufe_config_source", "bibliography", "csl"}


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def properties(path):
    with ZipFile(path) as book:
        assert not book.testzip()
        root = ET.fromstring(book.read(CUSTOM))
        return {p.get("name"): "".join(p.itertext()) for p in root}


@unittest.skipUnless(shutil.which("pandoc"), "requires Pandoc")
class GeneratedPropertyConversionTests(unittest.TestCase):
    def convert(self, edition, *, metadata=None, relative=False, decorated=False):
        with tempfile.TemporaryDirectory(prefix="private-docx-") as folder:
            case = Path(folder) / ("匿名 -- _notes_ & data" if decorated else "private source")
            case.mkdir()
            source = case / "sample.tex"
            database = case / "local references.json"
            output = case / "candidate.docx"
            manifest = case / "private-receipt.json"
            overlay = case / "choices.yaml"
            extra = case / "metadata.yaml"
            cited = bool(edition)
            body = r"Example \cite{key}.\printbibliography" if cited else "Uncited text."
            source.write_text("\\documentclass{article}\n\\begin{document}\n" + body + "\n\\end{document}\n",
                              encoding="utf8")
            command = ["bash", str(ROOT / "convert.sh"), str(source), str(output), "--manifest", str(manifest)]
            if cited:
                database.write_text(json.dumps([{"id": "key", "type": "article-journal", "title": "Fixture",
                    "container-title": "Fixture Journal", "author": [{"family": "Doe", "given": "Ada"}],
                    "issued": {"date-parts": [[2025]]}, "volume": "7", "issue": "4", "article-number": "e731"}]))
                style = ROOT / "csl" / f"china-national-standard-gb-t-7714-{edition}-numeric.csl"
                if edition == 2025:
                    overlay.write_text(yaml.safe_dump({"bibliography": {"article_number_edition": "GB/T 7714-2025",
                        "database_file": database.name, "csl_file": str(style)}}))
                    command += ["--config", str(overlay)]
                else:
                    command += ["--bibliography", database.name if relative else str(database)]
            if metadata:
                extra.write_text(yaml.safe_dump(metadata), encoding="utf8")
                command += ["--metadata", str(extra)]
            before = {p: digest(p) for p in case.iterdir()}
            call = subprocess.run(command, cwd=case, env={**os.environ, "PYTHON": sys.executable},
                                  capture_output=True, text=True, timeout=120)
            self.assertEqual(call.returncode, 0, call.stderr)
            self.assertEqual(before, {p: digest(p) for p in before})
            saved = properties(output)
            record = json.loads(manifest.read_bytes())
            self.assertEqual(record["artifact"]["sha256"], digest(output))
            self.assertEqual(record["sources"]["tex"], {"path": str(source.resolve()), "sha256": digest(source)})
            if cited:
                for key, path in (("csl", style), ("bibliography", database)):
                    self.assertEqual(record["sources"][key], {"path": str(path.resolve()), "sha256": digest(path)})
            self.assertEqual("article_number_projection" in record, edition == 2025)
            self.assertEqual(PATHS & saved.keys(), PATHS & (metadata or {}).keys())
            for name, value in (metadata or {}).items():
                self.assertEqual(saved[name], value)
            with ZipFile(output) as book:
                for name in book.namelist():
                    raw = book.read(name)
                    for marker in (b"private-docx-", b"thesis-forge.", b"resolved-config.yaml",
                                   str(ROOT.resolve()).encode(), b"local references.json"):
                        self.assertNotIn(marker, raw, name)
                lines = "".join(ET.fromstring(book.read("word/document.xml")).itertext())
                self.assertEqual("e731" in lines, edition == 2025)

    def test_projection_keeps_source_binding_without_embedding_staging_paths(self):
        self.convert(2025, metadata={"review_label": "Synthetic example"})

    def test_legacy_keeps_edition_and_omits_absolute_and_relative_inputs(self):
        for relative in (True, False):
            with self.subTest(relative=relative):
                self.convert(2015, relative=relative, decorated=True)

    def test_plain_conversion_omits_generated_paths(self):
        self.convert(None, decorated=True)

    def test_explicit_non_path_metadata_survives(self):
        self.convert(None, metadata={"source_document": "Exhibit A", "tjufe_config_source": "Local policy",
                                     "review_label": "Retain this entry"})

class GeneratedPropertyMetadataTests(unittest.TestCase):
    def run_python(self, *args, error=False):
        out = subprocess.run([sys.executable, *map(str, args)], cwd=ROOT, capture_output=True, text=True, timeout=60)
        if error:
            self.assertNotEqual(out.returncode, 0, out.stdout)
            return out.stderr
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def test_semantic_contract_and_profile_keep_exact_provenance(self):
        from format_spec_validation import load_and_validate
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            source, full, profile, view = (d / key for key in ("source.tex", "full.json", "profile.json", "render.json"))
            source.write_text("\\documentclass{article}\n\\title{Synthetic}\n\\begin{document}Test.\\end{document}\n")
            extract = ROOT / "scripts/extract_semantic_metadata.py"
            self.run_python(extract, source, full, "--profile-out", profile)
            self.assertFalse(load_and_validate(json.loads(full.read_bytes()), ROOT / "schema/semantic-metadata.schema.json"))
            self.assertFalse(load_and_validate(json.loads(profile.read_bytes()), ROOT / "schema/thesis-profile.schema.json"))
            self.run_python(extract, source, d / "new.json", "--profile-out", d / "new-profile.json",
                            "--pandoc-view-out", view)
            self.assertEqual(full.read_bytes(), (d / "new.json").read_bytes())
            self.assertEqual(profile.read_bytes(), (d / "new-profile.json").read_bytes())
            expected = json.loads(full.read_bytes())
            self.assertEqual(expected.pop("source_document"), str(source.resolve()))
            self.assertEqual(json.loads(view.read_bytes()), expected)
            self.assertEqual(expected["source_sha256"], digest(source))

    def test_render_view_preserves_adopted_values_after_overlay_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            source, overlay, full, view = (d / name for name in ("sample.tex", "overlay.yaml", "full.json", "render.json"))
            source.write_text("\\documentclass{article}\n\\begin{document}Text.\\end{document}\n")
            overlay.write_text("metadata:\n  author: Example\n")
            extract = ROOT / "scripts/extract_semantic_metadata.py"
            args = (extract, source, full, "--pandoc-view-out", view, "--tex-overlay", overlay, "--tex-overlay-sha256")
            self.assertIn("digest mismatch", self.run_python(*args, "0" * 64, error=True))
            self.assertFalse(view.exists() or full.exists())
            self.run_python(*args, digest(overlay))
            facts = json.loads(full.read_bytes())
            self.assertEqual(facts.pop("source_document"), str(source.resolve()))
            self.assertEqual(facts.pop("tex_overlay_metadata")["source"],
                             {"path": str(overlay.resolve()), "sha256": digest(overlay)})
            self.assertEqual(facts["author"], "Example")
            self.assertEqual(json.loads(view.read_bytes()), facts)
            self.assertNotIn(str(d.resolve()), view.read_text())

    def test_config_view_only_drops_generated_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp) / "config.yaml"
            cfg.write_text("metadata:\n  author: Example\n  title_zh: Example\n"
                           "cover:\n  info_fields: []\ntitle_page:\n  info_fields: []\n", encoding="utf8")
            mapper = ROOT / "scripts/mapper-v2-to-tjufe.py"
            complete = yaml.safe_load(self.run_python(mapper, cfg))
            render = yaml.safe_load(self.run_python(mapper, cfg, "--pandoc-view"))
            self.assertEqual(complete.pop("tjufe_config_source"), str(cfg.resolve()))
            self.assertEqual(render, complete)
            self.assertEqual(render["author"], "Example")

    def test_view_requires_a_fresh_separate_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            src, original = d / "a.tex", d / "existing.json"
            src.write_text("\\documentclass{article}\n\\begin{document}Text.\\end{document}\n")
            original.write_text("Keep this file.")
            before = {p: digest(p) for p in d.iterdir()}
            extract = ROOT / "scripts/extract_semantic_metadata.py"
            for target in (src, original, d / "full.json", d / "profile.json"):
                with self.subTest(target=target.name):
                    error = self.run_python(extract, src, d / "full.json", "--profile-out", d / "profile.json",
                                            "--pandoc-view-out", target, error=True)
                    self.assertIn("new, separate", error)
                    self.assertEqual({p: digest(p) for p in d.iterdir()}, before)
