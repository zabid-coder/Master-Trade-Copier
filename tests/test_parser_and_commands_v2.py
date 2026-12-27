from __future__ import annotations

import time

from trade_copier.commands import parse_management_command
from trade_copier.models import Direction, Entry, EntryType, ManagementAction, NormalizedSignal
from trade_copier.parser import ParseContext, SignalParser
from trade_copier.symbols import SymbolMapper
from trade_copier.validation import SignalValidator


def test_parse_context_received_at_is_not_frozen() -> None:
    first = ParseContext(provider_id="p1")
    time.sleep(0.01)
    second = ParseContext(provider_id="p1")
    assert second.received_at > first.received_at


def test_tp_space_index_and_pip_annotation_do_not_corrupt_prices() -> None:
    raw = """
    🟢 BUY GOLD 3372 / 3375
    🔴 SL: 3365 (-70 pips)
    ✅ TP 1: 3385 (+100 pips)
    ✅ Target 2 - 3395 (+200 pips)
    ✅ TP3: 3410 (+350 pips)
    """
    sig = SignalParser().parse(raw, ParseContext(provider_id="vip"))
    assert sig.symbol == "XAUUSD"
    assert sig.direction == Direction.BUY
    assert sig.entry is not None and sig.entry.low == 3372.0 and sig.entry.high == 3375.0
    assert sig.stop_loss == 3365.0
    assert sig.take_profits == (3385.0, 3395.0, 3410.0)
    assert SignalValidator().validate(sig).valid is True


def test_inline_single_line_signal_and_tp_sorting_for_sell() -> None:
    raw = "SELL EUR/USD 1.0850 to 1.0860 SL 1.0890 TP2 1.0750 TP1 1.0800 TP3 OPEN"
    sig = SignalParser().parse(raw, ParseContext(provider_id="fx"))
    assert sig.symbol == "EURUSD"
    assert sig.direction == Direction.SELL
    assert sig.entry is not None and sig.entry.low == 1.0850 and sig.entry.high == 1.0860
    assert sig.stop_loss == 1.0890
    assert sig.take_profits == (1.0800, 1.0750)
    assert SignalValidator().validate(sig).valid is True


def test_inline_gold_signal_and_slash_symbol_preserved() -> None:
    raw = "GOLD BUY 3374 SL 3365 TP1 3385 TP2 3395"
    sig = SignalParser().parse(raw, ParseContext(provider_id="vip"))
    assert sig.symbol == "XAUUSD"
    assert sig.direction == Direction.BUY
    assert sig.entry is not None and sig.entry.low == 3374.0 and sig.entry.high == 3374.0
    assert sig.stop_loss == 3365.0
    assert sig.take_profits == (3385.0, 3395.0)
    assert SignalValidator().validate(sig).valid is True

    xau_slash = SignalParser().parse(
        "BUY XAU/USD 3372/3375\nSL 3365\nTP 3390",
        ParseContext(provider_id="vip"),
    )
    assert xau_slash.symbol == "XAUUSD"
    assert xau_slash.entry is not None and xau_slash.entry.low == 3372.0 and xau_slash.entry.high == 3375.0


def test_buy_now_and_sell_market_anchor_to_live_price() -> None:
    raw = "⚡ XAUUSD BUY NOW\nSL 3365\nTP1 3385\nTP2 3398"
    sig = SignalParser().parse(raw, ParseContext(provider_id="vip"), live_price=3374.0)
    assert sig.entry is not None
    assert sig.entry.type == EntryType.MARKET
    assert sig.entry.low == 3374.0
    assert SignalValidator().validate(sig).valid is True

    sell_mkt = SignalParser().parse(
        "SELL MARKET GBP/USD\nSL 1.2750\nTP1 1.2650",
        ParseContext(provider_id="fx"),
        live_price=1.2700,
    )
    assert sell_mkt.symbol == "GBPUSD"
    assert sell_mkt.direction == Direction.SELL
    assert sell_mkt.entry is not None
    assert sell_mkt.entry.type == EntryType.MARKET
    assert sell_mkt.entry.low == 1.2700
    assert SignalValidator().validate(sell_mkt).valid is True

    # Without live_price, BUY NOW should remain entry=None
    no_live = SignalParser().parse(raw, ParseContext(provider_id="vip"))
    assert no_live.entry is None


def test_relative_pip_only_lines_yield_no_absolute_price() -> None:
    raw = "BUY GOLD 3374\nSL 50 pips\nTP 100 pips"
    sig = SignalParser().parse(raw, ParseContext(provider_id="vip"))
    assert sig.entry is not None and sig.entry.low == 3374.0
    assert sig.stop_loss is None
    assert sig.take_profits == ()


def test_multi_symbol_entry_hint_and_pending_labels() -> None:
    raw = "NASDAQ 21500 - 21550\nBUY LIMIT\nSL 21400\nTP1 21700\nTP2 21900"
    sig = SignalParser().parse(raw, ParseContext(provider_id="idx"))
    assert sig.symbol == "NAS100"
    assert sig.direction == Direction.BUY
    assert sig.entry is not None and sig.entry.low == 21500.0 and sig.entry.high == 21550.0
    assert sig.stop_loss == 21400.0
    assert sig.take_profits == (21700.0, 21900.0)
    assert SignalValidator().validate(sig).valid is True


def test_tp_without_index_does_not_strip_price() -> None:
    raw = "BUY GOLD 3374\nSL 3365\nTP 3385"
    sig = SignalParser().parse(raw, ParseContext(provider_id="vip"))
    assert sig.take_profits == (3385.0,)


