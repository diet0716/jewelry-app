"""중량 g ↔ 돈 (1돈 = 3.75g), 소수 셋째 자리 표시."""
import pytest

from app.core import pricing as P


def test_format_three_decimals():
    assert P.fmt_weight(3750) == "3.750" and P.fmt_weight(0) == "0.000" and P.fmt_weight(11250) == "11.250"
    assert P.fmt_don(3750) == "1.000" and P.fmt_don(10000) == "2.667" and P.fmt_don(0) == "0.000"


def test_parse_don():
    assert P.parse_weight_don("1") == 3750
    assert P.parse_weight_don("0.5") == 1875
    assert P.parse_weight_don("1.234") == 4628          # 4.6275g → 4.628g (반올림)
    assert P.parse_weight_don("") == 0
    for bad in ("abc", "-1", "1.0001"):
        with pytest.raises(ValueError):
            P.parse_weight_don(bad)


def test_round_trip_every_don_value():
    """0.000 ~ 100.000돈을 0.001돈 간격으로 모두 입력해 봐도, 저장 후 다시 보이는 돈 값이 입력과 같다."""
    for n in range(0, 100_001):
        text = f"{n / 1000:.3f}"
        assert P.fmt_don(P.parse_weight_don(text)) == text
