import hashlib
import math
from array import array
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from resumematch.models import EmbeddingCache
from resumematch.services.embeddings.base import EmbeddingEncoder, EmbeddingUnavailable


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if len(left) != len(right) or not left:
        return 0.0
    denominator = math.sqrt(sum(x * x for x in left)) * math.sqrt(sum(x * x for x in right))
    return sum(x * y for x, y in zip(left, right, strict=True)) / denominator if denominator else 0.0


class EmbeddingService:
    def __init__(self, session: Session, encoder: EmbeddingEncoder) -> None:
        self.session = session
        self.encoder = encoder

    def embed(self, organization_id: UUID, texts: list[str]) -> list[list[float]]:
        hashes = [hashlib.sha256(text.encode("utf-8")).hexdigest() for text in texts]
        rows = list(self.session.scalars(select(EmbeddingCache).where(
            EmbeddingCache.organization_id == organization_id,
            EmbeddingCache.model_name == self.encoder.model_name,
            EmbeddingCache.model_version == self.encoder.model_version,
            EmbeddingCache.content_hash.in_(hashes),
        ))) if hashes else []
        cached: dict[str, list[float]] = {}
        for row in rows:
            vector = array("f")
            vector.frombytes(row.vector_bytes)
            values = list(vector)
            if len(values) != row.dimension or not values or not all(math.isfinite(x) for x in values):
                self.session.delete(row)
                continue
            cached[row.content_hash] = values
        missing_hashes = []
        missing_texts = []
        for digest, text in zip(hashes, texts, strict=True):
            if digest not in cached and digest not in missing_hashes:
                missing_hashes.append(digest)
                missing_texts.append(text)
        if missing_texts:
            vectors = self.encoder.encode(missing_texts)
            if len(vectors) != len(missing_texts):
                raise EmbeddingUnavailable("EMBEDDING_INVALID_BATCH")
            for digest, vector in zip(missing_hashes, vectors, strict=True):
                if not vector or not all(math.isfinite(value) for value in vector):
                    raise EmbeddingUnavailable("EMBEDDING_INVALID_VECTOR")
                cached[digest] = vector
                self.session.execute(insert(EmbeddingCache).values(
                    organization_id=organization_id,
                    content_hash=digest,
                    model_name=self.encoder.model_name,
                    model_version=self.encoder.model_version,
                    dimension=len(vector),
                    vector_bytes=array("f", vector).tobytes(),
                ).on_conflict_do_nothing(constraint="uq_embedding_cache_key"))
            self.session.flush()
        return [cached[digest] for digest in hashes]
