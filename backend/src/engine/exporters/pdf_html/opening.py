"""Bounded opening affinity for PDF, without changing stored TreeDoc.

Paged.js can rewind the entire preceding paragraph for break-after:avoid.
The runtime therefore measures the whole lead/block pair before enabling it;
it does not promise to retain only the last line of an arbitrarily long lead.
"""
from doctree.pagination import derive_columns_pagination


def opening_page_budget_px(safety_px=0):
    """Current preview @page: A4, top 1.15cm, bottom 2cm + safety."""
    return (297 - 11.5 - 20) * 96 / 25.4 - max(0, int(safety_px))


def opening_candidate_attributes(doc):
    """Only direct first paragraph + adjacent columns/table, never a caption guess."""
    if not isinstance(doc, dict) or doc.get('side') in ('left', 'right'):
        return ''
    blocks = doc.get('content') or []
    if len(blocks) < 2 or blocks[0].get('type') != 'paragraph':
        return ''
    kind = blocks[1].get('type')
    if kind not in ('columns', 'table'):
        return ''
    atomic = kind == 'columns' and derive_columns_pagination(blocks[1]).keep_row_together
    return f' data-pdf-opening-kind="{kind}" data-pdf-opening-atomic="{"true" if atomic else "false"}"'


PDF_OPENING_CSS = """
.pdf-opening-lead { break-after: avoid; page-break-after: avoid; }
.pdf-opening-group { break-inside: avoid; page-break-inside: avoid; }
.pdf-pagination-error { color: #a40000; padding: 12px; font-family: sans-serif; }
"""


PDF_OPENING_SCRIPT = r"""
function preparePDFOpeningKeeps(pageBudgetPx, atomicQuestions) {
    const diagnostics = [];
    window.__examOpeningKeepDiagnostics = diagnostics;
    window.__examPaginationError = null;
    if (atomicQuestions) return true; // Preserve shuffled/packed policy.
    const originalWidth = document.body.style.getPropertyValue('width');
    const originalPriority = document.body.style.getPropertyPriority('width');
    let fatalMessage = null;
    try {
        // Match the current A4 printable-width profile, not viewer width.
        document.body.style.setProperty('width', '183mm', 'important');
        document.querySelectorAll('.question-content[data-pdf-opening-kind]').forEach(content => {
            const question = content.closest('.question');
            const id = question ? question.id : '';
            const lead = content.children[0];
            const block = content.children[1];
            const kind = content.dataset.pdfOpeningKind;
            const sourceAtomic = content.dataset.pdfOpeningAtomic === 'true';
            const record = {id: id, section: id.startsWith('qsol-') ? 'solution' : 'exam',
                kind: kind, sourceAtomic: sourceAtomic, pageBudgetPx: pageBudgetPx};
            diagnostics.push(record);
            const finish = status => {
                record.status = status;
                content.dataset.pdfOpeningDiagnostic = JSON.stringify(record);
            };
            if (!lead || lead.tagName !== 'P' || !block ||
                !(kind === 'columns' ? block.matches('.doc-columns') : block.matches('table.doc-table'))) {
                finish('skipped-dom-shape');
                return;
            }
            lead.classList.remove('pdf-opening-lead');
            lead.removeAttribute('data-pdf-opening-lead');
            block.removeAttribute('data-pdf-opening-block');
            const leadRect = lead.getBoundingClientRect();
            const blockRect = block.getBoundingClientRect();
            const bottomMargin = Math.max(0, parseFloat(getComputedStyle(block).marginBottom) || 0);
            const blockHeight = blockRect.height + bottomMargin;
            const pairHeight = Math.max(leadRect.bottom, blockRect.bottom) + bottomMargin - leadRect.top;
            record.leadHeightPx = leadRect.height;
            record.blockHeightPx = blockHeight;
            record.pairHeightPx = pairHeight;
            if (![leadRect.height, blockHeight, pairHeight, pageBudgetPx].every(Number.isFinite) ||
                leadRect.height <= 0 || blockHeight <= 0 || pageBudgetPx <= 0) {
                finish('skipped-unmeasurable');
                return;
            }
            if (sourceAtomic && blockHeight > pageBudgetPx) {
                record.fatal = true;
                finish('unsupported-oversized-minipage');
                fatalMessage = 'Khối minipage mở đầu ' + id + ' cao hơn vùng trang PDF (' +
                    blockHeight.toFixed(1) + 'px > ' + pageBudgetPx.toFixed(1) +
                    'px); chưa thể giữ nguyên khối mà không cắt nội dung.';
                return;
            }
            if (pairHeight > pageBudgetPx) {
                finish('skipped-pair-too-tall');
                return; // Never add an impossible keep or whole-question retry.
            }
            lead.classList.add('pdf-opening-lead');
            lead.dataset.pdfOpeningLead = id;
            block.dataset.pdfOpeningBlock = id;
            // Paged.js table pagination does not reliably honour only the
            // preceding paragraph's break-after. Use a measured, bounded group.
            const group = document.createElement('div');
            group.className = 'pdf-opening-group';
            content.insertBefore(group, lead);
            // A newly moved first question must not strand its section title.
            // Group only the measured opening, never the whole question.
            const heading = question && question.previousElementSibling;
            if (heading && heading.matches('.section-header') && content === question.firstElementChild) {
                const headingStyle = getComputedStyle(heading);
                const headingHeight = heading.getBoundingClientRect().height +
                    Math.max(0, parseFloat(headingStyle.marginTop) || 0) +
                    Math.max(0, parseFloat(headingStyle.marginBottom) || 0);
                record.sectionOpeningHeightPx = pairHeight + headingHeight;
                record.sectionHeadingKept = record.sectionOpeningHeightPx <= pageBudgetPx;
                if (record.sectionHeadingKept) {
                    group.append(heading);
                }
            }
            group.append(lead, block);
            finish('applied');
        });
    } finally {
        if (originalWidth) document.body.style.setProperty('width', originalWidth, originalPriority);
        else document.body.style.removeProperty('width');
    }
    if (fatalMessage) {
        window.__examPaginationError = {code: 'oversized-opening-minipage', message: fatalMessage};
        const warning = document.createElement('div');
        warning.className = 'pdf-pagination-error';
        warning.setAttribute('role', 'alert');
        warning.textContent = fatalMessage;
        const loader = document.getElementById('pagedjs-loader');
        if (loader) loader.replaceWith(warning);
        else document.body.prepend(warning);
        return false;
    }
    return true;
}
"""
