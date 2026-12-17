from decimal import Decimal, localcontext

import pytest

from src.financial.taxonomy import MetricKind
from src.financial.value_parser import parse_financial_cell, parse_financial_value
from src.ingestion.table_extractor import FinancialCell, ValueEligibility


@pytest.mark.parametrize(("raw", "expected", "scale", "method", "sign"), [
    ("27", "27", 0, "plain", "unsigned"),
    ("  37.4700 \n", "37.4700", 4, "plain", "unsigned"),
    ("1,234,567.80", "1234567.80", 2, "western_grouped", "unsigned"),
    ("12,34,56,789.010", "123456789.010", 3, "indian_grouped", "unsigned"),
    ("(1,23,456.00)", "-123456.00", 2, "indian_grouped", "parentheses"),
    ("-33.12", "-33.12", 2, "plain", "explicit_minus"),
    ("−1,234.00", "-1234.00", 2, "western_grouped", "explicit_minus"),
    ("﹣45.20", "-45.20", 2, "plain", "explicit_minus"),
    ("－5", "-5", 0, "plain", "explicit_minus"),
    ("+4.20", "4.20", 2, "plain", "explicit_plus"),
])
def test_number_formats(raw, expected, scale, method, sign):
    result = parse_financial_value(raw, "reported")
    assert result.status == "parsed"
    assert result.amount.as_tuple() == Decimal(expected).as_tuple()
    assert (result.reported_scale, result.method, result.sign_notation) == (scale, method, sign)
    assert result.raw_text == raw and result.extraction_status == "reported"


def test_long_amount_is_exact_even_under_low_decimal_context_precision():
    token = "(12345678901234567890.00000000000001200)"
    with localcontext() as ctx:
        ctx.prec = 3
        result = parse_financial_value(token, "reported")
    assert result.amount.as_tuple() == Decimal("-12345678901234567890.00000000000001200").as_tuple()
    assert result.reported_scale == 17


@pytest.mark.parametrize(("text", "source", "expected"), [
    ("0.00", "zero", "parsed"),
    ("(0.000)", "zero", "parsed"),
    ("  —  ", "dash", "dash"),
    ("–", "dash", "dash"),
    ("−", "dash", "dash"),
    ("-", "dash", "dash"),
    (None, "empty", "empty"),
    (" \t ", "empty", "empty"),
    ("1.00", "ambiguous", "withheld"),
    ("1.00", "failed", "withheld"),
])
def test_zero_missing_and_extraction_failure_remain_distinct(text, source, expected):
    result = parse_financial_value(text, source)
    assert result.status == expected and result.extraction_status == source
    if expected == "parsed":
        assert result.amount.is_zero() and result.reported_scale == len(text.rstrip(")").split(".")[1])
    else:
        assert result.amount is None and result.reported_scale is None
    if expected == "withheld":
        assert result.review_reasons == (f"source_extraction_{source}",)


@pytest.mark.parametrize(("token", "reason"), [
    ("12,34", "invalid_digit_grouping_or_decimal_separator"),
    ("1,23,456,789", "invalid_digit_grouping_or_decimal_separator"),
    ("1234,567", "invalid_digit_grouping_or_decimal_separator"),
    ("3,,132", "invalid_digit_grouping_or_decimal_separator"),
    ("1.234,56", "invalid_decimal_fraction"),
    ("1.234.567", "multiple_decimal_points"),
    ("(-100)", "conflicting_signs"),
    ("−-100", "conflicting_signs"),
    ("(1234", "unbalanced_parentheses"),
    ("1234)", "unbalanced_or_nested_parentheses"),
    ("(100)%", "unbalanced_parentheses"),
    ("NaN", "nonfinite_value"),
    ("Infinity", "nonfinite_value"),
    ("-∞", "nonfinite_value"),
    ("₹100.50", "invalid_numeric_token"),
    ("23 [1]", "invalid_numeric_token"),
    ("sales", "invalid_numeric_token"),
    ("1e6", "invalid_numeric_token"),
    ("1 200", "invalid_numeric_token"),
    ("1.", "invalid_decimal_fraction"),
    (".5", "invalid_numeric_token"),
    ("10%%", "unsupported_unit_marker_placement"),
])
def test_invalid_financial_text_is_rejected(token, reason):
    result = parse_financial_value(token, "reported", metric_kind=MetricKind.PERCENTAGE)
    assert result.status == "invalid" and result.amount is None
    assert result.review_reasons == (reason,)
    assert result.raw_text == token


@pytest.mark.parametrize(("raw", "source", "reason"), [
    ("10.00", "zero", "extraction_zero_mismatch"),
    (None, "dash", "extraction_status_text_mismatch"),
    ("10.00", "empty", "extraction_status_text_mismatch"),
    ("—", "reported", "extraction_status_text_mismatch"),
])
def test_extraction_status_mismatches_are_preserved(raw, source, reason):
    result = parse_financial_value(raw, source)
    assert result.status == "invalid" and result.extraction_status == source
    assert result.review_reasons == (reason,)


@pytest.mark.parametrize("kind", list(MetricKind))
def test_bare_value_does_not_infer_units_or_apply_metric_scale(kind):
    result = parse_financial_value("12.50", "reported", metric_kind=kind)
    assert result.amount.as_tuple() == Decimal("12.50").as_tuple()
    assert result.unit_marker is None and result.metric_kind is kind


def test_percent_marker_needs_explicit_context_and_does_not_become_fraction():
    result = parse_financial_value("(12.50 %)", "reported", metric_kind=MetricKind.PERCENTAGE)
    assert result.amount.as_tuple() == Decimal("-12.50").as_tuple()
    assert result.unit_marker == "%" and result.reported_scale == 2
    for context in (None, MetricKind.PER_SHARE, MetricKind.MONETARY, MetricKind.RATIO):
        blocked = parse_financial_value("12.50%", "reported", metric_kind=context)
        assert blocked.status == "withheld" and blocked.amount is None and blocked.unit_marker == "%"
        assert blocked.review_reasons == ("percentage_metric_context_required",)


def test_diagnostic_parsing_preserves_original_cell_and_withheld_decision():
    got = ValueEligibility(False, ("unresolved_column_identity",), ("unknown_reporting_scope",))
    cell = FinancialCell("value_2", " 2,345.60 ", (1.0, 2.0, 3.0, 4.0), "reported", got)
    first = parse_financial_cell(cell)
    assert first == parse_financial_cell(cell)
    assert first.amount == Decimal("2345.60") and first.status == "parsed"
    assert first.ingestion_eligible is False and first.source_eligibility is got
    assert cell.raw_text == first.raw_text == " 2,345.60 " and cell.status == first.extraction_status
    assert cell.bbox == (1.0, 2.0, 3.0, 4.0)
    assert parse_financial_value("2.5", "reported").ingestion_eligible is None
    approved_source = ValueEligibility(True, (), ("unresolved_currency_or_units",))
    attached = parse_financial_cell(FinancialCell("value_1", "2.5", None, "reported", approved_source))
    assert attached.ingestion_eligible is True and attached.source_eligibility is approved_source
