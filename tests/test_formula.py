"""The formula language: text in, values out."""
import pytest

from backend.expr.formula import (SheetError, clock_seconds, compare, expand_range, literal, make_addr, parse_addr, parse_formula, refs,
                                  rule_bool, to_bool, to_num, to_str, valid_addr)
from backend.expr.functions import FUNCS, RETIRED, params, reference, text_kind


def P(s):
    return parse_formula(s, text_kind)


@pytest.fixture
def calc(w):
    return lambda s: w.ev.evaluate(s)


def error(fn, *a):
    with pytest.raises(SheetError) as e:
        fn(*a)
    return e.value.code


@pytest.mark.parametrize("src,want", [
    ("1+2*3", 7), ("(1+2)*3", 9), ("2^3^2", 64), ("-2^2", 4), ("2^-1", 0.5), ("10-3-2", 5), ("100/5/2", 10), ("50%", 0.5), ("200*10%", 20),
    ("5%%", 0.0005), ("--3", 3), ("+3", 3), (".5+1.", 1.5), ("=1+1", 2), ("  1 + 1 ", 2), ("1&2", "12"), ('"a"&"b"="AB"', True), ("1=1", True),
    ("1<>1", False), ("2>=2", True), ("1<2", True), ("1+1=2", True), ("TRUE+1", 2), ("true", True), ("FALSE", False), ('"1,250"+1', 1251),
    ('"say ""hi"""', 'say "hi"'), ("9:20<15:15", True), ("09:20=9:20:00", True), ("2026-12-29>2026-12-28", True), ("1.0&\"\"", "1"), ("0.1+0.2>0.3", True),
])
def test_values(calc, src, want):
    got = calc(src)
    assert got == pytest.approx(want) if isinstance(want, float) else got == want
    assert isinstance(got, bool) == isinstance(want, bool)


@pytest.mark.parametrize("src,code", [
    ("", "#VALUE!"), ("=", "#VALUE!"), ("1+", "#SYNTAX!"), ("(1", "#SYNTAX!"), ("1)", "#SYNTAX!"), ("1 2", "#SYNTAX!"), ("@", "#SYNTAX!"), ('"abc', "#SYNTAX!"),
    ("SUM(1", "#SYNTAX!"), ("SUM(,)", "#SYNTAX!"), ("> 1", "#SYNTAX!"), ("1/0", "#DIV/0!"), ("0^-1", "#NUM!"), ("(-8)^0.5", "#NUM!"), ("10^999", "#NUM!"),
    ("NOPE(1)", "#NAME?"), ("NIFTY>1", "#NAME?"), ("A1+1", "#REF!"), ("SUM(A1:B2)", "#REF!"), ("ABS()", "#VALUE!"), ("ABS(1,2)", "#VALUE!"),
    ('"x"+1', "#VALUE!"), ('IF("x",1)', "#VALUE!"), ("TIME()>=25:00", "#SYNTAX!"), ("LTP(NIFTY", "#SYNTAX!"), ("LTP()", "#VALUE!"), ("LTP(NOSUCH)", "#N/A"),
])
def test_errors(calc, src, code):
    assert error(calc, src) == code


def test_very_deep_nesting_is_an_error_not_a_crash(calc):
    for src in ("(" * 5000 + "1" + ")" * 5000, "-" * 5000 + "1", "ABS(" * 3000 + "1" + ")" * 3000, "+".join(["1"] * 5000)):
        try:
            assert calc(src) == 5000
        except SheetError as e:
            assert e.code == "#SYNTAX!"


# ------------------------------------------------------------------ text without quotes
@pytest.mark.parametrize("bare,quoted", [
    ("LTP(M&M)>1", 'LTP("M&M")>1'), ("LTP(BAJAJ-AUTO)>1", 'LTP("BAJAJ-AUTO")>1'), ("LTP(360ONE)>1", 'LTP("360ONE")>1'), ("LTP(NIFTY 50)>1", 'LTP("NIFTY 50")>1'),
    ("LTP(nifty 26500 ce 2026-12-29)>1", 'LTP("nifty 26500 ce 2026-12-29")>1'), ("LTP(NFO:NIFTY26DECFUT)>1", 'LTP("NFO:NIFTY26DECFUT")>1'),
    ("SMA(NIFTY,1 hour,20)>1", 'SMA("NIFTY","1 hour",20)>1'), ("SMA(NIFTY, 5 ,20)>1", 'SMA("NIFTY","5",20)>1'), ("LTP( NIFTY )", 'LTP("NIFTY")'),
    ("LTP(IF(TRUE,FUT(NIFTY),FUT(NIFTY,1)))>1", 'LTP(IF(TRUE,FUT("NIFTY"),FUT("NIFTY",1)))>1'), ('LTP("NIFTY"&" FUT")>1', 'LTP(("NIFTY"&" FUT"))>1'),
    ("TIME()>=9:20", 'TIME()>="9:20"'), ("TODAY()=2026-12-29", 'TODAY()="2026-12-29"'), ("CROSSUP(LTP(NIFTY),26500,)", 'CROSSUP(LTP("NIFTY"),26500)'),
    ("LTP(MAX)>1", 'LTP("MAX")>1'), ("LTP(A1)>1", 'LTP("A1")>1'), ("CANDLE(NIFTY,1D,high,1)", 'CANDLE("NIFTY","1D","high",1)'),
    ("OPT(NIFTY, ATM(NIFTY), CE)", 'OPT("NIFTY", ATM("NIFTY"), "CE")'), ("TOP(BAJAJ-AUTO)>1", 'TOP("BAJAJ-AUTO")>1'), ("TOP(LEG(1))>1", "TOP( LEG(1) )>1"),
])
def test_the_same_with_and_without_quotes(bare, quoted):
    assert P(bare) == P(quoted)


