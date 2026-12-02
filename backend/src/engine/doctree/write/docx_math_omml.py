"""Bộ ghi OMML cho DOCX — mượn khả năng LaTeX->OMML sẵn có của
pandoc cho ĐÚNG phần công thức, không dựng cả đề qua pandoc như bộ cũ
(`word_exporter.py`). Gọi pandoc 1 LẦN cho MỖI mã đề xuất ra (gom mọi công
thức của toàn bộ câu hỏi mã đề đó vào 1 file `.tex` nhỏ), trích từng
`<m:oMath>`/`<m:oMathPara>` rồi deepcopy vào cây `python-docx` đang dựng dở.

Mỗi công thức được đặt TRỌN trong 1 đoạn riêng (cách nhau dòng trống trong
`.tex` nguồn), kèm sentinel văn bản duy nhất — khớp thứ tự bằng cách quét
từng đoạn TÌM công thức theo đúng thứ tự cần, không chỉ dựa suông vào việc
"phần tử thứ N trong toàn bộ tài liệu" (tránh lệch nếu pandoc lỡ gộp/tách 1
công thức bất thường) — kèm SOÁT SỐ LƯỢNG nghiêm ngặt, lỗi (thiếu pandoc,
timeout, lệch số lượng) thì ném `PandocMathError`, nơi gọi PHẢI bắt và lùi
về hiển thị TeX thô (không crash cả lượt xuất).
"""
import copy
import os
import subprocess
import tempfile
import zipfile

from lxml import etree
from docx.shared import Pt

from ..font_sizes import docx_font_size_points

W_NS = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
M_NS = "http://schemas.openxmlformats.org/officeDocument/2006/math"


class PandocMathError(Exception):
    pass


def _qn(tag):
    prefix, local = tag.split(":")
    ns = W_NS if prefix == "w" else M_NS
    return f"{{{ns}}}{local}"


def set_math_reference_size(reference, points):
    """Keep exact source context on the live batch reference and Word precision in XML.

    The public batch remains a three-tuple. Keeping the exact value separately
    avoids rounding a 17.28pt source to Word half-points before MathType sees it.
    """
    rounded = docx_font_size_points(points)
    reference._examforge_font_size_pt = float(points)
    if hasattr(reference, "_r"):
        reference.font.size = Pt(rounded)
    elif hasattr(reference, "_p"):
        properties = reference._p.get_or_add_pPr()
        run_properties = properties.find(_qn("w:rPr"))
        if run_properties is None:
            run_properties = etree.Element(_qn("w:rPr"))
            following = next((child for child in properties
                              if child.tag in {_qn("w:sectPr"), _qn("w:pPrChange")}), None)
            if following is None:
                properties.append(run_properties)
            else:
                properties.insert(list(properties).index(following), run_properties)
        _set_word_size(run_properties, rounded)
    else:
        raise TypeError("Math reference phải là Run hoặc Paragraph")


def get_math_reference_size(reference):
    """None means legacy/unannotated: do not change its sizing or converter input."""
    return getattr(reference, "_examforge_font_size_pt", None)


def _set_word_size(properties, points, *, overwrite=True):
    following_tags = {"highlight", "u", "effect", "bdr", "shd", "fitText", "vertAlign",
                      "rtl", "cs", "em", "lang", "eastAsianLayout", "specVanish", "oMath", "rPrChange"}
    for tag in ("w:sz", "w:szCs"):
        size = properties.find(_qn(tag))
        if size is None:
            size = etree.Element(_qn(tag))
            successors = {_qn("w:" + name) for name in following_tags}
            if tag == "w:sz":
                successors.add(_qn("w:szCs"))
            following = next((child for child in properties if child.tag in successors), None)
            if following is None:
                properties.append(size)
            else:
                properties.insert(list(properties).index(following), size)
        elif not overwrite:
            continue
        size.set(_qn("w:val"), str(int(docx_font_size_points(points) * 2)))


def apply_omml_font_size(element, points):
    """Set the surrounding math size without flattening script/template structure.

    Word computes script scaling from math structure. Existing explicit run sizes
    belong to the formula itself and are left intact. Native fidelity is checked
    separately; this function does not turn scripts into independently sized text.
    """
    rounded = docx_font_size_points(points)
    for run in element.iter(_qn("m:r")):
        properties = run.find(_qn("w:rPr"))
        if properties is None:
            properties = etree.Element(_qn("w:rPr"))
            run.insert(1 if len(run) and run[0].tag == _qn("m:rPr") else 0, properties)
        if properties.find(_qn("w:sz")) is None:
            _set_word_size(properties, rounded, overwrite=False)
    for control in element.iter(_qn("m:ctrlPr")):
        properties = control.find(_qn("w:rPr"))
        if properties is None:
            properties = etree.SubElement(control, _qn("w:rPr"))
        if properties.find(_qn("w:sz")) is None:
            _set_word_size(properties, rounded, overwrite=False)


