import pytest

from bioinsight.core.errors import BioInsightError, ErrorCode, ToolError


@pytest.mark.parametrize(
    ("code", "retryable"),
    [
        (ErrorCode.TIMEOUT, True),
        (ErrorCode.RATE_LIMITED, True),
        (ErrorCode.UPSTREAM_UNAVAILABLE, True),
        (ErrorCode.INVALID_MODEL_OUTPUT, True),
        (ErrorCode.INVALID_ARGUMENT, False),
        (ErrorCode.NOT_FOUND, False),
        (ErrorCode.AMBIGUOUS_ENTITY, False),
        (ErrorCode.PERMISSION_DENIED, False),
        (ErrorCode.LLM_INSUFFICIENT_BALANCE, False),
        (ErrorCode.MAX_STEPS_EXCEEDED, False),
    ],
)
def test_error_code_retryability(code: ErrorCode, retryable: bool) -> None:
    assert code.retryable is retryable


def test_bioinsight_error_preserves_structured_error_data() -> None:
    error = BioInsightError(
        ErrorCode.NOT_FOUND,
        "No matching gene was found",
        details={"gene_symbol": "NOT_A_GENE"},
    )

    assert error.code is ErrorCode.NOT_FOUND
    assert error.retryable is False
    assert str(error) == "No matching gene was found"
    assert error.to_dict() == {
        "code": "NOT_FOUND",
        "message": "No matching gene was found",
        "retryable": False,
        "details": {"gene_symbol": "NOT_A_GENE"},
    }


def test_tool_error_includes_tool_name() -> None:
    error = ToolError(
        ErrorCode.TIMEOUT,
        "PubMed request timed out",
        tool_name="search_literature",
    )

    assert isinstance(error, BioInsightError)
    assert error.code is ErrorCode.TIMEOUT
    assert error.retryable is True
    assert error.tool_name == "search_literature"
    assert error.to_dict()["tool_name"] == "search_literature"
