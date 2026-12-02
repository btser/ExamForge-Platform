"""Explicit, unnumbered table-caption relations in a bounded minipage profile."""
from .read.tex_presentation import PresentationSyntaxError


TABLE_CAPTION_RELATION = {"version": 1, "source": "captionof*"}


def validate_table_caption(column):
    """Ordinary adjacent blocks remain unrelated unless explicitly marked."""
    if "table_caption" not in column:
        return False
    relation = column["table_caption"]
    if (not isinstance(relation, dict) or set(relation) != set(TABLE_CAPTION_RELATION)
            or type(relation.get("version")) is not int or relation != TABLE_CAPTION_RELATION):
        raise PresentationSyntaxError("table_caption phải là {version: 1, source: 'captionof*'}")
    if "minipage" not in column:
        raise PresentationSyntaxError("table_caption chỉ hỗ trợ trong minipage nguồn")
    blocks = column.get("content")
    if (not isinstance(blocks, list) or len(blocks) != 2
            or not all(isinstance(block, dict) for block in blocks)
            or blocks[0].get("type") != "table" or blocks[1].get("type") != "paragraph"):
        raise PresentationSyntaxError("table_caption yêu cầu đúng một bảng và một paragraph chú thích")
    nodes = blocks[1].get("content")
    if (not isinstance(nodes, list) or not nodes
            or any(not isinstance(node, dict) or node.get("type") != "text"
                   or not isinstance(node.get("text"), str) for node in nodes)
            or not any(node["text"].strip() for node in nodes)):
        raise PresentationSyntaxError("table_caption hiện chỉ hỗ trợ chú thích text không rỗng")
    return True


def has_table_caption(value):
    """Inspect structured data, never serialized source text."""
    if isinstance(value, dict):
        return ("table_caption" in value or any(has_table_caption(child) for child in value.values()))
    return isinstance(value, (list, tuple)) and any(has_table_caption(child) for child in value)
