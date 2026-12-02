"""Lazy retrieval configuration and serialized per-import runtime scope."""
from __future__ import annotations
import os
import json
import hashlib
import logging
import shlex
import threading
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse, unquote
from .embedding import DEFAULT_MODEL, DEFAULT_MAX_SEQ_LENGTH, DEFAULT_QUERY_BATCH_SIZE, DEFAULT_MODEL_CACHE, embedding_profile

ROOT = Path(__file__).resolve().parents[4]
class CorpusChangedError(RuntimeError):
    """The retrieval corpus could not be verified unchanged after a job."""

BATCH_LOCK = threading.RLock()
_searcher = None
_searcher_key = None

def enabled(name='RAG_ENABLED'):
    return os.getenv(name, 'false').strip().lower() in ('1', 'true', 'yes', 'on')

_database_pool_module = None
_database_pool_lifecycle_lock = threading.RLock()


def start_database_pool():
    """Opt the API into lazy pooling; disabled startup imports no DB dependency."""
    global _database_pool_module
    if not enabled():
        return False
    with _database_pool_lifecycle_lock:
        from . import db
        db.enable_database_pool()
        _database_pool_module = db
    return True


def close_database_pool():
    """Close only a pool explicitly started here, without importing optional DB code."""
    global _database_pool_module
    with _database_pool_lifecycle_lock:
        module = _database_pool_module
        _database_pool_module = None
        if module is not None:
            module.close_database_pool()


def database_dsn(explicit=None):
    """Require the same database endpoint as the API; never create a database."""
    database = os.getenv('DB_NAME')
    if not database:
        raise ValueError('DB_NAME is required for the ExamForge RAG database')
    config = {'dbname': database, 'host': os.getenv('DB_HOST', 'localhost'), 'port': os.getenv('DB_PORT', '5432'), 'user': os.getenv('DB_USER', ''), 'password': os.getenv('DB_PASSWORD', '')}
    def quote(v):
        return "'" + str(v).replace('\\', '\\\\').replace("'", "\\'") + "'"
    value = explicit or os.getenv('RAG_DATABASE_URL')
    if value:
        if '://' in value:
            u = urlparse(value)
            if u.scheme not in ('postgres', 'postgresql') or u.query:
                raise ValueError('Use a PostgreSQL DSN without endpoint overrides')
            given = {'dbname': unquote(u.path.lstrip('/')), 'host': u.hostname or 'localhost', 'port': str(u.port or 5432), 'user': unquote(u.username or '')}
        else:
            given = dict(token.split('=', 1) for token in shlex.split(value))
            if set(given) - {'dbname','host','port','user','password','sslmode','connect_timeout','application_name'}:
                raise ValueError('Unsupported DSN endpoint options')
        for k in ('dbname','host','port'):
            if str(given.get(k, config[k])) != str(config[k]):
                raise ValueError('RAG DSN must use the same ExamForge database endpoint')
        if '://' not in value:
            return ' '.join(k+'='+quote(v) for k,v in {**config, **given}.items())
        return value
    return ' '.join(k+'='+quote(v) for k,v in config.items())

def searcher_config():
    config = {'model_name': os.getenv('RAG_MODEL', DEFAULT_MODEL), 'device': os.getenv('RAG_DEVICE', 'cpu'), 'bm25_index': Path(os.getenv('RAG_BM25_INDEX', os.getenv('RAG_BM25_INDEX_DIR', str(ROOT / '.runtime/rag/indexes/bm25s')))), 'formula_rewrite': enabled('RAG_FORMULA_REWRITE'), 'method_rewrite': enabled('RAG_METHOD_REWRITE'), 'rerank': enabled('RAG_RERANK')}
    config.update({
        'max_seq_length': int(os.getenv('RAG_MAX_SEQ_LENGTH', str(DEFAULT_MAX_SEQ_LENGTH))),
        'query_batch_size': int(os.getenv('RAG_QUERY_BATCH_SIZE', str(DEFAULT_QUERY_BATCH_SIZE))),
        'model_revision': os.getenv('RAG_MODEL_REVISION') or None,
        'model_cache': Path(os.getenv('RAG_MODEL_CACHE', str(DEFAULT_MODEL_CACHE))),
        'local_files_only': True,
        'formula_rewrite_model': os.getenv('RAG_REWRITE_MODEL','qwen3-4b'),
        'formula_rewrite_app_name': os.getenv('RAG_REWRITE_APP','exam-rag-qwen3-rewrite'),
        'formula_rewrite_class_name': os.getenv('RAG_REWRITE_CLASS') or None,
        'rerank_model': os.getenv('RAG_RERANK_MODEL','qwen3-reranker-4b'),
        'rerank_app_name': os.getenv('RAG_RERANK_APP','exam-rag-qwen3-rerank'),
        'rerank_class_name': os.getenv('RAG_RERANK_CLASS') or None,
        'rerank_query_mode': os.getenv('RAG_RERANK_QUERY_MODE','original'),
        'top_k': int(os.getenv('RAG_TOP_K','5')),
        'candidate_k': int(os.getenv('RAG_CANDIDATE_K','10')),
        'rrf_k': int(os.getenv('RAG_RRF_K','20')),
        'rerank_k': int(os.getenv('RAG_RERANK_K','10')),
    })
    return config


