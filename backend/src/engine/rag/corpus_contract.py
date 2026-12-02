"""Shared, deterministic corpus identity for lexical and vector readiness."""
from __future__ import annotations
import hashlib
import json
from .curriculum import canonical_metadata, excluded_metadata, load_curriculum_data


def _digest(value):
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()


def corpus_manifest(documents, model_id=None, dimensions=1024):
    entries = []
    seen = set()
    for document in documents:
        if excluded_metadata(document['metadata']):
            continue
        metadata = canonical_metadata(document['metadata'])
        if metadata['grade'] not in (10,11,12) or metadata['subject'] not in ('Toán','Vật Lí','Hóa Học','Sinh Học'):
            continue
        key = (document['book_id'], document['section_id'])
        if key in seen:
            raise ValueError('Duplicate corpus section identity')
        seen.add(key)
        text_hash = hashlib.sha256(document['content'].encode('utf-8')).hexdigest()
        if document.get('content_sha256') and document['content_sha256'].strip() != text_hash:
            raise ValueError('Stored vector content checksum does not match text')
        entries.append({'book_id':key[0], 'section_id':key[1], 'content_sha256':text_hash, 'metadata': {k:metadata[k] for k in ('subject','grade','chapter_id','lesson_id','chapter','lesson')}})
    entries.sort(key=lambda d:(d['book_id'],d['section_id']))
    return {'corpus_version':_digest(entries), 'curriculum_sha256':_digest(load_curriculum_data()), 'document_count':len(entries), 'model_id':model_id, 'dimensions':dimensions}


def verify_manifest(lexical_documents, lexical_manifest, vector_documents, vector_books, model_id, embedding_profile=None):
    lexical = corpus_manifest(lexical_documents)
    vector = corpus_manifest(vector_documents)
    if not lexical['document_count']:
        raise RuntimeError('RAG corpus is empty')
    for key in ('corpus_version','curriculum_sha256','document_count','dimensions'):
        if lexical_manifest.get(key) != lexical[key] or vector[key] != lexical[key]:
            raise RuntimeError('RAG BM25/vector corpus or curriculum version mismatch')
    by_book = {}
    for document in vector_documents:
        if not excluded_metadata(document['metadata']):
            by_book.setdefault(document['book_id'],[]).append(document)
    registered = {book['book_id']:book for book in vector_books}
    for book_id, documents in by_book.items():
        actual = corpus_manifest(documents,model_id)
        recorded = registered.get(book_id,{})
        if any(recorded.get(key) != actual[key] for key in ('corpus_version','curriculum_sha256','document_count','model_id','dimensions')):
            raise RuntimeError('RAG vector model or book manifest mismatch')
        if embedding_profile is not None and recorded.get('embedding_profile') != embedding_profile:
            raise RuntimeError('RAG embedding profile mismatch; re-embed with the configured model and prompt policy')
    return lexical