def render_formulas(items):
    """`items`: `[(tex, display), ...]` theo đúng thứ tự cần trong TOÀN BỘ
    câu hỏi của 1 mã đề. Trả về list cùng độ dài: 1 phần tử `<m:oMath>`
    (display=False) hoặc `<m:oMathPara>` ĐÃ ép căn trái (display=True) cho
    mỗi công thức, sẵn sàng deepcopy vào tài liệu đích.
    """
    if not items:
        return []

    lines = ["\\documentclass{article}", "\\begin{document}"]
    for i, (tex, display) in enumerate(items):
        wrapped = f"$${tex}$$" if display else f"${tex}$"
        lines.append(f"\\noindent ZZFORMULA{i}ZZ {wrapped}")
        lines.append("")
    lines.append("\\end{document}")
    tex_src = "\n".join(lines)

    with tempfile.TemporaryDirectory() as tmpdir:
        tex_path = os.path.join(tmpdir, "batch.tex")
        docx_path = os.path.join(tmpdir, "batch.docx")
        with open(tex_path, "w", encoding="utf-8") as f:
            f.write(tex_src)
        try:
            subprocess.run(
                ["pandoc", tex_path, "-f", "latex", "-o", docx_path, "--mathml"],
                check=True, timeout=90, capture_output=True, text=True,
            )
        except Exception as e:
            raise PandocMathError(f"pandoc thất bại khi dựng công thức: {e}") from e

        try:
            with zipfile.ZipFile(docx_path) as z:
                doc_xml = z.read("word/document.xml")
        except Exception as e:
            raise PandocMathError(f"không đọc được .docx pandoc vừa dựng: {e}") from e

    root = etree.fromstring(doc_xml)
    body = root.find(_qn("w:body"))
    paragraphs = list(body.findall(_qn("w:p")))

    results = []
    for i, (tex, display) in enumerate(items):
        omath_el = None
        for p in paragraphs:
            found = p.find(_qn("m:oMathPara")) if display else p.find(f".//{_qn('m:oMath')}")
            if found is not None:
                omath_el = found
                paragraphs.remove(p)
                break
        if omath_el is None:
            raise PandocMathError(
                f"không trích được công thức #{i} (display={display}, tex={tex[:60]!r}) "
                "— pandoc có thể đã gộp/rớt một công thức"
            )
        if display:
            _force_left_align(omath_el)
        results.append(copy.deepcopy(omath_el))

    return results


def _force_left_align(omath_para_el):
    """oMathPara mặc định căn giữa (pandoc/Word) — ép về trái, khớp
    `word_exporter.py:691-709`."""
    jc = omath_para_el.find(f"{_qn('m:oMathParaPr')}/{_qn('m:jc')}")
    if jc is not None:
        jc.set(_qn("m:val"), "left")
        return
    pr = etree.SubElement(omath_para_el, _qn("m:oMathParaPr"))
    omath_para_el.insert(0, pr)  # oMathParaPr phải là con ĐẦU TIÊN theo schema
    jc = etree.SubElement(pr, _qn("m:jc"))
    jc.set(_qn("m:val"), "left")


def insert_inline_omath(run, omath_el):
    """Thay `run` (đang chứa chữ nghiêng TeX thô) bằng `<m:oMath>` thật,
    đúng vị trí trong đoạn cha."""
    r = run._r
    parent = r.getparent()
    idx = list(parent).index(r)
    parent.insert(idx, omath_el)
    parent.remove(r)


def insert_display_omath(paragraph, omathpara_el):
    """Thay TOÀN BỘ nội dung `paragraph` (placeholder chữ nghiêng TeX thô)
    bằng `<m:oMathPara>` thật, giữ nguyên `w:pPr` (căn lề...) đã đặt."""
    p = paragraph._p
    for child in list(p):
        if child.tag != _qn("w:pPr"):
            p.remove(child)
    p.append(omathpara_el)


def set_default_math_alignment_left(doc):
    """`w:settings/m:mathPr/m:defJc = left` — ép mặc định Word tự chèn công
    thức mới cũng căn trái, khớp `word_exporter.py:783-793`. Gọi 1 lần cấp
    tài liệu."""
    settings = doc.settings.element
    math_pr = settings.find(_qn("m:mathPr"))
    if math_pr is None:
        math_pr = etree.SubElement(settings, _qn("m:mathPr"))
    def_jc = math_pr.find(_qn("m:defJc"))
    if def_jc is None:
        def_jc = etree.SubElement(math_pr, _qn("m:defJc"))
    def_jc.set(_qn("m:val"), "left")


def flush_omml_math_batch(doc, math_batch, logger=None):
    """Lượt 2 — gọi SAU khi đã dựng xong toàn bộ tài liệu (lượt 1 đã ghi
    placeholder chữ nghiêng TeX thô + gom `math_batch` qua `add_inline`/
    `add_blocks`). Gọi pandoc 1 LẦN cho CẢ batch, thay từng placeholder bằng
    OMML thật theo đúng thứ tự đã gom. Lỗi (thiếu pandoc/timeout/lệch số
    lượng) → log rồi GIỮ NGUYÊN placeholder chữ nghiêng cho cả batch, không
    ném lỗi tiếp — một lượt xuất không được phép crash vì 1 công thức hỏng.
    """
    if not math_batch:
        return
    items = [(tex, kind == "display") for kind, ref, tex in math_batch]
    try:
        omml_elements = render_formulas(items)
    except PandocMathError as e:
        if logger:
            logger.warning("Bỏ qua dựng công thức thật (giữ chữ nghiêng TeX thô): %s", e)
        return

    for (kind, ref, tex), omml_el in zip(math_batch, omml_elements):
        points = get_math_reference_size(ref)
        if points is not None:
            omml_el = copy.deepcopy(omml_el)
            apply_omml_font_size(omml_el, points)
        if kind == "inline":
            insert_inline_omath(ref, omml_el)
        else:
            insert_display_omath(ref, omml_el)

    set_default_math_alignment_left(doc)
