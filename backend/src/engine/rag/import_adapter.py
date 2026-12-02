"""Pure, gold-blind conversion of import drafts to stable retrieval queries."""
from __future__ import annotations
import hashlib
import json
from typing import Any
from .curriculum import canonical_subject, normalized_subject

SUPPORTED = {normalized_subject(s) for s in ('Toán', 'Vật Lí', 'Hóa Học')}

def _text(node: Any) -> str:
    if node is None:
        return ''
    if isinstance(node, str):
        return node.strip()
    if isinstance(node, list):
        return '\n'.join(filter(None, (_text(n) for n in node)))
    if not isinstance(node, dict):
        raise ValueError('Query content must be a document tree')
    kind = node.get('type')
    if kind in ('image', 'image_inline'):
        return ''
    if kind in ('math', 'math_block'):
        return '$' + str(node.get('tex', '')).strip() + '$' if node.get('tex') else ''
    if kind in ('text', 'code_block'):
        return str(node.get('text', '')).strip()
    if kind == 'table':
        return '\n'.join(' | '.join(_text(cell) for cell in row) for row in node.get('rows', []))
    if kind == 'paragraph':
        return ' '.join(filter(None, (_text(n) for n in node.get('content', []))))
    if kind == 'hard_break':
        return '\n'
    return '\n'.join(filter(None, (_text(node[k]) for k in ('content', 'items', 'rows', 'columns') if k in node)))

def _has_image(node):
    if isinstance(node, list):
        return any(_has_image(n) for n in node)
    if isinstance(node, dict):
        return node.get('type') in ('image','image_inline') or any(_has_image(v) for k,v in node.items() if k in ('content','items','rows','columns'))
    return False


QUERY_HASH_POLICY = 'retrieval-input-v2'
MAX_PARENT_DEPTH = 128


def _image_ids(node):
    if isinstance(node, list):
        return set().union(*(_image_ids(n) for n in node)) if node else set()
    if isinstance(node, dict):
        found = {str(node['figure_id'])} if node.get('type') in ('image','image_inline') and node.get('figure_id') is not None else set()
        for key in ('content','items','rows','columns'):
            found.update(_image_ids(node.get(key)))
        return found
    return set()


def _query_material(item):
    content = item.get('content_doc', item.get('content'))
    trees = [content]
    if item.get('question_type') in ('mc','tf','choice','truefalse'):
        trees.extend(d.get('content') for d in item.get('details', []))
    refs = set().union(*(_image_ids(tree) for tree in trees))
    images = []
    for image in item.get('_images', []):
        identity = str(image.get('id', image.get('figure_id', '')))
        if identity in refs:
            images.append({k:v for k,v in image.items() if k in ('id','figure_id','storage_path','raw_code','img_type','sha256','fingerprint','content_sha256')})
    images.sort(key=lambda value: json.dumps(value,sort_keys=True))
    return {'question_type':item.get('question_type'), 'text':'\n'.join(filter(None,(_text(tree) for tree in trees))), 'image_refs':sorted(refs), 'images':images}


def _parent_chain(item, by_id):
    parent = item.get('parent_id')
    while parent is not None:
        yield parent
        parent = by_id[parent].get('parent_id')

