"""An EMPTY generated wireframe must be a retry-able failure, never a success.

A doc with zero components is structurally legal, so before this rule it
passed validation, skipped the model retry, and handed the user a silently
blank canvas (observed live 2026-07-06: the "list-to-detail drill-down"
brief returned zero sections). _compile_and_validate now rejects it with a
retry-able error so generate_wireframe_from_prose's retry fires, and the
worst case is an explicit 502 instead of a blank page.
"""

from src.conjure.wireframe_gen import _compile_and_validate


def _no_catalog(connection_id, qualified_table):
    return None


def test_empty_intent_is_retryable_failure():
    wf, err, result = _compile_and_validate(
        {'sections': [], 'modals': []}, set(), _no_catalog)
    assert wf is None
    assert 'no components' in err


def test_sections_without_components_are_retryable_failure():
    wf, err, result = _compile_and_validate(
        {'sections': [{'id': 's1', 'rows': []}], 'modals': []}, set(), _no_catalog)
    assert wf is None
    assert 'no components' in err


def test_real_content_still_compiles():
    intent = {'sections': [{'id': 's1', 'rows': [
        {'cells': [{'component': {'id': 't1', 'kind': 'text', 'text': 'Hi'},
                    'rowSpan': 2}]},
    ]}], 'modals': []}
    wf, err, result = _compile_and_validate(intent, set(), _no_catalog)
    assert wf is not None
    assert err is None
