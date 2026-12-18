"""Godown check -> dispatch -> store reply (modules/nmw_sales_report/bill_check.py)."""
from modules.nmw_sales_report import bill_check


def test_store_answers_without_a_problem_are_ok():
    for text in ("OK", "ok no mistake", "received", "Received all, no shortage", "👍", "WB12 nil difference"):
        assert bill_check.classify(text) == "ok", text


def test_store_answers_naming_a_problem_are_shortage():
    for text in ("2 strips short in 26-27D4617", "dolo missing", "1 box less", "not received cough syrup",
                 "damaged bottle", "wrong batch"):
        assert bill_check.classify(text) == "shortage", text


def test_reply_text_ok_and_shortage():
    ok = bill_check.reply_text("NMS", "WB7", [{"bill_no": "A1", "kind": "ok"}], "NMSPM")
    assert ok.startswith("WB7 · NMS reply by NMSPM") and "Received OK" in ok
    short = bill_check.reply_text("NMS", "WB7", [
        {"bill_no": "A1", "kind": "shortage", "note": "Dolo 2 short"},
        {"bill_no": "A2", "kind": "ok"},
    ], "NMSPM")
    assert "A1: Dolo 2 short" in short and "Other 1 bill(s) received OK." in short
    # The reference stays at the start so the godown's app can match it.
    assert short.split()[0] == "WB7"
