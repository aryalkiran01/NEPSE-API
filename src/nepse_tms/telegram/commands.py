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
    Supports bot username tags like `/status@MyBot`, plain text input for interactive flows,
    and structured button callback queries like `VIEW_STRATEGY:STR-123` or `STRATEGIES`.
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
    elif ":" in text_clean and text_clean.upper().startswith(("VIEW_STRATEGY:", "PAUSE_STRATEGY:", "ARM_STRATEGY:", "REMOVE_STRATEGY:")):
        parts = text_clean.split(maxsplit=1)
        first_tok = parts[0]
        action, target_id = first_tok.split(":", 1)
        cmd_name = action.lower()
        remaining_args = parts[1] if len(parts) > 1 else ""
        args_str = f"{target_id} {remaining_args}".strip()
        args = [target_id] + (remaining_args.split() if remaining_args else [])
    else:
        parts = text_clean.split(maxsplit=1)
        first_tok_upper = parts[0].upper()
        known_callbacks = {
            "STRATEGIES",
            "ADD_STRATEGY",
            "REFRESH_STRATEGIES",
            "BACK_TO_HUB",
            "BACK",
            "MENU",
            "START",
            "MARKET",
            "HOT",
            "BUY",
            "SELL",
            "AMO",
            "PORTFOLIO",
            "ORDERS",
            "POSITIONS",
            "PNL",
            "HISTORY",
            "SLIPPAGE",
            "LATENCY",
            "STATUS",
            "KILL",
            "RESUME",
            "HELP",
            "CANCEL",
        }
        if first_tok_upper in known_callbacks:
            cmd_name = first_tok_upper.lower()
            args_str = parts[1] if len(parts) > 1 else ""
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

    Supported inputs:
    - Single target: `/add ABC SELL 100 target=568 sl=505`
    - Multiple targets: `/add SYM SELL 400 target1=568 target2=580 target3=595 sl=-4%`
    - Per-leg quantities: `/add SYM SELL 400 target1=568:100 target2=580:100 target3=595:200 sl=-4%`
    - Percentage targets: `/add NDL BUY 50 entry=526 target1=8% target2=12% target3=18% sl=-4%`
    - Expiration / TTL: `/add NDL BUY 50 target=8% sl=-4% expires=60` (or ttl=60m, expires=2h, ttl=3600s)
    - Trailing stop: `/add NTC SELL 200 tp=950 stop=850 trailing=10`
    """
    import time

    text = args_str.strip()
    if text.startswith("/add"):
        parts = text.split(maxsplit=1)
        text = parts[1] if len(parts) > 1 else ""

    if not text:
        raise ValueError(
            "Usage: /add <SYMBOL> <BUY|SELL> <QUANTITY> [entry=X] [target=Y | target1=Y:Q target2=Z:Q...] [sl=W] [trailing=V] [expires=M]"
        )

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
            kv_params[k.lower().strip()] = v.strip()

    entry_price = 0.0
    if "entry" in kv_params:
        try:
            entry_price = float(kv_params["entry"].rstrip("%"))
        except ValueError:
            raise ValueError(f"Invalid entry price '{kv_params['entry']}'")

    # Expiration / TTL parsing
    expires_at_ns: Optional[int] = None
    exp_str = kv_params.get("expires") or kv_params.get("ttl") or kv_params.get("expiry")
    if exp_str:
        exp_clean = exp_str.lower().strip()
        try:
            if exp_clean.endswith("s"):
                mult = 1.0
                val = float(exp_clean[:-1])
            elif exp_clean.endswith("m"):
                mult = 60.0
                val = float(exp_clean[:-1])
            elif exp_clean.endswith("h"):
                mult = 3600.0
                val = float(exp_clean[:-1])
            elif exp_clean.endswith("d"):
                mult = 86400.0
                val = float(exp_clean[:-1])
            else:
                mult = 60.0  # Default unit is minutes
                val = float(exp_clean)

            if val <= 0:
                raise ValueError()
            expires_at_ns = time.perf_counter_ns() + int(val * mult * 1_000_000_000)
        except ValueError:
            raise ValueError(f"Invalid expiration '{exp_str}'. Must be a positive duration (e.g. 60, 30m, 2h, 3600s).")

    # Collect target leg definitions
    # Supported keys: target, tp, target1, target2, tp1, tp2, target_1, tp_1, etc.
    target_entries: List[Tuple[int, str, str]] = []  # (sort_index, key, raw_value)

    # Check for legacy single target
    if "target" in kv_params:
        target_entries.append((0, "target", kv_params["target"]))
    elif "tp" in kv_params:
        target_entries.append((0, "tp", kv_params["tp"]))

    # Match numbered targets (e.g., target1, target2, tp1, tp2, target_1, tp_1)
    numbered_target_pattern = re.compile(r"^(target|tp)_?(\d+)$")
    for k, v in kv_params.items():
        match = numbered_target_pattern.match(k)
        if match:
            idx = int(match.group(2))
            target_entries.append((idx, k, v))

    # Sort target entries by index
    target_entries.sort(key=lambda item: item[0])

    legs: List[TriggerLeg] = []

    if target_entries:
        # First pass: parse prices and explicit per-leg quantities
        parsed_targets: List[Dict[str, Any]] = []
        for idx, k, raw_v in target_entries:
            qty_spec: Optional[int] = None
            if ":" in raw_v:
                val_part, qty_part = raw_v.split(":", 1)
                val_part = val_part.strip()
                try:
                    qty_spec = int(qty_part.strip())
                    if qty_spec <= 0:
                        raise ValueError()
                except ValueError:
                    raise ValueError(f"Invalid quantity '{qty_part}' for target parameter '{k}={raw_v}'.")
            else:
                val_part = raw_v.strip()

            is_pct = val_part.endswith("%")
            try:
                raw_val = float(val_part.rstrip("%").lstrip("+"))
            except ValueError:
                raise ValueError(f"Invalid target value '{val_part}' for '{k}'.")

            if not is_pct and raw_val <= 0:
                raise ValueError(f"Target price must be positive, got '{raw_val}'.")

            if is_pct and raw_val == 0:
                raise ValueError("Target percentage cannot be 0.")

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

            parsed_targets.append({
                "target_type": target_type,
                "target_val": target_val,
                "computed_trigger": computed_trigger,
                "qty_spec": qty_spec,
            })

        # Second pass: distribute quantities across targets
        num_targets = len(parsed_targets)
        specified_qty_sum = sum(t["qty_spec"] for t in parsed_targets if t["qty_spec"] is not None)
        unspecified_count = sum(1 for t in parsed_targets if t["qty_spec"] is None)

        if specified_qty_sum > quantity:
            raise ValueError(
                f"Sum of specified target quantities ({specified_qty_sum}) exceeds total strategy quantity ({quantity})."
            )

        if unspecified_count > 0:
            remaining_qty = quantity - specified_qty_sum
            base_alloc = remaining_qty // unspecified_count
            remainder = remaining_qty % unspecified_count
            alloc_idx = 0
            for t in parsed_targets:
                if t["qty_spec"] is None:
                    allocated = base_alloc + (1 if alloc_idx < remainder else 0)
                    if allocated <= 0 and remaining_qty > 0:
                        allocated = 1
                    t["final_qty"] = allocated
                    alloc_idx += 1
                else:
                    t["final_qty"] = t["qty_spec"]
        else:
            for t in parsed_targets:
                t["final_qty"] = t["qty_spec"]

        # Construct TriggerLeg instances for targets
        for t in parsed_targets:
            legs.append(
                TriggerLeg(
                    trigger_type=TriggerType.TAKE_PROFIT,
                    target_type=t["target_type"],
                    side=side,
                    quantity=t["final_qty"],
                    target_value=t["target_val"],
                    computed_trigger_price=t["computed_trigger"],
                )
            )

    # Stop loss leg
    sl_val_str = kv_params.get("sl") or kv_params.get("stop") or kv_params.get("stoploss") or kv_params.get("stop_loss")
    if sl_val_str:
        is_pct = sl_val_str.endswith("%")
        try:
            raw_val = float(sl_val_str.rstrip("%"))
        except ValueError:
            raise ValueError(f"Invalid stop loss value '{sl_val_str}'")

        if is_pct:
            target_type = TargetType.PERCENTAGE
            target_val = raw_val
            pct_mag = abs(raw_val)
            computed_trigger = (
                entry_price * (1.0 - pct_mag / 100.0)
                if side == Side.SELL and entry_price > 0
                else (entry_price * (1.0 + pct_mag / 100.0) if entry_price > 0 else raw_val)
            )
        else:
            if raw_val <= 0:
                raise ValueError(f"Stop loss price must be positive, got '{raw_val}'.")
            target_type = TargetType.EXACT_PRICE
            target_val = raw_val
            computed_trigger = raw_val

        # Check for trailing stop
        trailing_str = kv_params.get("trailing") or kv_params.get("trail")
        trailing_dist: Optional[float] = None
        is_trailing_pct = False
        if trailing_str:
            is_trailing_pct = trailing_str.endswith("%")
            try:
                trailing_dist = float(trailing_str.rstrip("%"))
                if trailing_dist <= 0:
                    raise ValueError()
            except ValueError:
                raise ValueError(f"Invalid trailing distance '{trailing_str}'")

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
        raise ValueError(
            "Strategy must include at least one target or stop-loss parameter (e.g. target=568 sl=505 or target1=568 target2=580)."
        )

    strategy_id = f"STR-{uuid.uuid4().hex[:6].upper()}"

    return StrategyConfig(
        strategy_id=strategy_id,
        symbol=symbol,
        entry_price=entry_price,
        total_quantity=quantity,
        legs=legs,
        oco_enabled=True,
        expires_at_ns=expires_at_ns,
        status=StrategyState.CREATED,
    )
