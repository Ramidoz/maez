"""The planner must distinguish no attempt from an empty or unavailable search."""
from types import SimpleNamespace
from unittest.mock import patch

import pytest

from core.search.searxng_client import FakeSearchBackend
from skills import web_search


@pytest.mark.parametrize("outcome", ["zero_results", "zero_results_unconfirmed", "unavailable"])
def test_deliberate_search_preserves_empty_and_unavailable_outcomes(outcome):
    from core.actions.action_engine import ActionEngine

    def respond(query, max_results):
        result = FakeSearchBackend(results=[]).search_detailed(query, max_results)
        return dict(result, backend="searxng", outcome=outcome)

    with (
        patch.object(web_search, "_cache", {}),
        patch.object(web_search, "sense_enabled", return_value=True),
        patch.object(web_search, "_sense_backend", return_value=SimpleNamespace(search_detailed=respond)),
    ):
        output = ActionEngine._do_web_search(None, "Linux CPU time")
    assert output.search_receipt["outcome"] == outcome
    assert output.public_status == (outcome, False, 0)
    assert f"outcome={outcome}" in output
    assert "Real search results above" not in output
