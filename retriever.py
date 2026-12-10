from functools import lru_cache
from pathlib import Path

import chromadb
from sentence_transformers import SentenceTransformer

ROOT = Path(__file__).parent
DB_PATH = ROOT / "chroma_db"
COLLECTION = "discord_docs"
EMBED_MODEL = "BAAI/bge-small-en-v1.5"
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


@lru_cache(maxsize=1)
def get_model() -> SentenceTransformer:
    return SentenceTransformer(EMBED_MODEL)


def embed_passages(texts: list[str]) -> list[list[float]]:
    return get_model().encode(texts, normalize_embeddings=True, batch_size=32).tolist()


def embed_query(query: str) -> list[float]:
    return get_model().encode(QUERY_PREFIX + query, normalize_embeddings=True).tolist()


@lru_cache(maxsize=1)
def get_collection():
    client = chromadb.PersistentClient(path=str(DB_PATH))
    return client.get_collection(COLLECTION)


def search(query: str, k: int = 5) -> list[dict]:
    result = get_collection().query(
        query_embeddings=[embed_query(query)],
        n_results=k,
        include=["documents", "metadatas", "distances"],
    )
    hits = []
    for doc, meta, dist in zip(result["documents"][0], result["metadatas"][0], result["distances"][0]):
        hits.append({
            "source": meta["source"],
            "title": meta["title"],
            "header_path": meta["header_path"],
            "url": meta["url"],
            "score": round(1 - dist, 4),
            "text": doc,
        })
    return hits
