"""5D2A contract tests: fixed minipage height in HTML/PDF only."""
from __future__ import annotations

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
import unittest
from lxml import html

from doctree.read.tex_presentation import PresentationSyntaxError, UnsupportedPresentation
from doctree.write.html import block_html
from doctree.write.html_minipage import (
    HTML_MINIPAGE_SCRIPT,
    fixed_minipage_html,
    guard_unmeasured_minipage_html,
    minipage_height_intents,
)
from exporters.pdf_html.preview import render_exam_preview_html, render_shuffled_pdf_batch


def paragraph(text):
    return {"type": "paragraph", "content": [{"type": "text", "text": text}]}


def math(tex):
    return {"type": "math", "tex": tex}


def table():
    return {"type": "table", "rows": [[{"content": [
        {"type": "text", "text": "Nested cell "}, math("x^2")
    ]}]]}


def mp(height=None, inner=None, *, position="c", width=r".5\linewidth", content=None):
    meta = {"width": width, "position": position}
    if height is not None:
        meta["height"] = height
    if inner is not None:
        meta["inner_position"] = inner
    valign = {"t": "top", "c": "center", "b": "bottom"}.get(position, "top")
    return {"width": .5, "valign": valign, "align": "left",
            "minipage": meta, "content": content or [paragraph("Minipage body")]} 


def columns(*items):
    return {"type": "columns", "columns": list(items), "gap": 2}


def doc(*items):
    return {"type": "doc", "content": list(items)}