def test_validation_rejects_disabled_or_unsupported_symbol() -> None:
    symbols = SymbolMapper()
    symbols.set_symbol_enabled("BTCUSD", False)
    sig = SignalParser(symbols).parse(
        "SELL BITCOIN 95000\nSL 96500\nTP 92000",
        ParseContext(provider_id="crypto"),
    )
    assert sig.symbol == "BTCUSD"
    res = SignalValidator(symbols=symbols).validate(sig)
    assert res.valid is False
    assert "UNSUPPORTED_SYMBOL" in res.reasons

    unknown = NormalizedSignal(
        provider_id="p1",
        telegram_chat_id=None,
        telegram_message_id=None,
        raw_text="raw",
        symbol="XYZABC",
        direction=Direction.BUY,
        entry=Entry.market(100.0),
        stop_loss=95.0,
        take_profits=(110.0,),
        parser_confidence=0.99,
    )
    res2 = SignalValidator().validate(unknown)
    assert res2.valid is False
    assert "UNSUPPORTED_SYMBOL" in res2.reasons


def test_management_commands_and_remove_sl_detection() -> None:
    assert parse_management_command("Move SL to entry", "p1").action == ManagementAction.MOVE_SL_BREAKEVEN
    assert parse_management_command("SL entry", "p1").action == ManagementAction.MOVE_SL_BREAKEVEN
    assert parse_management_command("BE now", "p1").action == ManagementAction.MOVE_SL_BREAKEVEN
    assert parse_management_command("Break even", "p1").action == ManagementAction.MOVE_SL_BREAKEVEN
    assert parse_management_command("Move SL BE", "p1").action == ManagementAction.MOVE_SL_BREAKEVEN

    sec = parse_management_command("Secure 50% now", "p1")
    assert sec is not None and sec.action == ManagementAction.CLOSE_PARTIAL and sec.close_percent == 50.0

    take30 = parse_management_command("Take 30%", "p1")
    assert take30 is not None and take30.action == ManagementAction.CLOSE_PARTIAL and take30.close_percent == 30.0

    book = parse_management_command("Book partial", "p1")
    assert book is not None and book.action == ManagementAction.CLOSE_PARTIAL

    cut = parse_management_command("Cut half", "p1")
    assert cut is not None and cut.action == ManagementAction.CLOSE_PARTIAL and cut.close_percent == 50.0

    assert parse_management_command("Close all", "p1").action == ManagementAction.CLOSE_FULL
    assert parse_management_command("Exit", "p1").action == ManagementAction.CLOSE_FULL

    assert parse_management_command("Cancel order", "p1").action == ManagementAction.CANCEL_WAITING
    assert parse_management_command("Delete order", "p1").action == ManagementAction.CANCEL_WAITING
    assert parse_management_command("Signal invalidated", "p1").action == ManagementAction.CANCEL_WAITING

    assert parse_management_command("Remove SL please", "p1").action == ManagementAction.REMOVE_SL
    assert parse_management_command("Delete SL", "p1").action == ManagementAction.REMOVE_SL
    assert parse_management_command("No SL", "p1").action == ManagementAction.REMOVE_SL

    mod_sl = parse_management_command("Update SL 3370", "p1")
    assert mod_sl is not None and mod_sl.action == ManagementAction.MODIFY_SL and mod_sl.price == 3370.0

    mod_tp = parse_management_command("Move TP1 3395", "p1")
    assert mod_tp is not None and mod_tp.action == ManagementAction.MODIFY_TP and mod_tp.price == 3395.0

    mod_tp_to = parse_management_command("Move TP 1 to 3395", "p1")
    assert mod_tp_to is not None and mod_tp_to.action == ManagementAction.MODIFY_TP and mod_tp_to.price == 3395.0

    mod_target_to = parse_management_command("Update Target 2 to 3400", "p1")
    assert mod_target_to is not None and mod_target_to.action == ManagementAction.MODIFY_TP and mod_target_to.price == 3400.0

    close_num = parse_management_command("Close trade 2", "p1")
    assert close_num is not None and close_num.action == ManagementAction.CLOSE_FULL and close_num.close_percent == 100.0

    close_pct_word = parse_management_command("Close 30 percent", "p1")
    assert close_pct_word is not None and close_pct_word.action == ManagementAction.CLOSE_PARTIAL and close_pct_word.close_percent == 30.0

    # Full trade signals must NOT be classified as management commands
    assert parse_management_command("BUY GOLD 3374\nSL 3365\nTP 3385", "p1") is None
    assert parse_management_command("SELL EUR/USD 1.0850 to 1.0860 SL 1.0890 TP1 1.0800", "p1") is None


def test_spaced_pipe_and_semicolon_inline_delimiters() -> None:
    for raw in (
        "BUY GOLD 3374 | SL 3365 | TP1 3385 ; TP2 3395",
        "BUY GOLD 3374 |SL 3365 |TP1 3385 ;TP2 3395",
    ):
        sig = SignalParser().parse(raw, ParseContext(provider_id="vip"))
        assert sig.symbol == "XAUUSD"
        assert sig.direction == Direction.BUY
        assert sig.entry is not None and sig.entry.low == 3374.0 and sig.entry.high == 3374.0
        assert sig.stop_loss == 3365.0
        assert sig.take_profits == (3385.0, 3395.0)
        assert SignalValidator().validate(sig).valid is True
