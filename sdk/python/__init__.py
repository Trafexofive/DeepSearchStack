"""DeepSearchStack Python SDK."""

from .deepsearch import (
    AsyncDeepSearchClient,
    CrawlResult,
    DeepSearchClient,
    EmbedResult,
    ModelInfo,
    RenderResult,
    SearchHit,
    SearchResult,
    SynthesizedChunk,
    WarehouseHit,
    validate_citations,
)

__version__ = "0.1.0"
__license__ = "MIT"

__all__ = [
    "AsyncDeepSearchClient",
    "CrawlResult",
    "DeepSearchClient",
    "EmbedResult",
    "ModelInfo",
    "RenderResult",
    "SearchHit",
    "SearchResult",
    "SynthesizedChunk",
    "WarehouseHit",
    "validate_citations",
]
