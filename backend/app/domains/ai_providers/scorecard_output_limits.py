"""Generation limits for the typed Technical scorecard protocol."""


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
