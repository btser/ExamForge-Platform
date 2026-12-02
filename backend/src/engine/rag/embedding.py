"""Shared local-first embedding policy for query and textbook encoders.

Qwen usage follows https://huggingface.co/Qwen/Qwen3-Embedding-0.6B:
queries receive a task instruction; retrieval documents receive no instruction.
This module imports ML dependencies only when loading or encoding a model.
"""
from __future__ import annotations

import hashlib
import os
from pathlib import Path
from typing import Any, Callable, Sequence

DEFAULT_MODEL = 'Qwen/Qwen3-Embedding-0.6B'
VECTOR_DIMENSIONS = 1024
DEFAULT_MODEL_CACHE = Path(__file__).resolve().parents[4] / '.runtime' / 'rag' / 'models'
DEFAULT_MAX_SEQ_LENGTH = 2048
DEFAULT_QUERY_BATCH_SIZE = 1
DEFAULT_DOCUMENT_BATCH_SIZE = 2
QUERY_INSTRUCTION = (
    'Given an exam question, retrieve relevant textbook passages that identify '
    'its curriculum topic.'
)
QUERY_PROMPT = f'Instruct: {QUERY_INSTRUCTION}\nQuery: '


def _qwen_model(model_name: str) -> bool:
    if not isinstance(model_name, str) or not model_name.strip():
        raise ValueError('model_name must be a nonempty string')
    return model_name.rstrip('/').rsplit('/', 1)[-1].casefold().startswith('qwen3-embedding-')


def _positive_integer(value: int, name: str) -> int:
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValueError(f'{name} must be a positive integer')
    return value


def embedding_profile(model_name=DEFAULT_MODEL, *, revision=None,
                      max_seq_length=DEFAULT_MAX_SEQ_LENGTH) -> dict[str, Any]:
    """Describe reproducible encoding policy without loading model weights."""
    _positive_integer(max_seq_length, 'max_seq_length')
    query_prompt = QUERY_PROMPT if _qwen_model(model_name) else ''
    return {
        'model_id': model_name,
        'revision': revision,
        'dimensions': VECTOR_DIMENSIONS,
        'max_seq_length': max_seq_length,
        'normalize_embeddings': True,
        'query_prompt_policy': 'exam-curriculum-v1' if query_prompt else 'plain-v1',
        'query_prompt_sha256': hashlib.sha256(query_prompt.encode('utf-8')).hexdigest(),
        'document_prompt_policy': 'plain-v1',
    }


def load_embedding_model(model_name=DEFAULT_MODEL, *, device='cpu',
                         max_seq_length=DEFAULT_MAX_SEQ_LENGTH,
                         local_files_only=True, revision=None, cache_folder=None,
                         model_factory: Callable[..., Any] | None = None):
    """Load cached weights by default, using ordinary CPU-compatible attention.

    A caller may explicitly allow downloads by setting local_files_only=False.
    Provisioning is separate from API runtime initialization.
    """
    _positive_integer(max_seq_length, 'max_seq_length')
    if model_factory is None:
        from sentence_transformers import SentenceTransformer
        model_factory = SentenceTransformer
    kwargs = {'device': device or 'cpu', 'local_files_only': local_files_only,
              'trust_remote_code': False,
              'cache_folder': str(cache_folder or os.getenv('RAG_MODEL_CACHE', str(DEFAULT_MODEL_CACHE)))}
    if revision:
        kwargs['revision'] = revision
    if _qwen_model(model_name):
        kwargs['tokenizer_kwargs'] = {'padding_side': 'left'}
    model = model_factory(model_name, **kwargs)
    model.max_seq_length = max_seq_length
    return model


def _encode(model, texts: Sequence[str], *, prompt, batch_size, show_progress_bar):
    _positive_integer(batch_size, 'batch_size')
    if isinstance(texts, str):
        texts = [texts]
    else:
        texts = list(texts)
    if any(not isinstance(text, str) for text in texts):
        raise ValueError('Embedding input must contain only strings')
    if not texts:
        import numpy as np
        return np.empty((0, VECTOR_DIMENSIONS), dtype=np.float32)
    vectors = model.encode(
        texts, prompt=prompt, batch_size=batch_size, normalize_embeddings=True,
        convert_to_numpy=True, show_progress_bar=show_progress_bar,
    )
    if getattr(vectors, 'shape', None) != (len(texts), VECTOR_DIMENSIONS):
        raise ValueError(f'Expected ({len(texts)}, {VECTOR_DIMENSIONS}) embedding vectors; '
                         f'got {getattr(vectors, "shape", None)}')
    return vectors


def encode_queries(model, texts, *, model_name=DEFAULT_MODEL,
                   batch_size=DEFAULT_QUERY_BATCH_SIZE, show_progress_bar=False):
    """Apply the curriculum retrieval instruction only for Qwen3 embeddings."""
    return _encode(model, texts, prompt=QUERY_PROMPT if _qwen_model(model_name) else '',
                   batch_size=batch_size, show_progress_bar=show_progress_bar)


def encode_documents(model, texts, *, model_name=DEFAULT_MODEL,
                     batch_size=DEFAULT_DOCUMENT_BATCH_SIZE, show_progress_bar=False):
    """Encode plain textbook text, suppressing model-level default prompts."""
    return _encode(model, texts, prompt='', batch_size=batch_size,
                   show_progress_bar=show_progress_bar)
