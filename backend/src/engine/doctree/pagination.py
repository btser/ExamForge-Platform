"""Source-bounded pagination intent, independent of renderer geometry.

Phase 5A derives intent from existing ``column.minipage`` provenance only.
It does not add persisted flags, infer captions from text/font size, or enable
Word/PDF keep rules. A minipage's content is one source-bounded group, including
any image, table and caption inside it. An adjacent paragraph outside that
column is never pulled into the group merely because it resembles a caption.

Consumers still validate the full TreeDoc using ``schema.validate``. This
module validates retained minipage metadata, but does not replace schema or
visual capability checks. In particular, valid height/inner-position metadata
can produce an intent while the current renderer continues to reject it.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from .presentation import validate_column_minipage
from .read.tex_presentation import MinipageSpec, PresentationSyntaxError


@dataclass(frozen=True)
class ColumnPaginationIntent:
    """Keep request for exactly one direct column's existing content.

    ``keep_together`` expresses the source request, not proof that the content
    fits a page. Fit, oversized-content handling and the writer's ability to
    honour this request belong to the later renderer phase.
    """

    index: int
    source: Literal["minipage", "flow"]
    keep_together: bool
    minipage: MinipageSpec | None = None


@dataclass(frozen=True)
class ColumnsPaginationIntent:
    """Pagination requests for one ``columns`` node, not its neighbours.

    A whole-row keep is requested only when every direct column has explicit
    minipage provenance. Mixed layouts retain individual column requests; they
    do not make ordinary flow columns or neighbouring blocks atomic. Nested
    columns must be assessed separately at their own structural boundary.
    """

    columns: tuple[ColumnPaginationIntent, ...]
    keep_row_together: bool


def derive_columns_pagination(node: dict) -> ColumnsPaginationIntent:
    """Return immutable intent without changing or retaining mutable TreeDoc.

    Borderless tables, ``footnotesize``, caption-like words and generic legacy
    ``columns`` nodes are not provenance. Missing provenance therefore means
    flow; malformed explicit provenance fails rather than silently falling
    back to flow. Existing visual guards remain unchanged and must still run
    when a renderer is invoked.
    """
    if not isinstance(node, dict) or node.get("type") != "columns":
        raise PresentationSyntaxError("pagination intent requires a columns node")
    columns = node.get("columns")
    if not isinstance(columns, list) or not columns:
        raise PresentationSyntaxError("pagination intent requires nonempty columns")

    intents = []
    for index, column in enumerate(columns):
        if not isinstance(column, dict):
            raise PresentationSyntaxError("pagination column must be an object")
        spec = validate_column_minipage(column)
        intents.append(ColumnPaginationIntent(
            index=index,
            source="minipage" if spec is not None else "flow",
            keep_together=spec is not None,
            minipage=spec,
        ))

    return ColumnsPaginationIntent(
        columns=tuple(intents),
        keep_row_together=all(intent.keep_together for intent in intents),
    )
