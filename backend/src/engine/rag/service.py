"""Suggestion-only import facade. Optional ML dependencies load inside jobs."""
from __future__ import annotations
import copy
import hashlib
from .import_adapter import prepare_import
from .curriculum import canonical_metadata, canonical_subject, excluded_metadata
from . import runtime


def _evidence(result, subject, grade):
    evidence = []
    for candidate in result.get('candidates', []):
        if not isinstance(candidate, dict) or not isinstance(candidate.get('metadata'), dict):
            continue
        metadata = candidate['metadata']
        if excluded_metadata(metadata):
            continue
        try:
            metadata = canonical_metadata(metadata)
        except (ValueError, KeyError, TypeError):
            continue
        if metadata['subject'] != subject or metadata['grade'] != grade:
            continue
        if not candidate.get('book_id') or not candidate.get('section_id'):
            continue
        evidence.append({k: candidate[k] for k in ('book_id', 'section_id', 'content', 'rank', 'vector_rank', 'cosine_similarity', 'bm25_rank', 'bm25_score', 'hybrid_score', 'raw_rrf_score', 'rerank_score') if k in candidate} | {'metadata': metadata})
    return evidence


def _classify_entries(entries, subject, grade, progress_callback=None):
    """Return per-draft suggestions, never apply curriculum labels to inputs.

    progress_callback receives (completed_count, total_count), once per draft.
    Initialization/retrieval failures become per-item outcomes without secrets.
    """
    suggestions = []
    def emit(entry, **updates):
        record = {**entry, 'suggestion': None, 'evidence': [], **updates}
        if record['outcome'] == 'unsupported':
            record['outcome'] = 'unsupported_scope'
        suggestions.append(record)
        if progress_callback is not None:
            progress_callback(len(suggestions), len(entries))
    ready = any(entry['outcome'] == 'ready' for entry in entries)
    if not runtime.enabled() or not ready:
        for entry in entries:
            emit(entry, **({'outcome': 'disabled', 'reason': 'rag_disabled'} if entry['outcome'] == 'ready' else {}))
        return {'suggestions': suggestions}
    canonical = canonical_subject(subject)
    processed = set()
    try:
        with runtime.job_scope(canonical, grade) as searcher:
            if getattr(searcher, 'formula_rewrite_enabled', False) or getattr(searcher, 'method_rewrite_enabled', False):
                try:
                    if runtime.enabled('RAG_MODAL_WARMUP'):
                        searcher.warmup_rewrite_model()
                    searcher.prepare_rewrites([e['query_text'] for e in entries if e['outcome'] == 'ready'])
                finally:
                    searcher.release_rewrite_model()
            if getattr(searcher,'rerank_enabled',False) and runtime.enabled('RAG_MODAL_WARMUP'):
                searcher.warmup_rerank_model()
            for entry in entries:
                processed.add(entry['draft_id'])
                if entry['outcome'] != 'ready':
                    emit(entry)
                    continue
                try:
                    result = searcher.classify(entry['query_text'], debug=True)
                    evidence = _evidence(result, canonical, grade)
                    if not evidence:
                        emit(entry, outcome='unresolved', reason='no_valid_curriculum_evidence')
                    else:
                        top = evidence[0]['metadata']
                        emit(entry, outcome='suggested', reason=None, suggestion={'subject': canonical, 'grade': grade, 'chapter': top['chapter'], 'lesson': top['lesson'], 'complexity': None}, evidence=evidence)
                except Exception as error:
                    emit(entry, outcome='error', reason='retrieval_failed', error={'type': type(error).__name__})
    except Exception as error:
        if isinstance(error, runtime.CorpusChangedError):
            for record in suggestions:
                if record['outcome'] == 'suggested':
                    record.update(outcome='error', reason='corpus_changed', suggestion=None, evidence=[], error={'type':type(error).__name__})
        for entry in entries:
            if entry['draft_id'] not in processed:
                emit(entry, **({'outcome': 'error', 'reason': 'runtime_unavailable', 'error': {'type': type(error).__name__}} if entry['outcome'] == 'ready' else {}))
    return {'suggestions': suggestions}


