from threading import Lock

from resumematch.core.config import Settings
from resumematch.services.embeddings.base import EmbeddingUnavailable


class LocalBGEM3Encoder:
    """Lazy process singleton; local-only by default so workers never download implicitly."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.model_name = settings.embedding_model_name
        self.model_version = settings.embedding_model_version
        self._model = None
        self._model_lock = Lock()

    def _load(self):
        if self._model is not None:
            return self._model
        with self._model_lock:
            if self._model is not None:
                return self._model
            try:
                from sentence_transformers import SentenceTransformer
                source = str(self.settings.embedding_model_path or self.model_name)
                self._model = SentenceTransformer(
                    source,
                    local_files_only=self.settings.embedding_local_files_only,
                )
            except Exception as exc:
                raise EmbeddingUnavailable("BGE_M3_LOAD_FAILED") from exc
        return self._model

    def encode(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []
        try:
            values = self._load().encode(
                texts,
                batch_size=self.settings.embedding_batch_size,
                normalize_embeddings=True,
                show_progress_bar=False,
            )
            return [row.tolist() for row in values]
        except EmbeddingUnavailable:
            raise
        except Exception as exc:
            raise EmbeddingUnavailable("BGE_M3_ENCODE_FAILED") from exc


_encoder: LocalBGEM3Encoder | None = None
_encoder_lock = Lock()


def get_bge_m3_encoder(settings: Settings) -> LocalBGEM3Encoder:
    global _encoder
    if _encoder is None:
        with _encoder_lock:
            if _encoder is None:
                _encoder = LocalBGEM3Encoder(settings)
    return _encoder
