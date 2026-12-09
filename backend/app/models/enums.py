from enum import StrEnum


class AnalysisJobStatus(StrEnum):
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    SAVED = "SAVED"
    EXPIRING = "EXPIRING"
    EXPIRED = "EXPIRED"


class GoodsCategory(StrEnum):
    KEYRING = "KEYRING"
    MAGNET = "MAGNET"
    BADGE = "BADGE"
    PAPER_GOODS = "PAPER_GOODS"
    FIGURE = "FIGURE"
    PLUSH = "PLUSH"
    OMAMORI = "OMAMORI"
    OTHER = "OTHER"


class AICategory(StrEnum):
    KEYRING = "KEYRING"
    MAGNET = "MAGNET"
    BADGE = "BADGE"
    PAPER_GOODS = "PAPER_GOODS"
    FIGURE = "FIGURE"
    PLUSH = "PLUSH"
    OMAMORI = "OMAMORI"
    OTHER = "OTHER"
    NEEDS_REVIEW = "NEEDS_REVIEW"
