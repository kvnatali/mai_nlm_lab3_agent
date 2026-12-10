"""Локальный RAG: оффлайн-поиск по справочнику компонентов и эталонным формам."""

from .index import Bm25Index, Fragment, get_index, load_corpus, reset_index, search_docs

__all__ = [
    "Bm25Index",
    "Fragment",
    "get_index",
    "load_corpus",
    "reset_index",
    "search_docs",
]
