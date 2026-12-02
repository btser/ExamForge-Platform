"""Word pagination policy for flexible source minipage layout rows.

Source minipages are represented by table cells, but their outer layout row
must be allowed to continue across pages. Native Word A/B verification found
that ``cantSplit=1`` clipped wrapped content in an oversized single-row table.
No height estimate is used to decide whether that row may split.

Only an image and text separated by a hard break in one source paragraph may
receive a local keep pair. Rendered paragraph adjacency alone is not caption
provenance. Data-table rows, legacy columns and the exact QA builder stay separate.
"""

from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from ..read.tex_presentation import UnsupportedPresentation
from .docx_caption_budget import fit_image_caption_pair


def validate_word_columns_intent(intent):
    """One Word row cannot yet honor independently atomic mixed columns."""
    if any(column.keep_together for column in intent.columns) and not intent.keep_row_together:
        raise UnsupportedPresentation(
            "Word chưa hỗ trợ giữ minipage độc lập trong hàng trộn với cột flow"
        )


def _source_image_caption_pair(column):
    """Recognize the bounded 002 source shape without guessing caption labels."""
    blocks = column.get("content", []) if isinstance(column, dict) else []
    if len(blocks) != 1 or blocks[0].get("type") != "paragraph":
        return False
    nodes = blocks[0].get("content", [])
    breaks = [index for index, node in enumerate(nodes) if node.get("type") == "hard_break"]
    if len(breaks) != 1:
        return False
    before, after = nodes[:breaks[0]], nodes[breaks[0] + 1:]
    if sum(node.get("type") == "image_inline" for node in before) != 1:
        return False
    if any(node.get("type") != "image_inline" and
           (node.get("type") != "text" or node.get("text", "").strip())
           for node in before):
        return False
    return (bool(after) and all(node.get("type") == "text" for node in after)
            and any(node.get("text", "").strip() for node in after))


def _rendered_image_caption_pair(first, second):
    """Check that source-shaped rendering still contains one image and text."""
    if (len(list(first.iter(qn("wp:inline")))) != 1
            or len(list(first.iter(qn("w:drawing")))) != 1
            or len(list(first.iter(qn("a:blip")))) != 1
            or any((node.text or "").strip() for node in first.iter(qn("w:t")))):
        return False
    forbidden = {qn(tag) for tag in ("w:object", "w:pict", "wp:anchor")}
    forbidden.add("{urn:schemas-microsoft-com:office:office}OLEObject")
    math_prefix = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
    if any(node.tag in forbidden or str(node.tag).startswith(math_prefix) for node in first.iter()):
        return False
    if any(node.tag in forbidden or node.tag == qn("w:drawing")
           or str(node.tag).startswith(math_prefix) for node in second.iter()):
        return False
    return any((node.text or "").strip() for node in second.iter(qn("w:t")))


def apply_columns_pagination(table, intent, host, source_columns=None):
    """Explicitly allow a qualifying minipage layout row to flow across pages.

    ``host`` remains part of the writer interface; pagination no longer reads
    its geometry. Missing minipage provenance leaves legacy flow untouched.
    A local keep pair requires explicit same-paragraph source structure and
    matching image/text rendering. No chain to the next group or data table is
    added. Callers without source columns get flow only.
    """
    validate_word_columns_intent(intent)
    if not intent.keep_row_together:
        return
    properties = table.rows[0]._tr.get_or_add_trPr()
    flag = properties.find(qn("w:cantSplit"))
    if flag is None:
        flag = OxmlElement("w:cantSplit")
        properties.insert_element_before(flag, "w:trHeight", "w:tblHeader", "w:tblCellSpacing",
            "w:jc", "w:hidden", "w:ins", "w:del", "w:trPrChange")
    # An explicit false is necessary to override inherited table-style keeps.
    flag.set(qn("w:val"), "0")

    cells = table.rows[0].cells
    if not isinstance(source_columns, (list, tuple)) or len(source_columns) != len(cells):
        return
    for cell, source_column in zip(cells, source_columns):
        if not _source_image_caption_pair(source_column):
            continue
        if next(cell._tc.iter(qn("wp:inline")), None) is None:
            raise UnsupportedPresentation(
                "Không tìm thấy ảnh của cặp hình–chú thích khi xuất Word"
            )
        if cell.tables or len(cell.paragraphs) != 2:
            continue
        blocks = [child for child in cell._tc if child.tag != qn("w:tcPr")]
        if len(blocks) != 2 or any(block.tag != qn("w:p") for block in blocks):
            continue
        first_p = cell.paragraphs[0]
        second_p = cell.paragraphs[1]
        if _rendered_image_caption_pair(first_p._p, second_p._p):
            budget = fit_image_caption_pair(first_p, second_p, cell)
            keep_pair = not budget.caption_flows
            first_p.paragraph_format.keep_with_next = keep_pair
            kn = first_p._p.get_or_add_pPr().find(qn("w:keepNext"))
            if kn is not None:
                kn.set(qn("w:val"), "1" if keep_pair else "0")
            second_p.paragraph_format.keep_together = keep_pair
            kl = second_p._p.get_or_add_pPr().find(qn("w:keepLines"))
            if kl is not None:
                kl.set(qn("w:val"), "1" if keep_pair else "0")
