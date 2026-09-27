"""
Telegram Command Parser and Dispatcher.
"""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

from nepse_tms.models import Side
from nepse_tms.strategy.enums import StrategyState, TargetType, TriggerType
from nepse_tms.strategy.models import StrategyConfig, TriggerLeg


@dataclass
class ParsedCommand:
    """Representation of a parsed Telegram command."""

    command: str
    args_str: str
    args: List[str]
    chat_id: str
    user_id: Optional[str] = None


def parse_telegram_message(text: str, chat_id: str, user_id: Optional[str] = None) -> Optional[ParsedCommand]:
    """
    Parse a raw message text into a ParsedCommand object.
    Supports bot username tags like `/status@MyBot` and plain text input for interactive flows.
    """
    if not text:
        return None

    text_clean = text.strip()
    if not text_clean:
        return None

    if text_clean.startswith("/"):
        parts = text_clean.split(maxsplit=1)
        raw_cmd = parts[0]
        args_str = parts[1] if len(parts) > 1 else ""
        cmd_name = raw_cmd.split("@")[0].lower()
        args = args_str.split() if args_str else []
    else:
        cmd_name = "__text__"
        args_str = text_clean
        args = text_clean.split()

    return ParsedCommand(
        command=cmd_name,
        args_str=args_str,
        args=args,
        chat_id=chat_id,
        user_id=user_id,
    )


def parse_add_strategy_command(args_str: str) -> StrategyConfig:
    """
    Parse an `/add` command argument string into a StrategyConfig object.

    Example inputs:
    - `/add ABC SELL 100 target=568 sl=505`
    - `/add NDL BUY 50 entry=526 target=8% sl=-4%`
    - `/add NTC SELL 200 tp=950 stop=850 trailing=10`
    """
    text = args_str.strip()
    if text.startswith("/add"):
        parts = text.split(maxsplit=1)
        text = parts[1] if len(parts) > 1 else ""

    if not text:
        raise ValueError("Usage: /add <SYMBOL> <BUY|SELL> <QUANTITY> [entry=X] [target=Y] [sl=Z] [trailing=W]")

    tokens = text.split()
    if len(tokens) < 3:
        raise ValueError("Invalid format. Usage: /add <SYMBOL> <BUY|SELL> <QUANTITY> [key=value...]")

    symbol = tokens[0].upper()

    try:
        side = Side.parse(tokens[1])
    except ValueError:
        raise ValueError(f"Invalid side '{tokens[1]}'. Must be BUY or SELL.")

    try:
        quantity = int(tokens[2])
        if quantity <= 0:
            raise ValueError()
    except ValueError:
        raise ValueError(f"Invalid quantity '{tokens[2]}'. Must be a positive integer.")

    # Parse key=value pairs from remaining tokens
    kv_params: Dict[str, str] = {}
    for tok in tokens[3:]:
        if "=" in tok:
            k, v = tok.split("=", 1)
            kv_params[k.lower()] = v.strip()

    entry_price = 0.0
    if "entry" in kv_params:
        try:
            entry_price = float(kv_params["entry"].rstrip("%"))
        except ValueError:
            raise ValueError(f"Invalid entry price '{kv_params['entry']}'")

    legs: List[TriggerLeg] = []

    # Take profit leg
    tp_val_str = kv_params.get("target") or kv_params.get("tp")
    if tp_val_str:
        is_pct = tp_val_str.endswith("%")
        raw_val = float(tp_val_str.rstrip("%"))
        if is_pct:
            target_type = TargetType.PERCENTAGE
            target_val = raw_val
            computed_trigger = (
                entry_price * (1.0 + raw_val / 100.0)
                if side == Side.SELL and entry_price > 0
                else (entry_price * (1.0 - raw_val / 100.0) if entry_price > 0 else raw_val)
            )
        else:
            target_type = TargetType.EXACT_PRICE
            target_val = raw_val
            computed_trigger = raw_val

        legs.append(
            TriggerLeg(
                trigger_type=TriggerType.TAKE_PROFIT,
                target_type=target_type,
                side=side,
                quantity=quantity,
                target_value=target_val,
                computed_trigger_price=computed_trigger,
            )
        )

    # Stop loss leg
    sl_val_str = kv_params.get("sl") or kv_params.get("stop")
    if sl_val_str:
        is_pct = sl_val_str.endswith("%")
        raw_val = float(sl_val_str.rstrip("%"))
        if is_pct:
            target_type = TargetType.PERCENTAGE
            target_val = raw_val
            computed_trigger = (
                entry_price * (1.0 + raw_val / 100.0)
                if side == Side.SELL and entry_price > 0
                else (entry_price * (1.0 - raw_val / 100.0) if entry_price > 0 else raw_val)
            )
        else:
            target_type = TargetType.EXACT_PRICE
            target_val = raw_val
            computed_trigger = raw_val

        # Check for trailing stop
        trailing_str = kv_params.get("trailing")
        trailing_dist: Optional[float] = None
        is_trailing_pct = False
        if trailing_str:
            is_trailing_pct = trailing_str.endswith("%")
            trailing_dist = float(trailing_str.rstrip("%"))

        legs.append(
            TriggerLeg(
                trigger_type=TriggerType.TRAILING_STOP if trailing_dist else TriggerType.STOP_LOSS,
                target_type=target_type,
                side=side,
                quantity=quantity,
                target_value=target_val,
                computed_trigger_price=computed_trigger,
                trailing_distance=trailing_dist,
                is_trailing_pct=is_trailing_pct,
            )
        )

    if not legs:
        raise ValueError("Strategy must include at least one target or stop-loss parameter (e.g. target=568 sl=505).")

    strategy_id = f"STR-{uuid.uuid4().hex[:6].upper()}"

    return StrategyConfig(
        strategy_id=strategy_id,
        symbol=symbol,
        entry_price=entry_price,
        total_quantity=quantity,
        legs=legs,
        oco_enabled=True,
        status=StrategyState.CREATED,
    )
