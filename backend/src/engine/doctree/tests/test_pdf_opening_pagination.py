"""PDF opening scope contract; actual Paged.js geometry is tested separately."""
import copy
import json
import os
import unittest

from lxml import html

from doctree.presentation import PresentationSyntaxError, UnsupportedPresentation
from exporters.pdf_html.opening import opening_candidate_attributes, opening_page_budget_px, PDF_OPENING_CSS
from exporters.pdf_html.preview import render_exam_preview_html
from exporters.pdf_html.renderer import _render_single_question


def paragraph(text):
    return {"type": "paragraph", "content": [{"type": "text", "text": text}]}


def table():
    return {"type": "table", "rows": [[{"content": [{"type": "text", "text": "Data"}]}]]}


def columns(source=True):
    value = {"width": .5, "content": [table(), paragraph("Caption")]}
    if source:
        value["minipage"] = {"width": r".5\linewidth"}
    return {"type": "columns", "columns": [value]}


def document(*blocks, **fields):
    return {"type": "doc", "content": list(blocks), **fields}


class PdfOpeningPaginationTests(unittest.TestCase):
    def test_only_direct_first_paragraph_and_adjacent_block_form_a_candidate(self):
        doc = document(paragraph("Lead"), columns())
        frozen = copy.deepcopy(doc)
        self.assertIn('data-pdf-opening-atomic="true"', opening_candidate_attributes(doc))
        self.assertEqual(doc, frozen)
        for block in (table(), columns(False)):
            self.assertIn('data-pdf-opening-atomic="false"', opening_candidate_attributes(document(paragraph("Lead"), block)))
        for candidate in (document(columns()), document(table(), paragraph("Caption")),
                          document(paragraph("Lead"), paragraph("More text"), columns()),
                          document(paragraph("Lead"), columns(), side="right"),
                          document(paragraph("Lead"), columns(), side="left")):
            with self.subTest(candidate=candidate):
                self.assertEqual(opening_candidate_attributes(candidate), "")

    def test_renderer_preserves_content_and_separates_exam_solution_candidates(self):
        doc = document(paragraph("Opening text"), columns(), paragraph("Outside caption"))
        question = {"id": "scope-1", "question_type": "tf", "content": doc,
                    "solution": document(), "options": [], "images": []}
        frozen = copy.deepcopy(question)
        markup = render_exam_preview_html({}, [question], include_solution=True, show_answers=True)
        parsed = html.fromstring(markup)
        candidates = parsed.xpath('//*[@data-pdf-opening-kind]')
        self.assertEqual(len(candidates), 2)
        ids = [node.getparent().get('id') for node in candidates]
        self.assertEqual(ids, ['q-scope-1', 'qsol-scope-1'])
        for node in candidates:
            self.assertEqual(node[0].tag, 'p')
            self.assertIn('Opening text', node[0].text_content())
            self.assertEqual(node[1].get('class'), 'doc-columns')
            self.assertIn('Outside caption', node[2].text_content())
            self.assertFalse(node[2].get('data-pdf-opening-lead'))
        self.assertEqual(question, frozen)

    def test_paged_and_atomic_routes_keep_bounded_runtime_and_legacy_remains_inactive(self):
        question = {"id": 1, "question_type": "tf", "content": document(paragraph("Lead"), table()), "options": []}
        markup = render_exam_preview_html({}, [question], pagination_safety_px=2, paginate_client=True)
        self.assertIn('preparePDFOpeningKeeps(', markup)
        self.assertNotIn('__OPENING_PAGE_BUDGET__', markup)
        self.assertNotIn('__ATOMIC_QUESTIONS__', markup)
        self.assertIn('window.__examOpeningKeepDiagnostics', markup)
        self.assertIn('window.__examPaginationError', markup)
        self.assertIn('const atomicQuestions = true;', render_exam_preview_html({}, [question], atomic_questions=True, paginate_client=True))
        legacy = render_exam_preview_html({}, [question], paginate_client=False)
        self.assertNotIn('function preparePDFOpeningKeeps', legacy)
        self.assertIn('break-after: avoid', PDF_OPENING_CSS)
        self.assertNotIn('break-inside', PDF_OPENING_CSS.split('.pdf-opening-group')[0])
        self.assertIn('.pdf-opening-group { break-inside: avoid;', PDF_OPENING_CSS)
        self.assertAlmostEqual(opening_page_budget_px(2), (297 - 11.5 - 20) * 96 / 25.4 - 2)

    def test_existing_metadata_and_height_guards_are_not_lifted(self):
        block = columns()
        block['columns'][0]['minipage']['width'] = r'.4\linewidth'
        with self.assertRaises(PresentationSyntaxError):
            opening_candidate_attributes(document(paragraph('Lead'), block))
        block = columns()
        block['columns'][0]['minipage'].update(position='t', height='2cm')
        question = {'id': 1, 'question_type': 'tf', 'content': document(paragraph('Lead'), block)}
        with self.assertRaises(UnsupportedPresentation):
            _render_single_question(question, 1, False, False)

    @unittest.skipUnless(os.environ.get('EXAMFORGE_PDF_BROWSER_TESTS') == '1',
                         'Opt-in Chromium/Paged.js integration')
    def test_pagedjs_measured_groups_long_lead_and_oversized_guard(self):
        from exporters.pdf_html.renderer import pagedjs_to_pdf_sync

        def render(doc, filler=False):
            question = {'id': 'boundary', 'question_type': 'tf', 'content': doc, 'options': []}
            markup = render_exam_preview_html({}, [question], paginate_client=True)
            if filler:
                markup = markup.replace('<div class="section-header">',
                    '<div style="height:780px"></div><div class="section-header">', 1)
            return html.fromstring(pagedjs_to_pdf_sync(markup)['html'])

        for block in (table(), columns()):
            with self.subTest(block=block['type']):
                parsed = render(document(paragraph('Opening lead'), block), filler=True)
                pages = parsed.xpath('//*[contains(concat(" ",normalize-space(@class)," ")," pagedjs_page ")]')
                for qid in ('q-boundary', 'qsol-boundary'):
                    lead_pages = [i for i, p in enumerate(pages)
                                  if p.xpath('.//*[@data-pdf-opening-lead="'+qid+'"]')]
                    block_pages = [i for i, p in enumerate(pages)
                                   if p.xpath('.//*[@data-pdf-opening-block="'+qid+'"]')]
                    self.assertEqual(len(lead_pages), 1)
                    self.assertEqual(lead_pages, block_pages)
                    group = pages[lead_pages[0]].xpath('.//*[@data-pdf-opening-lead="'+qid+'"]')[0].getparent()
                    self.assertEqual(group.get('class'), 'pdf-opening-group')
                    self.assertTrue(group.xpath('./*[@class="section-header"]'))

        parsed = render(document(paragraph('Long opening paragraph. ' * 700), table()))
        diagnostics = [json.loads(n.get('data-pdf-opening-diagnostic'))
                       for n in parsed.xpath('//*[@data-pdf-opening-diagnostic]')]
        self.assertTrue(diagnostics)
        self.assertTrue(all(d['status'] == 'skipped-pair-too-tall' for d in diagnostics))
        self.assertFalse(parsed.xpath('//*[@data-pdf-opening-lead]'))

        tall = columns()
        tall['columns'][0]['content'] = [paragraph('Tall minipage row.') for _ in range(100)]
        with self.assertRaisesRegex(UnsupportedPresentation, 'minipage mở đầu'):
            render(document(paragraph('Lead'), tall))


if __name__ == '__main__':
    unittest.main()
