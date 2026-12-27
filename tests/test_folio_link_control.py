"""Synthetic controls only. The two PDF paths never stand in for editor clicks."""
from contextlib import contextmanager
from copy import deepcopy
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from docx import Document
from docx.oxml.ns import qn
import fitz

from tests.test_native_toc_folio_gate import docfile, field, node
from tests.test_native_toc_pdf_diagnostic import make_pdf, sha, FALSE_FLAGS
from native_toc_cache_diagnostic import compare as compare_saved

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/folio_link_control.py"
FLAGS = FALSE_FLAGS + ("same_revision_verified", "editor_geometry_verified", "control_is_automatic_toc")


def ordinary(path, kind="link", *, title="Afterword", number="VII", target="Afterword",
             quoted=False, numeric="b", external=False, duplicate=False, extra=None):
    d = Document()
    d.add_paragraph("CONTENTS")
    p = d.add_paragraph()
    field(p, r"HYPERLINK \l b", title)
    if extra == "text":
        p.add_run("Unexpected")
    if extra != "missing_tab":
        p.add_run().add_tab()
    if kind == "anchor":
        a = node("hyperlink", anchor=numeric)
        if external:
            a.set(qn("r:id"), "rIdWrong")
        run = node("r")
        text = node("t")
        text.text = number
        run.append(text)
        a.append(run)
        p._p.append(a)
    else:
        operand = '"' + numeric + '"' if quoted else numeric
        prefix = 'HYPERLINK "https://example.invalid/do-not-report" ' if external else "HYPERLINK "
        code = "PAGEREF " + operand + r" \h" if kind == "ref" else prefix + r"\l " + operand
        field(p, code, number)
    d.add_heading("Body start", 1)
    h = d.add_heading(target, 1)
    h._p.insert(1, node("bookmarkStart", name="b", id="1"))
    if extra == "empty_range":
        h._p.insert(2, node("bookmarkEnd", id="1"))
    else:
        h._p.append(node("bookmarkEnd", id="1"))
    if duplicate:
        h._p.insert(1, node("bookmarkStart", name="B", id="2"))
        h._p.append(node("bookmarkEnd", id="2"))
    if extra == "hidden":
        p._p.find(".//" + qn("w:t")).getparent().get_or_add_rPr().append(node("vanish"))
    if extra == "simple":
        p._p.append(node("fldSimple", instr=" PAGE "))
    if extra == "second":
        d._element.body.insert(1, deepcopy(p._p))
    field(d.sections[0].footer.paragraphs[0], " PAGE ", "I")
    d.save(path)


@contextmanager
def pair(*, variant=None, baseline=None, automatic_number="VII", **options):
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        sides = []
        for name, pdf in [("automatic", baseline), ("control", variant)]:
            doc, copy, printout = [root / (name + s) for s in (".docx", "-post.docx", ".pdf")]
            if name == "automatic":
                docfile(doc, page=automatic_number)
            else:
                ordinary(doc, **options)
            shutil.copyfile(doc, copy)
            make_pdf(printout, **(pdf or {}))
            sides.append([doc, sha(doc), printout, sha(printout), copy])
        yield sides