def prepare_import(items, subject, grade) -> list[dict[str, Any]]:
    """Validate IDs/relationships and produce entries without modifying drafts."""
    if not isinstance(items, list) or any(not isinstance(i, dict) for i in items):
        raise ValueError('items must be a list of draft objects')
    if not isinstance(subject, str) or not subject.strip():
        raise ValueError('subject must be a nonempty string')
    if not isinstance(grade, int) or isinstance(grade, bool):
        raise ValueError('grade must be an integer')
    # The parser's public payload nests database rows; accept flat drafts too.
    normalized = []
    for item in items:
        if 'table_question' in item:
            question = item['table_question']
            if not isinstance(question, dict):
                raise ValueError('table_question must be an object')
            details = item.get('table_details') or {}
            if not isinstance(details, dict) or not isinstance(details.get('records', []), list):
                raise ValueError('table_details.records must be a list')
            images = item.get('table_images', [])
            if not isinstance(images, list) or any(not isinstance(image, dict) for image in images):
                raise ValueError('table_images must be a list of objects')
            if any(not isinstance(detail, dict) for detail in details.get('records', [])):
                raise ValueError('table_details.records must contain objects')
            normalized.append({**question, 'details': details.get('records', []), '_images': images})
        else:
            details = item.get('details', [])
            if not isinstance(details, list) or any(not isinstance(detail, dict) for detail in details):
                raise ValueError('details must contain objects')
            normalized.append(dict(item))
    by_id = {}
    for item in normalized:
        identifier = item.get('public_id')
        if not isinstance(identifier, str) or not identifier.strip() or identifier != identifier.strip():
            raise ValueError('Every draft requires a stable nonempty public_id')
        if identifier in by_id:
            raise ValueError('Duplicate public_id')
        by_id[identifier] = item
    parent_ids = set()
    for identifier, item in by_id.items():
        parent = item.get('parent_id')
        if parent is not None and (not isinstance(parent, str) or parent not in by_id):
            raise ValueError('parent_id must reference an existing draft')
        visited = {identifier}
        while parent is not None:
            if len(visited) > MAX_PARENT_DEPTH:
                raise ValueError('Parent context depth exceeds the 128-level complexity limit')
            if parent in visited:
                raise ValueError('Cyclic parent relationship')
            visited.add(parent); parent_ids.add(parent)
            parent = by_id[parent].get('parent_id')
            if parent is not None and (not isinstance(parent, str) or parent not in by_id):
                raise ValueError('parent_id must reference an existing draft')
    try:
        canonical = canonical_subject(subject)
    except ValueError:
        canonical = subject
    supported = grade in (10, 11, 12) and (normalized_subject(canonical) in SUPPORTED or (normalized_subject(canonical) == normalized_subject('Sinh Học') and grade == 11))
    entries = []
    for identifier, item in by_id.items():
        own_material = _query_material(item)
        own = own_material['text']
        ancestor_material = [_query_material(by_id[parent]) for parent in _parent_chain(item,by_id)]
        parents = [material['text'] for material in ancestor_material]
        query = '\n\n'.join(filter(None, [*reversed(parents), own])).strip()
        if len(query) > 50000:
            raise ValueError('Query text exceeds 50000 characters')
        visual = _has_image(item.get('content_doc', item.get('content'))) or any(_has_image(d.get('content')) for d in item.get('details', []) if isinstance(d, dict) and item.get('question_type') in ('mc','tf','choice','truefalse')) or any(_has_image(by_id[p].get('content_doc',by_id[p].get('content'))) or any(_has_image(d.get('content')) for d in by_id[p].get('details', []) if by_id[p].get('question_type') in ('mc','tf','choice','truefalse')) for p in _parent_chain(item,by_id))
        outcome, reason = 'ready', None
        if not supported: outcome, reason = 'unsupported', 'unsupported_subject_grade'
        elif identifier in parent_ids or item.get('question_type') in ('st', 'cd', 'stimulus', 'context'): outcome, reason = 'context', 'context_parent'
        elif visual: outcome, reason = 'unresolved', 'requires_visual_context'
        elif not own: outcome, reason = 'skipped', 'image_only_or_empty'
        material = json.dumps({'policy':QUERY_HASH_POLICY, 'subject':canonical, 'grade':grade, 'draft_id':identifier, 'parent_id':item.get('parent_id'), 'own':own_material, 'ancestors':ancestor_material}, ensure_ascii=False,sort_keys=True,separators=(',',':'))
        entries.append({'draft_id': identifier, 'parent_id': item.get('parent_id'), 'query_hash': hashlib.sha256(material.encode('utf-8')).hexdigest(), 'query_text': query, 'requires_visual_context': visual, 'outcome': outcome, 'reason': reason})
    return entries