def _cache_key(entry, fingerprint):
    return hashlib.sha256((entry['query_hash'] + ':' + fingerprint).encode('utf-8')).hexdigest()


def classify_import(items, subject, grade, progress_callback=None, *, cache=None, run_token=None):
    """Classify cache misses from the complete validated snapshot.

    Cache is a server-owned per-upload snapshot. This function never mutates it;
    returned cache_updates must be committed under the caller's run-token fence.
    """
    entries = prepare_import(items,subject,grade)
    def finish(records, updates=None):
        return {'suggestions':records,'cache_updates':updates or {}, 'counters':{
            'processed':len(records), 'classified_new':sum(r['outcome']=='suggested' and not r.get('reused') for r in records),
            'reused':sum(bool(r.get('reused')) for r in records),
        }}
    if cache is None or not runtime.enabled() or not any(e['outcome']=='ready' for e in entries):
        records = _classify_entries(entries,subject,grade,progress_callback)['suggestions']
        for record in records:
            record.update(reused=False,source_run_token=run_token)
        return finish(records)
    canonical = canonical_subject(subject)
    records = {}
    misses = []
    keys = {}
    try:
        state = runtime.pipeline_state()
    except Exception as error:
        for entry in entries:
            records[entry['draft_id']] = {**entry,'outcome':'error' if entry['outcome']=='ready' else ('unsupported_scope' if entry['outcome']=='unsupported' else entry['outcome']), 'reason':'runtime_unavailable' if entry['outcome']=='ready' else entry['reason'], 'suggestion':None,'evidence':[],'reused':False,'source_run_token':run_token}
        if progress_callback:
            progress_callback(len(entries),len(entries))
        return finish(list(records.values()))
    for entry in entries:
        key = _cache_key(entry,state['fingerprint'])
        keys[entry['draft_id']] = key
        cached = cache.get(key) if state['cacheable'] else None
        evidence = _evidence({'candidates':cached.get('evidence',[])},canonical,grade) if isinstance(cached,dict) else []
        if entry['outcome']=='ready' and isinstance(cached,dict) and cached.get('outcome')=='suggested' and cached.get('query_hash')==entry['query_hash'] and cached.get('pipeline_fingerprint')==state['fingerprint'] and evidence:
            top = evidence[0]['metadata']
            expected = {'subject':canonical,'grade':grade,'chapter':top['chapter'],'lesson':top['lesson'],'complexity':None}
            if cached.get('suggestion') == expected:
                records[entry['draft_id']] = {**copy.deepcopy(cached),**entry,'outcome':'suggested','reused':True,'evidence':evidence}
                continue
        if entry['outcome']=='ready':
            misses.append(entry)
        else:
            records[entry['draft_id']] = {**entry,'outcome':'unsupported_scope' if entry['outcome']=='unsupported' else entry['outcome'],'suggestion':None,'evidence':[],'reused':False,'source_run_token':run_token}
    completed = len(records)
    if progress_callback:
        progress_callback(completed,len(entries))
    if misses:
        result = _classify_entries(misses,subject,grade,lambda done,total: progress_callback(completed+done,len(entries)) if progress_callback else None)
        for record in result['suggestions']:
            record.update(reused=False,source_run_token=run_token,pipeline_fingerprint=state['fingerprint'])
            records[record['draft_id']] = record
    updates = {}
    try:
        post = runtime.pipeline_state()
        if post['fingerprint'] != state['fingerprint'] or post['cacheable'] != state['cacheable']:
            raise runtime.CorpusChangedError('Pipeline changed during classification')
        if state['cacheable']:
            updates = {keys[record['draft_id']]:copy.deepcopy(record) for record in records.values() if record['outcome']=='suggested' and not record['reused']}
    except Exception:
        for record in records.values():
            if record['outcome']=='suggested':
                record.update(outcome='error',reason='corpus_changed',suggestion=None,evidence=[],reused=False)
    return finish([records[entry['draft_id']] for entry in entries],updates)
