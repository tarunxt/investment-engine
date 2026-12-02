"""Generation limits for typed scorecard protocols."""

from .base import is_rebalance_records_prompt


REBALANCE_LEAN_MARKER = "[REBALANCE_LEAN_V1]"
REBALANCE_LEAN_OUTPUT_TOKENS = 2048
REBALANCE_LEAN_TIMEOUT_SECONDS = 40


def lean_rebalance_prompt(prompt: str) -> bool:
    prefix = (prompt or "").split("\n", 4)
    return is_rebalance_records_prompt(prompt) and len(prefix) == 5 and prefix[3] == REBALANCE_LEAN_MARKER


def technical_record_output_limit(prompt: str) -> int | None:
    prefix = (prompt or "").split("\n", 4)
    if (
        len(prefix) >= 4
        and prefix[0].startswith("[INDEPENDENT_SCORECARD:")
        and prefix[1] == "[TECHNICAL_V3]"
        and prefix[2] in ("[TECHNICAL_RECORDS_V1:commentary]", "[TECHNICAL_RECORDS_V1:legacy]")
        and prefix[3] == "[STAGE2_SHARED_EVIDENCE_ONLY]"
    ):
        return 1024
    return None
