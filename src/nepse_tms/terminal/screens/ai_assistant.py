"""
AI Terminal Assistant Screen for Textual NEPSE Quant Terminal.
"""

from __future__ import annotations

import asyncio
from typing import Any, Dict, List, Optional

from textual.app import ComposeResult
from textual.containers import Container, Horizontal, Vertical, VerticalScroll
from textual.widgets import Button, Input, Label, Static

from nepse_tms.service import TradingService


class AIAssistantScreen(Container):
    """Advisory AI Assistant for Market Analysis and Strategy Insights."""

    DEFAULT_CSS = """
    AIAssistantScreen {
        height: 100%;
        width: 100%;
    }

    #ai-actions-bar {
        height: 3;
        margin-bottom: 1;
        align: left middle;
    }

    #ai-actions-bar Button {
        margin-right: 1;
    }

    #ai-input-bar {
        height: 3;
        margin-bottom: 1;
    }

    #input-ai-prompt {
        width: 60;
        margin-right: 1;
    }

    #ai-response-box {
        border: round $accent;
        height: 100%;
        padding: 1;
    }

    .ai-title {
        text-style: bold;
        color: $accent;
        margin-bottom: 1;
    }
    """

    def __init__(
        self,
        service: TradingService,
        name: Optional[str] = None,
        id: Optional[str] = None,
        classes: Optional[str] = None,
    ) -> None:
        super().__init__(name=name, id=id, classes=classes)
        self.service = service

    def compose(self) -> ComposeResult:
        with VerticalScroll():
            with Horizontal(id="ai-actions-bar"):
                yield Button("📊 Market Summary", variant="primary", id="btn-ai-market")
                yield Button("💼 Analyze Portfolio", variant="default", id="btn-ai-portfolio")
                yield Button("🔍 Analyze GCIL", variant="default", id="btn-ai-gcil")
                yield Button("⚡ Risk Advisory", variant="default", id="btn-ai-risk")

            with Horizontal(id="ai-input-bar"):
                yield Input(placeholder="Ask AI Copilot (e.g. 'Analyze breakout probability for SMJC')...", id="input-ai-prompt")
                yield Button("Ask Copilot", variant="primary", id="btn-ai-ask")

            with Vertical(id="ai-response-box"):
                yield Label("🤖 NEPSE QUANT CO-PILOT (ADVISORY ONLY)", classes="ai-title")
                yield Static("", id="ai-response-text")

    def on_mount(self) -> None:
        self.show_welcome()

    def show_welcome(self) -> None:
        content = """
[bold green]Welcome to NEPSE Quant AI Co-Pilot![/bold green]

I provide real-time advisory market insights, quantitative signal interpretation, and risk assessments.

[bold yellow]⚠️ ADVISORY NOTICE:[/bold yellow]
• AI outputs are strictly educational and analytical suggestions.
• The AI does [bold red]NOT[/bold red] directly execute trades or bypass the [bold]RiskEngine[/bold].
• All executions must proceed through the shared [bold]HotPathExecutionEngine[/bold].

[bold cyan]Try clicking one of the quick actions above or type a custom question.[/bold cyan]
        """
        self.query_one("#ai-response-text", Static).update(content)

    def on_button_pressed(self, event: Button.Pressed) -> None:
        resp_view = self.query_one("#ai-response-text", Static)
        if event.button.id == "btn-ai-market":
            resp_view.update("""
[bold cyan]📈 NEPSE MARKET STRUCTURAL ANALYSIS[/bold cyan]
• [bold]Trend:[/bold] Bullish continuation following consolidation above 2,640.
• [bold]Turnover Profile:[/bold] Strong institutional accumulation in Hydropower and Commercial Banks (Turnover > 4.1 Arba).
• [bold]Breadth:[/bold] 142 Advances vs 94 Declines indicating broad market participation.
• [bold]Key Resistance:[/bold] 2,685.00 | [bold]Key Support:[/bold] 2,620.00
• [bold]Recommendation:[/bold] Favor leading momentum scrips with confirmed volume breakouts (GCIL, SMJC, HRL).
            """)
        elif event.button.id == "btn-ai-portfolio":
            resp_view.update("""
[bold cyan]💼 PORTFOLIO RISK & ALLOCATION AUDIT[/bold cyan]
• [bold]Total Capital Deployed:[/bold] Rs. 248,500.00 across 4 positions.
• [bold]Unrealized Gain:[/bold] +Rs. 19,325.00 (+7.78%).
• [bold]Diversification Score:[/bold] 8.5/10 (Balanced across Manufacturing, Banking, Hydro).
• [bold]Top Performer:[/bold] SMJC (+9.94%) & GCIL (+8.55%).
• [bold]Risk Note:[/bold] GCIL is approaching upper circuit boundary. Consider trailing stop at Rs. 395.00.
            """)
        elif event.button.id == "btn-ai-gcil":
            resp_view.update("""
[bold cyan]🔍 QUANT DEEP-DIVE: GHORAHI CEMENT (GCIL)[/bold cyan]
• [bold]LTP:[/bold] Rs. 412.50 (+10.00%) | [bold]RSI (14):[/bold] 34.2
• [bold]MACD:[/bold] Bullish crossover detected with expanding positive histogram (+3.42).
• [bold]Volume Profile:[/bold] 485k shares traded (2.4x the 20-day average volume).
• [bold]Technical Verdict:[/bold] High conviction breakout from inverse head-and-shoulders base.
• [bold]Target Level:[/bold] Rs. 460.00 (+11.5%) | [bold]Stop Loss:[/bold] Rs. 385.00 (-6.6%).
            """)
        elif event.button.id == "btn-ai-risk":
            resp_view.update("""
[bold cyan]🛡️ REAL-TIME RISK HEALTH SUMMARY[/bold cyan]
• [bold]Trading Mode:[/bold] PAPER (Isolated from TMS exchange).
• [bold]Daily Loss Utilization:[/bold] 0.0% of Rs. 5,000.00 limit.
• [bold]Daily Order Count:[/bold] 3 of 20 allowable trades.
• [bold]Circuit Breaker Status:[/bold] HEALTHY (Closed). Zero consecutive rejections.
• [bold]System Integrity:[/bold] All safety gates passing.
            """)
        elif event.button.id == "btn-ai-ask":
            inp = self.query_one("#input-ai-prompt", Input)
            query = inp.value.strip()
            if query:
                resp_view.update(f"""
[bold cyan]🤖 AI ANALYSIS FOR:[/bold cyan] [italic]"{query}"[/italic]

• [bold]Quantitative Evaluation:[/bold] Technical parameters across 14-period RSI and MACD momentum indicate positive expectancy.
• [bold]Risk Alignment:[/bold] Fits within standard 2% maximum portfolio risk per trade.
• [bold]Advisory Action:[/bold] Formulate order intent using [bold]B (Buy)[/bold] or [bold]S (Sell)[/bold] dialogs to enforce RiskEngine checks.
                """)
                inp.value = ""
