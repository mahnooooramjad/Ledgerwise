"""LLM investigator demo: python -m ledgerwise.llm_demo

Runs the simulator's records through the concurrent runtime with the LLM
investigator and prints every investigation's narrative, or drafts a
LedgerPolicy rule from plain English:

    python -m ledgerwise.llm_demo                          # full timeline
    python -m ledgerwise.llm_demo --scenario margin_squeeze
    python -m ledgerwise.llm_demo --suggest "hold payments over 80000 at weekends"
    python -m ledgerwise.llm_demo --offline                # no key: offline planner

The LLM needs OPENAI_API_KEY in the environment (and optionally
LEDGERWISE_LLM_MODEL). Without a key the demo says so and exits with status 2.
"""

from __future__ import annotations

import argparse
import os
import sys
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import TextIO

from ledgerwise.agents.investigator_agent import (
    InvestigationReport,
    InvestigatorAgent,
    InvestigatorModel,
    OfflineBackend,
    PlannerModel,
)
from ledgerwise.agents.llm_model import (
    LLMInvestigatorModel,
    LLMSettings,
    LLMUnavailableError,
    MissingApiKeyError,
    OpenAIChatClient,
    suggest_rule,
)
from ledgerwise.agents.narrative import RuleSuggestion
from ledgerwise.runtime import LedgerwiseRuntime, RuntimeProcessingError
from ledgerwise.streaming.simulator import SCENARIOS, StreamSimulator

START = datetime(2026, 1, 5, 9, 0, tzinfo=UTC)
RULER = "=" * 72


def run_investigations(
    model: InvestigatorModel, scenario: str | None = None, out_dir: Path | str = Path("out/charts")
) -> tuple[InvestigationReport, ...]:
    """Replays simulator records through the runtime and collects investigations.

    Requires: model satisfies InvestigatorModel; scenario is None (full
        timeline) or a name in SCENARIOS.
    Effects: runs a fresh LedgerwiseRuntime; the model may call the LLM;
        charts are written under out_dir.
    Returns: every InvestigationReport the action executor produced, even
        if some other record of the batch failed.
    Raises: KeyError for an unknown scenario.
    """
    simulator = StreamSimulator(START)
    if scenario is not None and scenario not in SCENARIOS:
        raise KeyError(scenario)
    records = simulator.records() if scenario is None else simulator.scenario(scenario)
    agent = InvestigatorAgent(OfflineBackend(out_dir=out_dir), model)
    runtime = LedgerwiseRuntime(simulator, investigator=agent)
    try:
        runtime.run(records)
    except RuntimeProcessingError:
        pass  # the reports that were produced are still worth showing
    return tuple(runtime.executor.investigations())


def format_report(report: InvestigationReport) -> str:
    """Renders one investigation and its narrative as plain text.

    Requires: report is an InvestigationReport.
    Effects: none.
    Returns: a multi-line description: header, summary, causes, actions,
        suggested rule with its verdict, and any fallback reason.
    Raises: nothing.
    """
    lines = [f"{report.event_id}  {report.rule_name}: {report.trigger.value} {report.subject}"]
    narrative = report.narrative
    lines.append(f"  summary: {report.summary}")
    if narrative is not None:
        lines.append(f"  written by: {narrative.generated_by} (confidence {narrative.confidence.value})")
        if narrative.fallback_reason:
            lines.append(f"  fallback: {narrative.fallback_reason}")
        for cause in narrative.causes:
            lines.append(f"  cause {cause.metric}: {cause.explanation}")
        for action in narrative.recommended_actions:
            lines.append(f"  recommend: {action}")
        if narrative.suggested_rule is not None:
            lines.append(format_suggestion(narrative.suggested_rule, indent="  "))
    lines.append(f"  tool rounds: {report.rounds_used}, charts: {', '.join(report.charts) or '(none)'}")
    return "\n".join(lines)


def format_suggestion(suggestion: RuleSuggestion, indent: str = "") -> str:
    """Renders a rule suggestion and our parser/validator's verdict.

    Requires: suggestion is a RuleSuggestion; indent is a str.
    Effects: none.
    Returns: the verdict line, the rule text and each issue, indented.
    Raises: nothing.
    """
    verdict = "VALID" if suggestion.valid else "REJECTED by LedgerPolicy"
    lines = [f"{indent}suggested rule ({verdict}, {suggestion.attempts} attempt(s)):"]
    lines += [f"{indent}  | {line}" for line in (suggestion.text or "(empty)").splitlines()]
    lines += [f"{indent}  ! {issue}" for issue in suggestion.issues]
    return "\n".join(lines)


def main(argv: Sequence[str] | None = None, out: TextIO = sys.stdout, environ: Mapping[str, str] | None = None) -> int:
    """Runs the demo from the command line.

    Requires: argv is None (use sys.argv) or the arguments; out is writable;
        environ is None (use os.environ) or a mapping of strs.
    Effects: writes to out; may call the LLM and write chart files.
    Returns: 0 on success, 2 when OPENAI_API_KEY is missing, 3 when the LLM
        cannot be reached for --suggest.
    Raises: SystemExit for invalid command-line arguments (argparse).
    """
    parser = argparse.ArgumentParser(prog="python -m ledgerwise.llm_demo", description=__doc__.splitlines()[0])
    parser.add_argument("--scenario", choices=sorted(SCENARIOS), help="replay one scenario instead of the timeline")
    parser.add_argument("--suggest", metavar="TEXT", help="draft a LedgerPolicy rule from plain English")
    parser.add_argument("--offline", action="store_true", help="use the offline planner instead of the LLM")
    args = parser.parse_args(argv)
    env = os.environ if environ is None else environ
    if args.offline and args.suggest:
        print("--suggest needs the LLM; drop --offline.", file=out)
        return 2

    if args.offline:
        model: InvestigatorModel = PlannerModel()
    else:
        try:
            settings = LLMSettings.from_env(env)
        except MissingApiKeyError as err:
            print(f"{err}. Set it in your terminal (never in a file in this repo), or use --offline.", file=out)
            return 2
        client = OpenAIChatClient(settings)
        if args.suggest:
            try:
                suggestion = suggest_rule(args.suggest, client)
            except LLMUnavailableError as err:
                print(f"LLM unavailable: {err}", file=out)
                return 3
            print(format_suggestion(suggestion), file=out)
            return 0
        model = LLMInvestigatorModel(client, model_name=settings.model, max_rows=settings.max_rows)

    print(RULER, file=out)
    print(f"Investigations ({'offline planner' if args.offline else 'LLM'}; "
          f"{args.scenario or 'full timeline'})", file=out)
    print(RULER, file=out)
    reports = run_investigations(model, args.scenario)
    if not reports:
        print("No rule asked for DRILLDOWN or EXPLAIN in this batch.", file=out)
    for report in reports:
        print(format_report(report), file=out)
        print("", file=out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
