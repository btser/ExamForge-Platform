"""Regression for OMML slot preservation and VNI font preflight; no native MathType."""

from __future__ import annotations

import contextlib
import importlib.util
import io
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import call, patch
import zipfile

from lxml import etree


ROOT = Path(__file__).resolve().parents[3]
MODULE_PATH = ROOT / "services/mathtype-export-worker/native/export_docx_factory.py"
spec = importlib.util.spec_from_file_location("vni_fallback_factory_test", MODULE_PATH)
if spec is None or spec.loader is None:
    raise RuntimeError(f"Cannot load module at {MODULE_PATH}")
factory = importlib.util.module_from_spec(spec)
spec.loader.exec_module(factory)


def qn(prefix: str, local: str) -> str:
    return f"{{{factory.NS[prefix]}}}{local}"


def make_doc_tree():
    root = etree.Element(qn("w", "document"), nsmap={
        "w": factory.NS["w"], "r": factory.NS["r"], "v": factory.NS["v"],
        "o": factory.NS["o"], "m": factory.NS["m"],
    })
    body = etree.SubElement(root, qn("w", "body"))
    for index in range(3):
        paragraph = etree.SubElement(body, qn("w", "p"))
        if index == 1:
            math = etree.SubElement(paragraph, qn("m", "oMath"))
            etree.SubElement(math, qn("m", "t")).text = "middle-original"
        else:
            run = etree.SubElement(paragraph, qn("w", "r"))
            obj = etree.SubElement(run, qn("w", "object"))
            shape = etree.SubElement(obj, qn("v", "shape"))
            etree.SubElement(shape, qn("v", "imagedata"), {qn("r", "id"): f"img{index}"})
            etree.SubElement(obj, qn("o", "OLEObject"), {qn("r", "id"): f"ole{index}"})
    return etree.ElementTree(root)


class FakeFunction:
    def __init__(self, result=0):
        self.argtypes = None
        self.restype = None
        self.result = result
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        return self.result


class FakeMathTypeDll:
    def __init__(self):
        self.MTAPIConnect = FakeFunction()
        self.MTAPIDisconnect = FakeFunction()
        self.MTXFormReset = FakeFunction()
        self.MTXFormSetPrefs = FakeFunction()
        self.MTXFormEqn = FakeFunction()
        self.MTGetLastDimension = FakeFunction(0)