def test_an_input_for_anything_is_an_instrument_or_a_formula():
    assert P("TOP(M&M)")[2] == [("str", "M&M")]
    assert P("TOP(-LTP(M&M) +  2)")[2] == [("any", ("bin", "+", ("neg", ("call", "LTP", [("str", "M&M")], 0)), ("num", 2.0)), "-LTP(M&M) + 2")]
    assert error(P, "TOP(NIFTY-LTP(TCS))") == "#NAME?" and error(P, "TOP()+") == "#SYNTAX!"


def test_every_function_describes_its_arguments():
    names = [r["name"] for r in reference()]
    assert len(names) == len(set(names)) and set(names) == set(FUNCS) - RETIRED and RETIRED < set(FUNCS) and names[0] == "LTP"
    assert [r["name"] for r in reference() if r["cat"] == "Positions"] == ["AVGPRICE", "PNL", "POS"] and not any(r["cat"] in ("Algo", "Text") for r in reference())
    for r in reference():
        spec = FUNCS[r["name"]]
        need = sum(not p["optional"] for p in r["params"])
        assert need == spec["min"], r["sig"]
        assert spec["max"] == 255 if r["params"] and r["params"][-1]["repeats"] else spec["max"] == len(r["params"]), r["sig"]
        assert r["desc"] and r["cat"]
    assert params("X([symbol], a|b, [n=3], values...)") == [
        {"name": "symbol", "kind": "inst", "choices": [], "optional": True, "default": "", "repeats": False},
        {"name": "a|b", "kind": "choice", "choices": ["a", "b"], "optional": False, "default": "", "repeats": False},
        {"name": "n", "kind": "num", "choices": [], "optional": True, "default": "3", "repeats": False},
        {"name": "values", "kind": "formula", "choices": [], "optional": False, "default": "", "repeats": True}]


# ------------------------------------------------------------------ coercions
def test_coercions():
    assert [to_num(v) for v in (True, None, "", 3) if v != ""] == [1, 0, 3]
    assert error(to_num, "") == "#VALUE!" and error(to_num, [1]) == "#VALUE!"
    assert to_bool("true") and not to_bool(None) and to_bool(2) and error(to_bool, "yes") == "#VALUE!" and error(to_bool, []) == "#VALUE!"
    assert [to_str(v) for v in (None, True, 2.0, 1234567.25, "x")] == ["", "TRUE", "2", "1234567.25", "x"]
    assert to_str(float("inf")) == "inf"
    assert [literal(v) for v in (" ", "true", "1,000", "abc")] == [None, True, 1000, "abc"]


def test_a_rule_is_true_or_false_only():
    assert rule_bool(True) is True and rule_bool(" false ") is False
    for v in (1.0, 0.0, None, "yes"):
        assert error(rule_bool, v) == "#VALUE!"


def test_clock_times():
    assert [clock_seconds(v) for v in ("9:15", "09:15:30", "23:59:59", "24:00", "9:60", "x", 9.15, None)] == [33300, 33330, 86399, None, None, None, None, None]
    assert compare("<", "9:05", "10:00") and compare("=", "09:05", "9:05:00") and not compare("<", "b", "A")
    assert compare("=", None, 0) and compare(">", "10", "9") is False  # two texts compare as text


def test_cell_addresses():
    assert parse_addr("B3") == (1, 2) and make_addr(1, 2) == "B3" and valid_addr("L50") and not valid_addr("M1") and not valid_addr("A51") and not valid_addr("x")
    assert expand_range("B2", "A1") == ["A1", "B1", "A2", "B2"] and error(expand_range, "A1", "Z9") == "#REF!"
    assert refs(P("A1+SUM(B1:B2)*-C3%")) == {"A1", "B1", "B2", "C3"}
    assert error(P, "A1:NIFTY") == "#SYNTAX!"
