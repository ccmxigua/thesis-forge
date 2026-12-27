"""Synthetic pre-preview and post-preview pairs. No office session or external files."""
from copy import copy
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
from unittest import TestCase
from zipfile import ZipFile

from lxml import etree as ET

from tests.test_word_web_header_candidate import make_source
from word_web_header_candidate import W, P, R, C, Q, RID, parse, same
from section_property_order import inspect_section_order, normalize_sections

DOC = "word/document.xml"
RELS = "word/_rels/document.xml.rels"
CT = "[Content_Types].xml"
SETTINGS = "word/settings.xml"
SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "preview_reference_order_candidate.py"
BOM = b"\xef\xbb\xbf"
NEW = ((1, "header", 31), (1, "footer", 32), (2, "header", 33))


def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def xml(node):
    return BOM + ET.tostring(node, encoding="UTF-8", xml_declaration=True, standalone=True)


def make_pair(base, slots=NEW, *, alter=None, initial=None, shared=None, prefix="w", tracked="false"):
    before, saved = base / "before.docx", base / "saved.docx"
    original = base / "synthetic.docx"
    make_source(original, complex_header=True)
    with ZipFile(original) as z:
        infos = z.infolist()
        old = {n: z.read(n) for n in z.namelist()}
    doc = parse(old[DOC])
    next(doc.iter(Q("t"))).text = "封面 & 一"
    # Similar-looking markup in comments must not affect section offsets.
    doc.insert(0, ET.Comment('identical <w:sectPr><w:headerReference/></w:sectPr>'))
    settings = parse(old[SETTINGS])
    if tracked is not None:
        ET.SubElement(settings, Q("trackRevisions"), {Q("val"): tracked})
        # Place the marker before defaultTabStop to preserve settings order.
        settings.find(Q("defaultTabStop")).addprevious(settings[-1])
    if initial:
        initial(doc, settings)

    def serialize(d):
        result = xml(d)
        if prefix != "w":
            result = result.replace(b"xmlns:w=", b"xmlns:" + prefix.encode() + b"=")
            result = result.replace(b"<w:", b"<" + prefix.encode() + b":").replace(b"</w:", b"</" + prefix.encode() + b":")
            result = result.replace(b" w:", b" " + prefix.encode() + b":")
        return result

    old[DOC] = serialize(doc)
    old[SETTINGS] = xml(settings)
    if shared:
        shared(old)
    new = dict(old)
    rels, types = parse(new[RELS]), parse(new[CT])
    sections = list(doc.iter(Q("sectPr")))
    for num, role, suffix in slots:
        leaf = f"{role}X{suffix}.xml"
        token = "Rnew" + str(suffix)
        ET.SubElement(sections[num - 1], Q(role + "Reference"), {Q("type"): "default", RID: token})
        ET.SubElement(rels, f"{{{P}}}Relationship", Id=token, Type=R + "/" + role, Target=leaf)
        ET.SubElement(types, f"{{{C}}}Override", PartName="/word/" + leaf,
                      ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml." + role + "+xml")
        story = ET.Element(Q("hdr" if role == "header" else "ftr"), nsmap={"w": W})
        ET.SubElement(story, Q("p"))
        new["word/" + leaf] = xml(story)
    new.update({DOC:serialize(doc), RELS:xml(rels), CT:xml(types)})
    if alter:
        alter(new)
    for dest, parts in ((before, old), (saved, new)):
        with ZipFile(dest, "x") as z:
            z.comment = b"keep archive annotation"
            for info in infos:
                if info.filename in parts:
                    z.writestr(copy(info), parts[info.filename])
            for name in sorted(parts.keys()-old.keys()):
                z.writestr(name, parts[name])
    return before, saved


def mutate(part, change):
    def update(files):
        n = parse(files[part])
        change(n)
        files[part] = xml(n)

    return update


def run_pair(before, saved, dest, sections=(1, 2), **kwargs):
    from preview_reference_order_candidate import prepare_preview_order
    kw = dict(baseline_sha256=sha(before), saved_sha256=sha(saved), expected_sections=list(sections))
    return prepare_preview_order(before, saved, dest, **{**kw, **kwargs})


def sect(d, number=1):
    return list(d.iter(Q("sectPr")))[number - 1]


class PreviewOrder(TestCase):
    def test_real_cli_requires_hashes_and_prevents_replacement(self):
        self.assertTrue(SCRIPT.is_file(), "The saved-pair candidate needs an explicit CLI")
        with TemporaryDirectory() as d:
            root = Path(d)
            a, b = make_pair(root)
            output = root / "order-only.docx"
            cmd = [sys.executable, "-B", str(SCRIPT), str(a), str(b), str(output), "--baseline-sha256", sha(a),
                   "--saved-sha256", sha(b), "--expected-section", "1", "--expected-section", "2"]
            p = subprocess.run(cmd, capture_output=True)
            self.assertEqual(p.returncode, 0, p.stdout or p.stderr)
            receipt = json.loads(p.stdout)
            self.assertEqual(sha(output), receipt["candidate_sha256"])
            self.assertEqual(receipt["status"], "candidate_requires_native_review")
            self.assertEqual(receipt["changed_sections"], [1, 2])
            self.assertEqual(receipt["changed_parts"], [DOC])
            self.assertFalse(any(receipt[k] for k in ("native_verified", "native_live_update_pass", "submission_ready", "toc_repair")))
            p = subprocess.run(cmd, capture_output=True)
            self.assertEqual(p.returncode, 2)
            self.assertEqual(json.loads(p.stdout)["findings"], ["destination_must_be_new"])
            self.assertEqual(sha(output), receipt["candidate_sha256"])

    def test_only_added_spans_move(self):
        for slots, sections, prefix, flag in ((NEW, [1, 2], "w", "false"), (NEW[:1], [1], "x", "0"),
                                           (NEW[1:2], [1], "w", "off"), (NEW[-1:], [2], "long", None)):
            with self.subTest(slots=slots), TemporaryDirectory() as d:
                root = Path(d)
                a, b = make_pair(root, slots, prefix=prefix, tracked=flag)
                hashes = [sha(a), sha(b)]
                out = root / "order-only.docx"
                res = run_pair(a, b, out, sections)
                self.assertEqual(res["status"], "candidate_requires_native_review", res)
                self.assertEqual([sha(a), sha(b)], hashes)
                self.assertEqual([res["baseline_sha256"], res["saved_sha256"]], hashes)
                self.assertEqual(res["changed_sections"], sections)
                self.assertEqual(sum(m["count"] for m in res["moves"]), len(slots))
                with ZipFile(b) as z, ZipFile(out) as y:
                    self.assertEqual(z.comment, y.comment)
                    self.assertEqual(z.namelist(), y.namelist())
                    self.assertEqual([k for k in z.namelist() if z.read(k) != y.read(k)], [DOC])
                    raw, edited = z.read(DOC), y.read(DOC)
                    x = parse(raw)
                    self.assertEqual(normalize_sections(x.iter(Q("sectPr"))), len(sections))
                    self.assertTrue(same(x, parse(edited)))
                    self.assertTrue(all(inspect_section_order(s)[1] is None for s in parse(edited).iter(Q("sectPr"))))
                    for m in reversed(res["moves"]):
                        start, old, n = m["new_offset"], m["original_offset"], m["bytes"]
                        span = edited[start:start + n]
                        self.assertEqual(hashlib.sha256(span).hexdigest(), m["sha256"])
                        edited = edited[:start] + edited[start + n:]
                        edited = edited[:old] + span + edited[old:]
                    self.assertEqual(edited, raw)
                stopped = run_pair(a, out, root / "again.docx", sections)
                self.assertEqual(stopped["status"], "hold")
                self.assertFalse((root / "again.docx").exists())

    def test_boundaries_and_input_identity(self):
        with TemporaryDirectory() as d:
            root = Path(d)
            a, b = make_pair(root)
            old = {x.name:sha(x) for x in root.iterdir()}
            for what in ({"baseline_sha256":"0"*64}, {"saved_sha256":"0"*64},
                         *({"expected_sections":s} for s in ([], [1], [2], [1, 1], [2, 1], [True, 2], [0, 2], [1, 2, 3]))):
                with self.subTest(reason=what):
                    res = run_pair(a, b, root / "unwanted.docx", **what)
                    self.assertEqual(res["status"], "hold")
                    self.assertTrue(res["findings"])
                    self.assertEqual(old, {x.name:sha(x) for x in root.iterdir()})
            for target in (a, b):
                self.assertEqual(run_pair(a, b, target)["status"], "hold")
            self.assertEqual(old, {x.name:sha(x) for x in root.iterdir()})

    def test_conflicts_leave_no_candidate(self):
        def add_text(story):
            ET.SubElement(ET.SubElement(story.find(Q("p")), Q("r")), Q("t")).text = "keep"
        def reorder_body(doc):
            last = sect(doc, 3)
            last.append(last.find(Q("pgNumType")))
        cases = {
            "saved body edit":mutate(DOC, lambda d:setattr(next(d.iter(Q("t"))), "text", "a different heading")),
            "new paragraph":mutate(DOC, lambda d:d.find(Q("body")).insert(0, ET.Element(Q("p")))),
            "other ordering":mutate(DOC, reorder_body),
            "different restart":mutate(DOC, lambda d:sect(d, 2).find(Q("pgNumType")).set(Q("start"), "25")),
            "new even role":mutate(DOC, lambda d:sect(d)[-1].set(Q("type"), "even")),
            "duplicate reference":mutate(DOC, lambda d:sect(d).append(ET.fromstring(ET.tostring(sect(d)[-1])))),
            "crossed extension":mutate(DOC, lambda d:sect(d).insert(-1, ET.Element("{urn:private}keep"))),
            "uncertain target":mutate(RELS, lambda n:n[-1].set("Target", "headerX31.xml")),
            "external target":mutate(RELS, lambda n:n[-1].set("TargetMode", "External")),
            "unrelated relationship":mutate(RELS, lambda n:n[0].set("Id", "other")),
            "old story changed":lambda p:p.__setitem__("word/footer1.xml", p["word/footer1.xml"] + b"\n"),
            "new story has text":mutate("word/headerX31.xml", add_text),
            "story kind":mutate("word/headerX31.xml", lambda n:setattr(n, 'tag', Q("ftr"))),
            "drawing":mutate("word/headerX31.xml", lambda n:ET.SubElement(n, Q("drawing"))),
            "wrong type":mutate(CT, lambda n:n[-1].set("ContentType", "application/xml")),
            "extra part":lambda p:p.__setitem__("word/other.xml", b"<test/>"),
            "tracking turned on":mutate(SETTINGS, lambda n:n.find(Q("trackRevisions")).set(Q("val"), "true")),
            "document protected":mutate(SETTINGS, lambda n:ET.SubElement(n, Q("documentProtection"))),
            "unrelated setting":mutate(SETTINGS, lambda n:ET.SubElement(n, Q("updateFields"))),
        }
        for name, fn in cases.items():
            with self.subTest(case=name), TemporaryDirectory() as d:
                root = Path(d)
                a, b = make_pair(root, alter=fn)
                old = {x.name:sha(x) for x in root.iterdir()}
                res = run_pair(a, b, root / "not-created.docx")
                self.assertEqual(res["status"], "hold", res)
                self.assertFalse(res["submission_ready"] or res["native_verified"])
                self.assertEqual(old, {x.name:sha(x) for x in root.iterdir()})

    def test_prior_story_and_style_bindings_must_be_unambiguous(self):
        # A pair with the same earlier defect cannot authorize moving XML.
        def broken(doc, settings):
            sect(doc, 3).find(Q("headerReference")).set(RID, "missingReference")
        def wrong_role(doc, settings):
            last = sect(doc, 3)
            last.find(Q("headerReference")).set(RID, last.find(Q("footerReference")).get(RID))
        def missing_style(story):
            props = ET.SubElement(story.find(Q("p")), Q("pPr"))
            ET.SubElement(props, Q("pStyle"), {Q("val"):"UnboundBlankStyle"})
        def unrelated_markup(story):
            story.find(Q("p")).set("{urn:private}active", "yes")
        def refs_alias(doc, settings):
            ET.SubElement(next(doc.iter(Q("p"))), Q("hyperlink"), {RID:"Rnew31"})
        for name, opts in (
            ("dangling", dict(initial=broken)), ("wrong role", dict(initial=wrong_role)),
            ("new ID matches an existing dangling link", dict(initial=refs_alias)),
            ("style", dict(alter=mutate("word/headerX31.xml", missing_style))),
            ("extension", dict(alter=mutate("word/headerX31.xml", unrelated_markup))),
        ):
            with self.subTest(case=name), TemporaryDirectory() as d:
                root = Path(d)
                a, b = make_pair(root, **opts)
                old = {p.name:sha(p) for p in root.iterdir()}
                report = run_pair(a, b, root / "unbound.docx")
                self.assertEqual(report["status"], "hold", name)
                self.assertEqual(old, {p.name:sha(p) for p in root.iterdir()})

    def test_inheritance_protection_and_parity_switches(self):
        def previous_header(doc, settings):
            sect(doc).insert(0, copy(sect(doc, 3).find(Q("headerReference"))))
        def switch(value):
            def set_options(doc, settings):
                marker = ET.Element(Q("evenAndOddHeaders"), {Q("val"):value})
                settings.find(Q("characterSpacingControl")).addprevious(marker)
                sect(doc).find(Q("docGrid")).addprevious(ET.Element(Q("titlePg"), {Q("val"):value}))
            return set_options
        def protected(doc, settings):
            ET.SubElement(settings, Q("writeProtection"))
        def revised(doc, settings):
            ET.SubElement(next(doc.iter(Q("p"))), Q("ins"))
        for setup, flag, want in ((switch("off"), "false", True), (switch("0"), None, True),
                                (switch("true"), "0", False), (switch("unknown"), "false", False),
                                (previous_header, "0", False), (protected, None, False),
                                (revised, None, False), (None, "on", False)):
            with self.subTest(flag=flag, allowed=want), TemporaryDirectory() as d:
                root = Path(d)
                dest = root / "out.docx"
                a, b = make_pair(root, NEW[-1:], initial=setup, tracked=flag)
                state = run_pair(a, b, dest, sections=[2])
                self.assertEqual(dest.exists(), want, state)
                self.assertFalse(state["native_verified"])
                if want:
                    with ZipFile(b) as old, ZipFile(dest) as new:
                        self.assertEqual(old.read(SETTINGS), new.read(SETTINGS))
                        self.assertEqual(parse(new.read(DOC)).find(".//" + Q("titlePg")).get(Q("val")),
                                         parse(old.read(DOC)).find(".//" + Q("titlePg")).get(Q("val")))
                else :
                    self.assertEqual(state["status"], "hold")

    def test_source_changed_and_destination_race_leave_no_partial_file(self):
        from unittest.mock import patch
        import preview_reference_order_candidate as writer
        inspect = writer._audit
        for role in ("baseline", "saved", "output"):
            with self.subTest(role=role), TemporaryDirectory() as d:
                root = Path(d)
                a, b = make_pair(root)
                out = root / "new.docx"
                target = {"baseline":a, "saved":b, "output":out}[role]
                names = set(root.iterdir())
                def race(path, token, sections):
                    inspect(path, token, sections)
                    if path not in (a, b):
                        target.write_bytes(b"simulated concurrent content")
                with patch.object(writer, "_audit", race):
                    result = run_pair(a, b, out)
                self.assertEqual(result["status"], "hold")
                self.assertEqual(target.read_bytes(), b"simulated concurrent content")
                self.assertEqual(set(root.iterdir()), names | {target})

    def test_metadata_follows_a_single_preview_save(self):
        core = "docProps/core.xml"
        revision = "{http://schemas.openxmlformats.org/package/2006/metadata/core-properties}revision"
        modified = "{http://purl.org/dc/terms/}modified"

        def save(step=1, date="2026-12-27T15:01:23.1234567Z"):
            def write(n):
                item = n.find(revision)
                item.text = str(int(item.text) + step) if isinstance(step, int) else step
                n.find(modified).text = date
            return mutate(core, write)

        def rsid(count):
            def write(n):
                parent = n.find(Q("rsids"))
                for i in range(count):
                    ET.SubElement(parent, Q("rsid"), {Q("val"): f"1ABC10{i:02X}"})
            return mutate(SETTINGS, write)

        for name, change, expected in (
            ("save", save(), True),
            ("revision identifier", rsid(1), True),
            ("merged revisions", save(2), False),
            ("unresolved revision", save("bad revision"), False),
            ("bad calendar day", save(date="2026-02-30T15:01:23Z"), False),
            ("missing time zone", save(date="2026-12-27T15:01:23"), False),
            ("backward date", save(date="2001-02-28T12:00:00Z"), False),
            ("two revision identifiers", rsid(2), False),
        ):
            with self.subTest(case=name), TemporaryDirectory() as d:
                root = Path(d)
                a, b = make_pair(root, alter=change)
                dest = root / "out.docx"
                state = run_pair(a, b, dest)
                self.assertEqual(dest.exists(), expected, state)
                if expected:
                    with ZipFile(b) as source, ZipFile(dest) as result:
                        self.assertEqual(source.read(core), result.read(core))
                        self.assertEqual(source.read(SETTINGS), result.read(SETTINGS))
                else :
                    self.assertEqual(state["status"], "hold")


    def _style_pair(self, style, *, change=None, accept=False, footer=False, table=False):
        """Change only the new story's style. Both inputs carry identical definitions."""
        with TemporaryDirectory() as d:
            root = Path(d)
            name = "word/footerX32.xml" if footer else "word/headerX31.xml"

            def content(story):
                tag = "p"
                if table:
                    tag = "tbl"
                    p = story.find(Q("p"))
                    t = ET.SubElement(story, Q("tbl"))
                    ET.SubElement(t, Q("tblPr"))
                    ET.SubElement(ET.SubElement(t, Q("tblGrid")), Q("gridCol"), {Q("w"): "5000"})
                    ET.SubElement(ET.SubElement(t, Q("tr")), Q("tc")).append(p)
                if style is not None:
                    pr = t.find(Q("tblPr")) if table else ET.SubElement(story.find(Q("p")), Q("pPr"))
                    ET.SubElement(pr, Q(tag + "Style"), {Q("val"): style})

            a, b = make_pair(root, slots=NEW[1:2] if footer else NEW[:1],
                             alter=mutate(name, content), shared=change)
            hashes = [sha(a), sha(b)]
            dest = root / "new.docx"
            with ZipFile(b) as source:
                self.assertFalse(list(parse(source.read(name)).iter(Q("t"))))
            result = run_pair(a, b, dest, [1])
            self.assertEqual(hashes, [sha(a), sha(b)])
            self.assertFalse(result["native_verified"] or result["submission_ready"])
            self.assertEqual(dest.exists(), accept, result)
            if accept:
                self.assertEqual(result["status"], "candidate_requires_native_review")
                with ZipFile(b) as source, ZipFile(dest) as out:
                    self.assertEqual([n for n in source.namelist() if out.read(n) != source.read(n)], [DOC])
            else:
                self.assertEqual(result["status"], "hold")
                self.assertIn(result["findings"][0], ("new_story_numbering_unresolved", "new_story_style_unresolved"))

    def test_style_can_generate_a_marker_even_without_text(self):
        for footer in (False, True):
            for key in ("ListNumber", "ListBullet", "Normal", "Header", "Footer", None):
                with self.subTest(style=key, footer=footer):
                    self._style_pair(key, footer=footer, accept=key not in ("ListNumber", "ListBullet"))

    def test_only_active_style_paths_are_eligible(self):
        def base(*parents):
            def change(root):
                node = ET.SubElement(root, Q("style"), {Q("type"): "paragraph", Q("styleId"): "Local"})
                for sid in parents:
                    ET.SubElement(node, Q("basedOn"), {Q("val"): sid})
            return mutate("word/styles.xml", change)

        for parents, ok in ((("Normal",), True), (("Header",), True), (("ListNumber",), False),
                            (("Missing",), False), (("Local",), False), (("TableNormal",), False),
                            (("Normal", "Header"), False)):
            with self.subTest(based_on=parents):
                self._style_pair("Local", change=base(*parents), accept=ok)

    def test_numbering_in_defaults_tables_or_associated_levels_holds(self):
        def number(node):
            pp = node.find(Q("pPr"))
            if pp is None:
                pp = ET.SubElement(node, Q("pPr"))
            n = ET.Element(Q("numPr"))
            ET.SubElement(n, Q("numId"), {Q("val"): "5"})
            pp.insert(0, n)

        def at(key, conditional=False):
            def change(root):
                node = next(s for s in root.findall(Q("style")) if s.get(Q("styleId")) == key)
                if conditional:
                    node = ET.SubElement(node, Q("tblStylePr"), {Q("type"): "firstRow"})
                number(node)
            return change

        def level(root):
            next(root.iter(Q("pStyle"))).set(Q("val"), "Header")

        for label, part, change, key, table, ok in (
            ("implicit", "styles", at("Normal"), None, False, False),
            ("inherited", "styles", at("Normal"), "Header", False, False),
            ("alternate", "stylesWithEffects", at("Normal"), "Header", False, False),
            ("docdefaults", "styles", lambda n: number(next(n.iter(Q("pPrDefault")))), "Header", False, False),
            ("associated", "numbering", level, "Header", False, False),
            ("unrelated", "styles", at("Footer"), "Header", False, True),
            ("ordinary table", "styles", at("Footer"), "TableNormal", True, True),
            ("implicit table", "styles", at("TableNormal"), None, True, False),
            ("inherited table", "styles", at("TableNormal"), "TableGrid", True, False),
            ("conditional table", "styles", at("TableNormal", True), "TableNormal", True, False),
        ):
            with self.subTest(case=label):
                self._style_pair(key, change=mutate("word/" + part + ".xml", change), table=table, accept=ok)
