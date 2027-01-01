"""Overstats offline review contract. No model provider or statistics service is required."""
from .analysis import TOPICS, ReviewJob, check_answer, prepare, run_review
from .schema import METRICS, validate_packet
from .tactical import fact, read_packet

__all__ = [
    "METRICS", "TOPICS", "ReviewJob", "check_answer", "fact", "prepare",
    "read_packet", "run_review", "validate_packet",
]