class VniFallbackTests(unittest.TestCase):
    def test_ole_omml_ole_slots_and_bad_fallback_count(self):
        tree = make_doc_tree()
        objects = tree.xpath("//w:object[o:OLEObject and v:shape/v:imagedata]", namespaces=factory.NS)

        self.assertEqual(factory.fallback_slot_indices(tree, objects, 3), [0, 2])
        with self.assertRaisesRegex(RuntimeError, "slots=3.*fallback count=2"):
            factory.fallback_slot_indices(tree, objects, 2)

    def test_last_failed_ole_restores_the_last_original_omml_slot(self):
        tree = make_doc_tree()
        objects = tree.xpath("//w:object[o:OLEObject and v:shape/v:imagedata]", namespaces=factory.NS)
        fallback_root = etree.fromstring(
            f'<m:root xmlns:m="{factory.NS["m"]}">'
            '<m:oMath><m:t>first</m:t></m:oMath>'
            '<m:oMath><m:t>middle</m:t></m:oMath>'
            '<m:oMath><m:t>last</m:t></m:oMath></m:root>'
        )
        fallback_nodes = fallback_root.xpath("./m:oMath", namespaces=factory.NS)
        skipped = []

        factory.restore_omml_fallback(objects[1], fallback_nodes, 2, 2, "missing font", skipped)

        slots = tree.xpath(
            "//w:object[o:OLEObject and v:shape/v:imagedata] | //m:oMathPara | //m:oMath[not(ancestor::m:oMathPara)]",
            namespaces=factory.NS,
        )
        self.assertEqual(slots[0].tag, qn("w", "object"), "the first OLE slot should remain untouched")
        self.assertEqual(slots[1].xpath("string(.//m:t)", namespaces=factory.NS), "middle-original")
        self.assertEqual(slots[2].xpath("string(.//m:t)", namespaces=factory.NS), "last")
        self.assertEqual(skipped, [{"index": 2, "reason": "missing font"}])

    def test_missing_italic_family_in_mixed_formula_restores_its_omml_slot_before_cache(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "source.docx"
            fallback = root / "fallback.docx"
            output = root / "output.docx"
            self._write_docx(source, make_doc_tree(), ["ole0", "img0", "ole2", "img2"])
            fallback_tree = etree.fromstring(
                f'<m:root xmlns:m="{factory.NS["m"]}">'
                '<m:oMath><m:t>first-fallback</m:t></m:oMath>'
                '<m:oMath><m:t>middle-fallback</m:t></m:oMath>'
                '<m:oMath><m:t>last-fallback</m:t></m:oMath></m:root>'
            )
            self._write_docx(fallback, etree.ElementTree(fallback_tree), [])
            dll = FakeMathTypeDll()
            regular = b"\x11\x01VNI-Times\x00"
            mixed = regular + b"\x11\x02VNI Times\x00"

            with (
                patch.object(factory.ctypes, "WinDLL", return_value=dll, create=True),
                patch.object(factory, "extract_mtef", side_effect=[regular, mixed]),
                patch.object(factory, "is_font_available", side_effect=lambda face: face != "VNI Times") as available,
                patch.object(factory, "read_cached_render", return_value=(320, 320, 0)) as cached,
                patch.dict(os.environ, {"MATHTYPE_FORMULA_CACHE_PATH": str(root / "cache")}),
                contextlib.redirect_stdout(io.StringIO()),
            ):
                factory.main([str(source), str(output), "--fallback-omml", str(fallback)])

            self.assertEqual(available.call_args_list, [call("VNI-Times"), call("VNI Times")])
            self.assertEqual(cached.call_count, 1, "the mixed formula must fallback before cache lookup")
            self.assertEqual(dll.MTXFormEqn.calls, [], "no equation in this case should reach native rendering")
            self.assertEqual(dll.MTGetLastDimension.calls, [], "missing-font equations must not read native dimensions")
            with zipfile.ZipFile(output) as archive:
                document = etree.fromstring(archive.read("word/document.xml"))
            slots = document.xpath(
                "//w:object[o:OLEObject and v:shape/v:imagedata] | //m:oMathPara | //m:oMath[not(ancestor::m:oMathPara)]",
                namespaces=factory.NS,
            )
            self.assertEqual(len(slots), 3)
            self.assertEqual(slots[0].tag, qn("w", "object"), "normal VNI OLE slot should remain intact")
            self.assertEqual(slots[1].xpath("string(.//m:t)", namespaces=factory.NS), "middle-original")
            self.assertEqual(slots[2].xpath("string(.//m:t)", namespaces=factory.NS), "last-fallback",
                             "mixed normal/italic failure must restore its own fallback, not its neighbor's")

    @staticmethod
    def _write_docx(path: Path, tree: etree._ElementTree, object_ids: list[str]) -> None:
        document_xml = etree.tostring(tree, xml_declaration=True, encoding="UTF-8", standalone=True)
        relationships = etree.Element("{http://schemas.openxmlformats.org/package/2006/relationships}Relationships",
                                      nsmap={None: factory.NS["pr"]})
        entries = ["word/document.xml"]
        for object_id in object_ids:
            kind, suffix = object_id[:3], object_id[3:]
            is_ole = kind == "ole"
            rel_id = f"{'ole' if is_ole else 'img'}{suffix}"
            target = f"embeddings/{rel_id}.bin" if is_ole else f"media/{rel_id}.wmf"
            relationship_type = (
                "http://schemas.openxmlformats.org/officeDocument/2006/relationships/oleObject"
                if is_ole else "http://schemas.openxmlformats.org/officeDocument/2006/relationships/image"
            )
            etree.SubElement(relationships,
                             "{http://schemas.openxmlformats.org/package/2006/relationships}Relationship",
                             {"Id": rel_id, "Type": relationship_type, "Target": target})
            entries.append(f"word/{target}")
        rels_xml = etree.tostring(relationships, xml_declaration=True, encoding="UTF-8", standalone=True)
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("word/document.xml", document_xml)
            archive.writestr("word/_rels/document.xml.rels", rels_xml)
            for entry in entries[1:]:
                archive.writestr(entry, b"fixture")


if __name__ == "__main__":
    unittest.main()
