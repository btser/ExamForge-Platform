"""Bounded fixed-height minipages for HTML, with measured PDF rejection.

This deliberately does not lift the DOCX presentation guard. Only uniformly
source-centered outer boxes have a geometric HTML mapping here; TeX's top and
bottom reference baselines are not approximated by CSS edge alignment.
"""
from __future__ import annotations

import math

from ..minipage_layout import MinipageBoxIntent, derive_minipage_box_intent
from ..presentation import UnsupportedPresentation


def minipage_height_intents(node: dict) -> tuple[MinipageBoxIntent, ...] | None:
    """Validate the whole direct row when any source column declares height.

    None leaves the old no-height rendering path byte-for-byte unchanged.
    Natural-height siblings remain possible only with explicit outer ``c``.
    """
    columns = node.get('columns', [])
    if not any(isinstance(c.get('minipage'), dict) and 'height' in c['minipage']
               for c in columns):
        return None
    intents = []
    for column in columns:
        intent = derive_minipage_box_intent(column)
        if (intent is None or not intent.spec.optional_arguments
                or intent.outer_position != 'c' or not intent.spec.width.reference):
            raise UnsupportedPresentation(
                'HTML minipage có chiều cao yêu cầu mọi cột trực tiếp có nguồn minipage, '
                'chiều rộng tương đối và position=[c] tường minh'
            )
        if intent.height_points is not None and intent.inner_position not in {'t', 'c'}:
            raise UnsupportedPresentation(
                'HTML minipage có chiều cao chỉ hỗ trợ inner_position t/c; '
                'b cần độ sâu dòng cuối chưa được lưu, s cần ngữ nghĩa giãn dọc'
            )
        intents.append(intent)
    return tuple(intents)


def fixed_minipage_html(intent: MinipageBoxIntent, body: str) -> str:
    """Own the column's exact physical box; never hide or shrink overflow."""
    if (intent.outer_position != 'c' or not intent.spec.optional_arguments
            or not intent.spec.width.reference or intent.height_points is None
            or not math.isfinite(intent.height_points) or intent.height_points <= 0
            or intent.inner_position not in {'t', 'c'}):
        raise UnsupportedPresentation('HTML fixed minipage cần chiều cao và inner_position t/c')
    alignment = {'t': 'flex-start', 'c': 'center'}[intent.inner_position]
    return (f'<div class="doc-minipage-fixed" data-minipage-height-pt="{intent.height_points:.12g}" '
            f'data-minipage-inner-position="{intent.inner_position}" '
            f'style="height:{intent.height_points:.12g}pt;display:flex;flex-direction:column;'
            f'justify-content:{alignment};flex:none;overflow:visible;padding:0;border:0">'
            '<div class="doc-minipage-content" style="display:flow-root;flex-shrink:0">'
            + body + '</div></div>')


def guard_unmeasured_minipage_html(markup: str) -> None:
    """Reject our generated fixed boxes on routes without measured validation.

    This marker check is for trusted writer output, not arbitrary HTML validation.
    Native shuffled printing and legacy height measurement are not yet enabled.
    """
    if '<div class="doc-minipage-fixed"' in markup:
        raise UnsupportedPresentation(
            'Minipage có chiều cao chỉ được xuất qua PDF PagedJS đã kiểm tra; '
            'đường native/đo chiều cao chưa hỗ trợ'
        )