def get_searcher():
    global _searcher, _searcher_key
    dsn = database_dsn()
    config = searcher_config()
    profile = embedding_profile(config['model_name'], revision=config['model_revision'], max_seq_length=config['max_seq_length'])
    readiness = verify_readiness(dsn, config['bm25_index'], config['model_name'], profile=profile)
    snapshot_identity = hashlib.sha256(json.dumps(_model_snapshot(config),sort_keys=True).encode('utf-8')).hexdigest()
    index_identity = hashlib.sha256((config['bm25_index'] / 'manifest.json').read_bytes()).hexdigest()
    key = (dsn, tuple((k,str(v)) for k,v in config.items()), readiness['corpus_version'], readiness['curriculum_sha256'], snapshot_identity,index_identity)
    if _searcher is None or _searcher_key != key:
        from .search import HybridSearcher
        candidate = HybridSearcher(dsn, **config)
        from .corpus_contract import corpus_manifest
        loaded = corpus_manifest(candidate.bm25_index.documents)
        if loaded['corpus_version'] != readiness['corpus_version']:
            raise RuntimeError('Loaded BM25 corpus differs from published manifest')
        _searcher = candidate
        _searcher_key = key
    return _searcher

def verify_readiness(dsn, index_dir, model_id, *, profile=None):
    from .db import PgVectorStore
    from .corpus_contract import verify_manifest
    manifest = json.loads((index_dir / 'manifest.json').read_text(encoding='utf-8'))
    documents = [json.loads(line) for line in (index_dir / 'documents.jsonl').read_text(encoding='utf-8').splitlines() if line.strip()]
    rows, books = PgVectorStore(dsn).read_corpus()
    if profile is None:
        profile = embedding_profile(model_id, revision=os.getenv('RAG_MODEL_REVISION') or None, max_seq_length=int(os.getenv('RAG_MAX_SEQ_LENGTH', str(DEFAULT_MAX_SEQ_LENGTH))))
    return verify_manifest(documents,manifest,rows,books,model_id,embedding_profile=profile)



def _model_snapshot(config):
    """Identify cached files without importing an ML runtime or opening weights."""
    model_name = config['model_name']
    cache = config['model_cache']
    revision = config['model_revision']
    path = Path(model_name)
    if not path.is_dir():
        repository = cache / ('models--' + model_name.replace('/', '--'))
        reference = repository / 'refs' / (revision or 'main')
        commit = reference.read_text(encoding='utf-8').strip() if reference.is_file() else revision
        path = repository / 'snapshots' / str(commit)
    if not path.is_dir():
        return {'identity':None, 'cacheable':False}
    files = []
    for file in sorted(path.rglob('*')):
        if file.is_file():
            stat = file.stat()
            # Resolved blob path + filesystem identity captures cache replacement
            # without loading weights; JSON/config files also bind content.
            record = [file.relative_to(path).as_posix(),str(file.resolve()),stat.st_size,stat.st_mtime_ns,stat.st_ctime_ns]
            if file.suffix in ('.json','.txt') and stat.st_size <= 1024*1024:
                record.append(hashlib.sha256(file.read_bytes()).hexdigest())
            files.append(record)
    weights = any(str(file[0]).endswith(('.safetensors','.bin','.pt','.onnx')) for file in files)
    return {'identity':files, 'cacheable':bool(files) and weights}


def pipeline_state():
    """Read-only pipeline identity; no embedding/rewrite/rerank model loads."""
    from .import_adapter import QUERY_HASH_POLICY
    config = searcher_config()
    profile = embedding_profile(config['model_name'],revision=config['model_revision'],max_seq_length=config['max_seq_length'])
    readiness = verify_readiness(database_dsn(),config['bm25_index'],config['model_name'],profile=profile)
    manifest_bytes = (config['bm25_index'] / 'manifest.json').read_bytes()
    snapshot = _model_snapshot(config)
    policy_files = ('search.py','service.py','import_adapter.py','embedding.py','rerank.py','rerank_query.py','rewrite.py','runtime.py','curriculum.py','corpus_contract.py','rewrite_modal.py','rerank_modal.py')
    source_policy = {name:hashlib.sha256((Path(__file__).parent/name).read_bytes()).hexdigest() for name in policy_files}
    material = {'corpus_version':readiness['corpus_version'], 'curriculum_sha256':readiness['curriculum_sha256'], 'index_manifest_sha256':hashlib.sha256(manifest_bytes).hexdigest(), 'embedding_profile':profile, 'model_snapshot':snapshot['identity'], 'settings':{key:str(value) for key,value in config.items()}, 'modal_warmup':enabled('RAG_MODAL_WARMUP'), 'query_hash_policy':QUERY_HASH_POLICY, 'label_policy':'canonical-evidence-v1', 'source_policy':source_policy}
    fingerprint = hashlib.sha256(json.dumps(material,sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest()
    return {'fingerprint':fingerprint,'cacheable':snapshot['cacheable']}

@contextmanager
def job_scope(subject, grade):
    with BATCH_LOCK:
        searcher = get_searcher()
        try:
            searcher.subject = subject; searcher.grade = grade; searcher.book_id = None
            searcher._prepared_rewrites.clear()
            yield searcher
            try:
                post = verify_readiness(database_dsn(), searcher.bm25_index.index_dir, searcher.model_name, profile=getattr(searcher, 'embedding_profile', None))
                if post['corpus_version'] != searcher._corpus_version:
                    raise CorpusChangedError('RAG corpus changed during the import job')
            except Exception as error:
                raise CorpusChangedError('RAG corpus could not be verified unchanged after the import job') from error
        finally:
            for release in ([getattr(searcher,'release_rewrite_model',None)] if getattr(searcher,'formula_rewrite_enabled',False) or getattr(searcher,'method_rewrite_enabled',False) else []) + ([getattr(getattr(searcher,'rerank_backend',None),'release',None)] if getattr(searcher,'rerank_enabled',False) else []):
                if callable(release):
                    try:
                        release()
                    except Exception:
                        logging.getLogger(__name__).warning('RAG remote worker cleanup failed')
            searcher.subject = None; searcher.grade = None; searcher.book_id = None
            searcher._prepared_rewrites.clear()