class HtmlMinipageHeightTests(unittest.TestCase):
    def test_fixed_height_capability_is_group_scoped_and_natural_sibling_is_allowed(self):
        no_height = columns(mp(content=[paragraph("natural")]), mp(content=[paragraph("natural 2")]))
        self.assertIsNone(minipage_height_intents(no_height))

        mixed = columns(mp("2cm", "t"), {"width": .5, "content": [paragraph("legacy")]} )
        with self.assertRaises(UnsupportedPresentation):
            minipage_height_intents(mixed)

        group = columns(mp("2cm", "t"), mp(content=[paragraph("natural sibling")]))
        intents = minipage_height_intents(group)
        self.assertEqual(len(intents), 2)
        self.assertEqual([i.height_points is None for i in intents], [False, True])
        self.assertEqual([i.outer_position for i in intents], ["c", "c"])
        self.assertEqual(intents[0].inner_position, "t")

    def test_unsupported_outer_inner_width_and_context_cases_fail_without_fallback(self):
        cases = (
            columns(mp("2cm", "t", position="t")),
            columns(mp("2cm", "s")),
            columns(mp("2cm", "b")),
            columns(mp("2cm", "t", position="b")),
            columns(mp("2cm", "c", width="5cm")),
            columns(mp("2cm", "c"), mp("3cm", "b", position="c"),
                    {"width": .5, "content": [paragraph("legacy third column")]}),
        )
        for node in cases:
            with self.subTest(node=node):
                with self.assertRaises(UnsupportedPresentation):
                    minipage_height_intents(node)

        for height in ("", "0pt", "-1mm", "1em", "1ex", r".5\linewidth"):
            with self.subTest(height=height):
                node = columns(mp(height, "t"))
                with self.assertRaises((UnsupportedPresentation, PresentationSyntaxError)):
                    minipage_height_intents(node)

    def test_html_fixed_boxes_keep_height_inner_alignment_and_nested_content(self):
        node = columns(
            mp("2cm", "t", content=[paragraph("top"), table()]),
            mp("3cm", "c", content=[{"type": "paragraph", "content": [
                {"type": "text", "text": "center "}, math("x^2")
            ]}]),
            mp("4cm", "t", content=[paragraph("natural top")]),
        )
        markup = block_html([node])
        parsed = html.fragment_fromstring(markup, create_parent=True)
        boxes = parsed.xpath('.//*[contains(concat(" ",normalize-space(@class)," ")," doc-minipage-fixed ")]')
        self.assertEqual(len(boxes), 3)
        self.assertEqual([b.get('data-minipage-inner-position') for b in boxes], ['t', 'c', 't'])
        for box, intent in zip(boxes, minipage_height_intents(node)):
            self.assertAlmostEqual(float(box.get('data-minipage-height-pt')),
                                   intent.height_points, places=8)
        contents = [b.xpath('./*[@class="doc-minipage-content"]') for b in boxes]
        self.assertTrue(all(len(child) == 1 for child in contents))
        self.assertEqual(len(parsed.xpath('.//table[contains(@class,"doc-table")]')), 1)
        self.assertIn(r'\(x^2\)', markup)
        # A fixed box must use its exact height and must not hide or shrink overflow.
        self.assertIn('height:', boxes[0].get('style', ''))
        self.assertNotIn('overflow:hidden', markup.replace(' ', '').lower())
        self.assertIn('flex:none', boxes[0].get('style', ''))

    def test_no_height_html_remains_legacy_and_fixed_docx_height_is_flexible(self):
        from docx import Document
        from doctree.presentation import guard_column_presentation
        from doctree.write.docx import add_blocks

        legacy = doc(columns(mp(content=[paragraph("same legacy")]), mp(content=[paragraph("same")])) )
        rendered = block_html(legacy['content'])
        expected_legacy = (
            '<div class="doc-columns" style="display:grid;grid-template-columns:50% 50%;gap:2%;'
            'break-inside:avoid;page-break-inside:avoid">'
            '<div class="doc-column" style="text-align:left;align-self:center"><p>same legacy</p></div>'
            '<div class="doc-column" style="text-align:left;align-self:center"><p>same</p></div>'
            '</div>'
        )
        self.assertEqual(rendered, expected_legacy)

        fixed = doc(columns(mp("2cm", "b")))
        with self.assertRaises(UnsupportedPresentation):
            guard_column_presentation(fixed['content'][0]['columns'][0])
        word = Document()
        add_blocks(word, fixed['content'], figures={})
        self.assertEqual(len(word.tables), 1)
        self.assertIsNone(word.tables[0].rows[0].height)

    def test_unmeasured_native_and_legacy_measurement_routes_reject_fixed_height(self):
        from exporters.pdf_html.renderer import (
            _with_pdf_print_style,
            measure_unit_heights_html_sync,
        )

        fixed_doc = doc(columns(mp("2cm", "t")))
        q = {'id': 'guarded-height', 'question_type': 'tf', 'content': fixed_doc,
             'options': [], 'images': []}
        paged_markup = render_exam_preview_html(
            {}, [q], include_solution=False, paginate_client=True)
        self.assertIn('doc-minipage-fixed', paged_markup)

        # These routes cannot measure the supported PagedJS geometry. Reject
        # before they start Chromium/native printing instead of silently
        # dropping the fixed box semantics.
        with self.assertRaisesRegex(UnsupportedPresentation, 'native/đo chiều cao'):
            guard_unmeasured_minipage_html(paged_markup)
        with self.assertRaisesRegex(UnsupportedPresentation, 'native/đo chiều cao'):
            render_exam_preview_html(
                {}, [q], include_solution=False, paginate_client=False)
        with self.assertRaisesRegex(UnsupportedPresentation, 'native/đo chiều cao'):
            _with_pdf_print_style(paged_markup)
        with self.assertRaisesRegex(UnsupportedPresentation, 'native/đo chiều cao'):
            measure_unit_heights_html_sync(paged_markup)
        with self.assertRaisesRegex(UnsupportedPresentation, 'native/đo chiều cao'):
            render_shuffled_pdf_batch([('guarded-height', [q])], contest={})

    @unittest.skipUnless(os.environ.get('EXAMFORGE_PDF_BROWSER_TESTS') == '1',
                         'Opt-in Chromium/Paged.js integration')
    def test_chromium_checks_fixed_boxes_overflow_and_page_boundaries(self):
        from exporters.pdf_html.renderer import pagedjs_to_pdf_sync
        from exporters.pdf_html.preview import render_exam_pdf

        def make_markup(node, *, atomic=False, images=None):
            q = {'id': 'height-case', 'question_type': 'tf', 'content': doc(node), 'options': [],
                 'images': images or []}
            return render_exam_preview_html({}, [q], atomic_questions=atomic, paginate_client=True)

        def run(node, *, atomic=False):
            return html.fromstring(pagedjs_to_pdf_sync(make_markup(node, atomic=atomic))['html'])

        cases = [columns(mp("2cm", "t", content=[paragraph('Top row'), table()]),
                         mp("3cm", "c", content=[paragraph('Center row'), math('y_1')]))]
        for node in cases:
            parsed = run(node)
            all_boxes = parsed.xpath('//*[@class="doc-minipage-fixed"]')
            boxes = [box for box in all_boxes
                     if json.loads(box.get('data-minipage-height-diagnostic') or '{}').get('phase') == 'after']
            self.assertEqual(len(boxes), 4)  # two source columns, exam + solution sections
            for qid in ('q-height-case', 'qsol-height-case'):
                qboxes = [box for box in boxes if json.loads(
                    box.get('data-minipage-height-diagnostic'))['question'] == qid]
                self.assertEqual(len(qboxes), 2)
                for box, expected in zip(qboxes, ('flex-start', 'center')):
                    item = json.loads(box.get('data-minipage-height-diagnostic'))
                    self.assertEqual(item['status'], 'ok')
                    self.assertAlmostEqual(item['heightPx'], float(box.get('data-minipage-height-pt')) * 96 / 72, delta=2)
                    self.assertIn('justify-content:'+expected, box.get('style', '').replace(' ', ''))
                    self.assertGreaterEqual(item['contentTopPx'], -1)
                    self.assertLessEqual(item['contentBottomPx'], item['heightPx'] + 1)
                    if item['innerPosition'] == 't':
                        self.assertTrue(box.xpath('.//table[contains(@class,"doc-table")]'))
                        self.assertTrue(box.xpath('.//*[contains(concat(" ",normalize-space(@class)," ")," math ")]'))

        # Overflowing content in centered minipages must fail,
        # rather than clip or render outside the requested fixed box.
        for inner in ('t', 'c'):
            with self.subTest(inner=inner):
                tall = columns(mp("12pt", inner, content=[paragraph('Too tall ') for _ in range(8)]))
                with self.assertRaisesRegex(UnsupportedPresentation, 'minipage'):
                    run(tall)

        too_high = columns(mp("100cm", "t"))
        with self.assertRaisesRegex(UnsupportedPresentation, 'minipage'):
            run(too_high)

        # A fixed box can fit by itself while its natural-height sibling makes
        # the shared row taller than the printable page. Validate the row
        # envelope too; checking only each fixed wrapper misses this case.
        tall_natural_sibling = columns(
            mp("2cm", "t", content=[paragraph('fixed sibling')]),
            mp(content=[paragraph(f'natural row line {index}') for index in range(100)]),
        )
        with self.assertRaisesRegex(UnsupportedPresentation, 'row-exceeds-page'):
            run(tall_natural_sibling)

        # The public PDF route must write only after successful PagedJS
        # validation, and its returned/reopened HTML must retain the measured
        # validator rather than falling through an unmeasured native route.
        with TemporaryDirectory() as tmp:
            pdf_path = Path(tmp) / 'supported.pdf'
            returned_html = render_exam_pdf(
                str(pdf_path), code='public-route', contest={}, questions=[{
                    'id': 'public-height', 'question_type': 'tf',
                    'content': doc(columns(mp('3cm', 'c'))), 'options': [], 'images': [],
                }], include_solution=False,
            )
            self.assertTrue(pdf_path.is_file())
            self.assertGreater(pdf_path.stat().st_size, 0)
            self.assertIn('doc-minipage-fixed', returned_html)
            self.assertIn('validateHTMLMinipageHeights', returned_html)

            failed_path = Path(tmp) / 'rejected.pdf'
            with self.assertRaisesRegex(UnsupportedPresentation, 'minipage'):
                render_exam_pdf(
                    str(failed_path), code='invalid-route', contest={}, questions=[{
                        'id': 'public-overflow', 'question_type': 'tf',
                        'content': doc(columns(mp('12pt', 't', content=[
                            paragraph('Too tall ') for _ in range(8)]))),
                        'options': [], 'images': [],
                    }], include_solution=False,
                )
            self.assertFalse(failed_path.exists())

        parsed = run(columns(mp("3cm", "t")), atomic=True)
        self.assertTrue(parsed.xpath('//*[@data-minipage-height-diagnostic]'))

        # The atomic route still validates fixed heights; it only uses a
        # different page-fragment check policy.
        atomic = run(columns(mp("3cm", "c")), atomic=True)
        atomic_boxes = [box for box in atomic.xpath('//*[@class="doc-minipage-fixed"]')
                        if json.loads(box.get('data-minipage-height-diagnostic') or '{}').get('phase') == 'after']
        self.assertTrue(atomic_boxes)
        self.assertTrue(all(json.loads(box.get('data-minipage-height-diagnostic'))['status'] == 'ok'
                            for box in atomic_boxes))

        # Negative top overflow from a descendant is measured, even when the
        # wrapper itself has the requested height and remains on one page.
        negative = make_markup(columns(mp("3cm", "c", content=[paragraph('NEGATIVE-MARGIN-TEST')])))
        negative = negative.replace('NEGATIVE-MARGIN-TEST',
                                    '<span style="display:block;margin-top:-150px">negative top overshoot</span>')
        with self.assertRaisesRegex(UnsupportedPresentation, 'content-exceeds-box'):
            pagedjs_to_pdf_sync(negative)

        # The atomic route also rejects a box taller than its page budget.
        with self.assertRaisesRegex(UnsupportedPresentation, 'exceeds-page'):
            run(too_high, atomic=True)

        # SVG geometry extends beyond its own viewport in both examples. The
        # first shape is clipped by a clipPath and paints inside the SVG box;
        # the second SVG allows overflow and must be rejected by paint bounds.
        with TemporaryDirectory() as tmp:
            svg_root = Path(tmp)
            clipped = svg_root / 'clipped.svg'
            clipped.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100" viewBox="0 0 100 100">'
                '<defs><clipPath id="viewport"><rect width="100" height="100"/></clipPath></defs>'
                '<g clip-path="url(#viewport)"><rect x="0" y="-50" width="100" height="100"/></g></svg>',
                encoding='utf-8')
            visible = svg_root / 'visible.svg'
            visible.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100" viewBox="0 0 100 100" '
                'overflow="visible"><rect x="10" y="5" width="20" height="10" fill="none" '
                'stroke="black" stroke-width="40"/></svg>',
                encoding='utf-8')
            figure = {'id': 'svg-proof', 'figure_id': 'svg-proof', 'width': .1}

            def svg_case(path):
                image = {**figure, 'storage_path': '/static/images/' + path.name}
                content = [paragraph('SVG'), {'type': 'image_inline', 'figure_id': 'svg-proof'}]
                node = columns(mp('4cm', 't', content=content))
                with patch.dict(os.environ, {'IMG_STORAGE_PATH': tmp}):
                    return make_markup(node, images=[image])

            # A 100px SVG viewport fits inside the 4cm fixed box. The clipped
            # control has a raw y=-50 rectangle but paints only inside bounds.
            pagedjs_to_pdf_sync(svg_case(clipped))
            # The visible rect itself has positive bounds; its 40px stroke
            # overflows the viewport, so the conservative guard rejects it.
            with self.assertRaisesRegex(UnsupportedPresentation, 'unsupported-visible-svg'):
                pagedjs_to_pdf_sync(svg_case(visible))

        self.assertIn("const selector = paginated ? '.pagedjs_page .doc-minipage-fixed'", HTML_MINIPAGE_SCRIPT)
        self.assertIn("window.__examPaginationError = {code: 'minipage-height-overflow'", HTML_MINIPAGE_SCRIPT)


if __name__ == '__main__':
    unittest.main()
