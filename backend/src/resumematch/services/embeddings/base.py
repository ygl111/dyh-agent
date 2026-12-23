from typing import Protocol


class EmbeddingUnavailable(RuntimeError):
    def __init__(self, code: str = "EMBEDDING_UNAVAILABLE") -> None:
        super().__init__(code)
        self.code = code


class EmbeddingEncoder(Protocol):
    model_name: str
    model_version: str

    def encode(self, texts: list[str]) -> list[list[float]]: ...