HTML_MINIPAGE_SCRIPT = r"""
function validateHTMLMinipageHeights(pageBudgetPx, paginated = false) {
    if (window.__examPaginationError) return false;
    if (!paginated || !Array.isArray(window.__examMinipageHeightDiagnostics))
        window.__examMinipageHeightDiagnostics = [];
    const diagnostics = window.__examMinipageHeightDiagnostics;
    const originalWidth = document.body.style.getPropertyValue('width');
    const originalPriority = document.body.style.getPropertyPriority('width');
    let errorMessage = null;
    try {
        if (!paginated) document.body.style.setProperty('width', '183mm', 'important');
        const selector = paginated ? '.pagedjs_page .doc-minipage-fixed' : '.doc-minipage-fixed';
        for (const box of document.querySelectorAll(selector)) {
            const rect = box.getBoundingClientRect();
            const inner = box.querySelector(':scope > .doc-minipage-content');
            const record = {phase: paginated ? 'after' : 'before',
                question: box.closest('.question')?.id || '',
                innerPosition: box.dataset.minipageInnerPosition,
                heightPt: Number(box.dataset.minipageHeightPt), heightPx: rect.height,
                topPx: rect.top, bottomPx: rect.bottom,
                pageBudgetPx: pageBudgetPx};
            record.expectedHeightPx = record.heightPt * 96 / 72;
            let status = 'ok';
            if (!inner || ![rect.top, rect.bottom, rect.height, rect.width, pageBudgetPx,
                    record.expectedHeightPx].every(Number.isFinite)
                    || rect.height <= 0 || rect.width <= 0 || pageBudgetPx <= 0
                    || record.expectedHeightPx <= 0) {
                status = 'unmeasurable-box';
            } else if (Math.abs(rect.height - record.expectedHeightPx) > 1) {
                status = 'box-height-mismatch';
            } else {
                const contentRect = inner.getBoundingClientRect();
                let top = contentRect.top, bottom = contentRect.bottom;
                // Descendants may paint outside a nominal flow-root (negative
                // margins, nested boxes, positioned images or math elements).
                for (const descendant of inner.querySelectorAll('*')) {
                    // Definition geometry is not paint. A clipped SVG viewport
                    // owns its visible extent, not every path's unclipped bbox.
                    if (descendant.closest('defs, clipPath, symbol, mask, pattern, marker')) continue;
                    let clipped = false;
                    for (let svg = descendant.ownerSVGElement; svg; svg = svg.ownerSVGElement) {
                        if (['hidden', 'clip'].includes(getComputedStyle(svg).overflow)) {
                            clipped = true;
                            break;
                        }
                    }
                    if (clipped) continue;
                    if (descendant.namespaceURI === 'http://www.w3.org/2000/svg'
                            && descendant.localName === 'svg'
                            && !['hidden', 'clip'].includes(getComputedStyle(descendant).overflow)) {
                        // Layout rects omit strokes, markers and filter paint.
                        // Do not certify un-clipped SVG from geometry alone.
                        status = 'unsupported-visible-svg';
                        continue;
                    }
                    for (const bounds of descendant.getClientRects()) {
                        if (!Number.isFinite(bounds.top) || !Number.isFinite(bounds.bottom)) {
                            status = 'unmeasurable-content';
                            continue;
                        }
                        if (bounds.height > 0 && bounds.width > 0) {
                            top = Math.min(top, bounds.top);
                            bottom = Math.max(bottom, bounds.bottom);
                        }
                    }
                }
                record.contentHeightPx = contentRect.height;
                record.contentTopPx = top - rect.top;
                record.contentBottomPx = bottom - rect.top;
                const rowHeights = [];
                for (let row = box.closest('.doc-columns'); row;
                        row = row.parentElement?.closest('.doc-columns')) {
                    rowHeights.push(row.getBoundingClientRect().height);
                }
                record.rowHeightsPx = rowHeights;
                if (![contentRect.height, top, bottom].every(Number.isFinite))
                    status = 'unmeasurable-content';
                else if (rowHeights.some(height => !Number.isFinite(height) || height <= 0))
                    status = 'unmeasurable-row';
                else if (rowHeights.some(height => height > pageBudgetPx + 1))
                    status = 'row-exceeds-page';
                else if (rect.height > pageBudgetPx + 1)
                    status = 'box-exceeds-page';
                else if (top < rect.top - 1 || bottom > rect.bottom + 1)
                    status = 'content-exceeds-box';
                else if (paginated) {
                    const pageContent = box.closest('.pagedjs_page_content');
                    const pageRect = pageContent?.getBoundingClientRect();
                    if (!pageRect || pageRect.height <= 0)
                        status = 'unmeasurable-page';
                    else if (rect.top < pageRect.top - 1 || rect.bottom > pageRect.bottom + 1)
                        status = 'box-exceeds-page-fragment';
                }
            }
            record.status = status;
            diagnostics.push(record);
            box.dataset.minipageHeightDiagnostic = JSON.stringify(record);
            if (status !== 'ok' && !errorMessage)
                errorMessage = 'HTML minipage có chiều cao không thể xuất an toàn (' + status +
                    ', ' + record.question + ', ' + rect.height.toFixed(1) + 'px).';
        }
    } finally {
        if (!paginated) {
            if (originalWidth) document.body.style.setProperty('width', originalWidth, originalPriority);
            else document.body.style.removeProperty('width');
        }
    }
    if (!errorMessage) return true;
    window.__examPaginationError = {code: 'minipage-height-overflow', message: errorMessage};
    const warning = document.createElement('div');
    warning.className = 'pdf-pagination-error';
    warning.setAttribute('role', 'alert');
    warning.textContent = errorMessage;
    const loader = document.getElementById('pagedjs-loader');
    if (loader) loader.replaceWith(warning);
    else document.body.prepend(warning);
    return false;
}
"""