class MatchedControls(unittest.TestCase):
    def measure(self, sides, *, origin="export", bounds=(70, 700)):
        from folio_link_control import compare
        files = {p: sha(p) for side in sides for p in side if isinstance(p, Path) and p.is_file()}
        result = compare(*sides, origin=origin, body_y_pt=bounds)
        self.assertTrue(all(result[k] is False for k in FLAGS))
        self.assertEqual(files, {p: sha(p) for p in files})
        self.assertNotIn("unrelated", json.dumps(result))
        self.assertNotIn("example.invalid", json.dumps(result))
        return result

    def observed(self, sides, **opts):
        result = self.measure(sides, **opts)
        self.assertEqual(result["status"], "diagnostic_only", result["findings"])
        self.assertFalse(result["findings"])
        return result

    def test_four_numeric_encodings_keep_ordinary_controls_separate(self):
        for kind, quoted, label in [("link", False, "HYPERLINK"), ("link", True, "HYPERLINK"),
                                    ("ref", False, "PAGEREF"), ("anchor", False, "w:hyperlink")]:
            with self.subTest(kind=kind, quoted=quoted), pair(kind=kind, quoted=quoted) as sides:
                r = self.observed(sides)
                self.assertEqual([r[s]["toc_count"] for s in ("automatic", "control")], [1, 0])
                self.assertEqual(r["control"]["strict_source_issue"], "toc_scope_unresolved")
                item, = r["rows"]
                self.assertEqual(item["control"]["number_type"], label)
                self.assertEqual(item["control"]["quoted"], quoted)
                self.assertEqual(item["automatic"]["anchor"], "a")
                self.assertEqual(item["control"]["anchor"], "b")
                self.assertTrue(item["same_extracted_geometry"])
                self.assertEqual(item["title"]["max_box_delta_pt"], 0)
                self.assertEqual(item["folio"]["max_box_delta_pt"], 0)
                self.assertEqual(item["folio"]["glyphs"], 3)
                self.assertIsNone(item["editor_clicks"])
                self.assertEqual(item["automatic"]["folio_hits"], [[2, 2]] * 3)
                self.assertTrue(all(hit == [2] for hit in item["control"]["title_hits"]))

    def test_original_toc_diagnostic_still_rejects_ordinary_controls_for_toc_inventory(self):
        with pair() as (a, b):
            r = compare_saved(a[0], b[0], before_sha=a[1], after_sha=b[1], after_pdf=b[2],
                              after_pdf_sha=b[3], pdf_origin="export", post_pdf_docx=b[4],
                              pdf_body_y_pt=(70, 700))
            self.assertEqual(r["status"], "hold")
            self.assertEqual(r["findings"], ["pdf_inventory_requires_saved_toc"])

    def test_missing_and_multiple_actions_do_not_change_the_measured_geometry(self):
        for options, target in [({"annotated": False}, []), ({"extra": "conflict"}, [2, 2, 1]),
                                ({"extra": "overlap-uri"}, [2, 2, "other"])]:
            with self.subTest(options=options), pair(variant=options) as sides:
                item, = self.observed(sides)["rows"]
                self.assertEqual(item["control"]["folio_hits"], [target] * 3)
                self.assertTrue(item["same_extracted_geometry"])
                self.assertIsNone(item["editor_clicks"])

    def test_page_and_glyph_positions_and_paper_size_are_separate(self):
        for change in ({"title_gap": 12.5}, {"sizes": (620, 794)}, {"dot_leader": False}):
            with self.subTest(change=change), pair(variant=change) as sides:
                r = self.observed(sides)
                row = r["rows"][0]
                self.assertFalse(row["same_extracted_geometry"])
                if "sizes" in change:
                    self.assertFalse(r["same_page_sizes"])
                    self.assertTrue(row["title"]["same_boxes"])
                elif "title_gap" in change:
                    self.assertAlmostEqual(row["title"]["max_box_delta_pt"], 0.5)
                else:
                    self.assertFalse(row["folio"]["same_boxes"])
                    self.assertTrue(row["title"]["same_boxes"])
                    self.assertFalse(row["same_leader_fonts"])

    def test_ink_warnings_and_lower_band_ambiguity_are_preserved(self):
        with pair(variant={"extra": "other-footer", "render": 3}) as sides:
            r = self.observed(sides, origin="print")
            self.assertTrue(r["rows"][0]["control"]["ink_issue"])
            band = r["control"]["pages"][1]["lower_band"]
            self.assertIsNone(band["candidate"])
            self.assertTrue(band["issue"])
            self.assertIsNone(r["rows"][0]["control"]["printed_footer"])

    def test_heading_and_folio_must_be_identical_in_both_sources_and_both_pdfs(self):
        for opts in ({"number": "VII."}, {"number": "vii"}, {"title": "After word"},
                     {"target": "After word"}, {"variant": {"token": "VI"}},
                     {"variant": {"entry": "After word"}}, {"variant": {"extra": "duplicate"}},
                     {"baseline": {"token": "7"}}, {"baseline": {"extra": "no-separator"}}):
            with self.subTest(opts=opts), pair(**opts) as sides:
                r = self.measure(sides)
                self.assertEqual(r["status"], "hold")
                self.assertNotIn("rows", r)

    def test_ambiguous_ordinary_targets_are_never_identified_by_their_number_alone(self):
        for opts in ({"duplicate": True}, {"external": True}, {"kind": "anchor", "external": True},
                     {"numeric": "different"}, {"kind": "anchor", "numeric": "other"},
                     *({"extra": x} for x in ("empty_range", "missing_tab", "hidden", "second", "text", "simple"))):
            with self.subTest(opts=opts), pair(**opts) as sides:
                r = self.measure(sides)
                self.assertEqual(r["status"], "hold")
                self.assertTrue(r["findings"])
                self.assertNotIn("rows", r)

    def test_independent_downloads_and_hashes_are_required_on_both_sides(self):
        for side in (0, 1):
            for change in ("sha", "pdf", "copy", "linked", "other", "symbolic"):
                with self.subTest(side=side, change=change), pair() as sides:
                    a = sides[side]
                    if change in ("sha", "pdf"):
                        a[1 if change == "sha" else 3] = "0" * 64
                    elif change == "linked":
                        a[4] = a[4].with_name("hardlink.docx")
                        a[4].hardlink_to(a[0])
                    elif change == "symbolic":
                        a[4] = a[4].with_name("symbolic.docx")
                        a[4].symlink_to(a[0])
                    elif change == "other":
                        a[4] = sides[1-side][4]
                    else:
                        a[4] = a[0]
                    self.assertEqual(self.measure(sides)["status"], "hold")

    def test_no_role_reversal_no_shared_pdf_and_no_unknown_bounds(self):
        with pair() as sides:
            self.assertEqual(self.measure(list(reversed(sides)))["status"], "hold")
            self.assertEqual(self.measure(sides, origin="unspecified")["status"], "hold")
            for bounds in ((0, 700), (True, 700), (70, float("inf")), (700, 70)):
                with self.subTest(bounds=bounds):
                    self.assertEqual(self.measure(sides, bounds=bounds)["status"], "hold")
            sides[1][2:4] = sides[0][2:4]
            self.assertEqual(self.measure(sides)["status"], "hold")

    def test_non_row_links_survive_as_counts_but_cannot_hide_a_damaged_row(self):
        for markup, name, allowed in [(True, "other text", True), (False, "other text", True),
                                      (False, "Afterword", False), (True, "VII", False)]:
            with self.subTest(markup=markup, name=name), pair() as sides:
                path, _, _, _, post = sides[1]
                doc = Document(path)
                p = doc.add_paragraph("other link ")
                if markup:
                    a = node("hyperlink", anchor="b")
                    t = node("t")
                    t.text = name
                    r = node("r")
                    r.append(t)
                    a.append(r)
                    p._p.append(a)
                else:
                    field(p, r"HYPERLINK \l b", name)
                doc.save(path)
                shutil.copyfile(path, post)
                sides[1][1] = sha(path)
                result = self.measure(sides)
                if allowed:
                    self.assertEqual(result["status"], "diagnostic_only")
                    self.assertEqual(result["control"]["outside_link_paragraphs"], 1)
                    self.assertNotIn("other text", json.dumps(result))
                    self.assertEqual(len(result["rows"]), 1)
                else:
                    self.assertEqual(result["status"], "hold")

    def test_same_boxes_do_not_erase_a_color_difference(self):
        with pair() as sides:
            pdf = sides[1][2].with_name("blue.pdf")
            with fitz.open() as doc:
                page = doc.new_page(width=612, height=792)
                page.insert_text((72, 105), "CONTENTS")
                page.insert_text((72, 117), "Afterword" + "." * 75 + "VII", color=(0, 0, 1))
                body = doc.new_page(width=612, height=792)
                body.insert_text((72, 140), "Afterword")
                body.insert_text((300, 758), "VII")
                doc.save(pdf)
            sides[1][2:4] = pdf, sha(pdf)
            r = self.observed(sides)
            item = r["rows"][0]
            self.assertTrue(item["same_extracted_geometry"])
            self.assertFalse(item["same_measured_type"])
            for category in ("title", "folio"):
                self.assertTrue(item[category]["same_boxes"])
                self.assertEqual(item[category]["different_properties"], ["color"])

    def test_only_a_unique_trailing_zero_width_return_mark_is_outside_a_row(self):
        for kind in ("return", "shared_id", "other", "text", "different_end", "repeated", "inside_field"):
            with self.subTest(kind=kind), pair() as sides:
                path, _, _, _, post = sides[1]
                d = Document(path)
                p = d.paragraphs[1]
                code = "1" if kind == "shared_id" else "27"
                mark = node("bookmarkStart", id=code, name="Another" if kind == "other" else "_GoBack")
                end = node("bookmarkEnd", id="28" if kind == "different_end" else code)
                p._p.append(mark)
                if kind == "text":
                    p.add_run("ambiguous")
                p._p.append(end)
                if kind == "repeated":
                    d.paragraphs[0]._p.append(node("bookmarkStart", id="29", name="_goback"))
                    d.paragraphs[0]._p.append(node("bookmarkEnd", id="29"))
                if kind == "inside_field":
                    p._p.insert(2, mark)
                    p._p.insert(3, end)
                d.save(path)
                shutil.copyfile(path, post)
                sides[1][1] = sha(path)
                record = self.measure(sides)
                if kind == "return":
                    self.assertEqual(record["status"], "diagnostic_only")
                    self.assertEqual(record["control"]["trailing_return_marks"], 1)
                    self.assertEqual(record["rows"][0]["control"]["anchor"], "b")
                else:
                    self.assertEqual(record["status"], "hold")

    def test_pdf_center_of_two_digits_can_have_an_action_distinct_from_either_glyph(self):
        options = {"token": "10", "bottom": "10"}
        with pair(number="10", automatic_number="10", baseline=options, variant=options) as sides:
            original = sides[1][2]
            changed = original.with_name("center-only.pdf")
            with fitz.open(original) as doc:
                page = doc[0]
                bounds, = page.search_for("10")
                mid = (bounds.x0 + bounds.x1) / 2
                narrow = fitz.Rect(mid - 0.4, bounds.y0, mid + 0.4, bounds.y1)
                page.insert_link({"kind": fitz.LINK_GOTO, "from": narrow, "page": 0, "to": fitz.Point(72, 100)})
                doc.save(changed)
            sides[1][2:4] = changed, sha(changed)
            row = self.observed(sides)["rows"][0]
            self.assertEqual(row["automatic"]["folio_center_hits"], [2, 2])
            self.assertEqual(row["control"]["folio_center_hits"], [2, 2, 1])
            self.assertEqual(row["control"]["folio_hits"], [[2, 2], [2, 2]])
            self.assertIsNone(row["editor_clicks"])

    def test_ambiguous_numeric_bookmark_identities_hold_even_with_different_spellings(self):
        for role in (0, 1):
            for variant in ("alias", "signed", "fullwidth", "nonnumeric", "return_alias"):
                if role == 0 and variant == "return_alias":
                    continue
                with self.subTest(role=role, variant=variant), pair() as sides:
                    path, _, _, _, post = sides[role]
                    d = Document(path)
                    body = d._element.body
                    start = next(body.iter(qn("w:bookmarkStart")))
                    key = start.get(qn("w:id"))
                    end = next(m for m in body.iter(qn("w:bookmarkEnd")) if m.get(qn("w:id")) == key)
                    if variant in ("alias", "signed", "return_alias"):
                        if variant == "return_alias":
                            key = "27"
                            p = d.paragraphs[1]._p
                            p.append(node("bookmarkStart", id=key, name="_GoBack"))
                            p.append(node("bookmarkEnd", id=key))
                        other = ("+" if variant == "signed" else "0") + key
                        p = d.paragraphs[0]._p
                        p.append(node("bookmarkStart", name="distinct", id=other))
                        p.append(node("bookmarkEnd", id=other))
                    else:
                        for mark in (start, end):
                            mark.set(qn("w:id"), "１" if variant == "fullwidth" else "broken")
                    d.save(path)
                    shutil.copyfile(path, post)
                    sides[role][1] = sha(path)
                    r = self.measure(sides)
                    self.assertEqual(r["status"], "hold")
                    self.assertNotIn("rows", r)

    def test_an_unrelated_paragraph_cannot_hide_a_split_numeric_link(self):
        for kind in ("field", "anchor"):
            for token, allowed in [("number", True), ("VII", False), (" 10 ", False), ("9", False)]:
                with self.subTest(kind=kind, token=token), pair() as sides:
                    path, _, _, _, post = sides[1]
                    d = Document(path)
                    p = d.add_paragraph("aside ")
                    if kind == "field":
                        field(p, r"HYPERLINK \l b", "x")
                        start = list(p._p.iter(qn("w:t")))[-1]
                        parent = start.getparent()
                        parent.remove(start)
                    else:
                        a = node("hyperlink", anchor="b")
                        p._p.append(a)
                        parent = node("r")
                        a.append(parent)
                    for char in token:
                        t = node("t")
                        t.text = char
                        parent.append(t)
                    p.add_run(" after")
                    d.save(path)
                    shutil.copyfile(path, post)
                    sides[1][1] = sha(path)
                    r = self.measure(sides)
                    self.assertEqual(r["status"], "diagnostic_only" if allowed else "hold")
                    if allowed:
                        self.assertEqual(r["control"]["outside_link_paragraphs"], 1)
                    else:
                        self.assertNotIn("rows", r)

    def test_real_cli_does_not_turn_a_pdf_destination_into_a_click(self):
        with pair(variant={"annotated": False}) as (a, b):
            argv = [sys.executable, "-B", SCRIPT, "--automatic", *a, "--control", *b,
                    "--origin", "print", "--body-y-pt", "70", "700"]
            r = subprocess.run(list(map(str, argv)), capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            value = json.loads(r.stdout)
            self.assertEqual(value["rows"][0]["control"]["folio_hits"], [[], [], []])
            self.assertTrue(all(value[k] is False for k in FLAGS))
            self.assertFalse(value["native_verified"])
            self.assertNotIn(str(a[0].parent), r.stdout)
