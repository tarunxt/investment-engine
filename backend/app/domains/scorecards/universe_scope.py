"""Version the candidate scope without changing already-frozen scorecard inputs."""

FULL_UNIVERSE = "merged-stage1-stage2-v1"


def full_universe(manifest):
    return manifest.get("scorecard_candidate_scope") == FULL_UNIVERSE


def uses_full_universe(body):
    strategy = getattr(body, "strategy", None)
    return (strategy or "og") == "og" and (
        getattr(body, "include_run_parameters", False) or getattr(body, "workflow_screen_batch", False) or
        (strategy == "og" and getattr(body, "use_screeners", False))
    )
