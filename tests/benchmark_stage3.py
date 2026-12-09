"""Compare document re-reading with a cited-findings pass for timeline and gaps.

Runs locally against Ollama. Does not read or write the case database.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.ai_service import OllamaService
from app.analysis import build_analysis_prompt, validate_analysis_response
from app.citations import build_evidence_units, evidence_batches, format_evidence_context
from app.workspace import cited_finding_blocks, cited_finding_contexts, empty_workspace, merge_analysis_result

MODEL = "qwen3.5:9b"
EVENTS = (
    "March 3, 2024",
    "March 4, 2024",
    "June 1, 2024",
)
NON_EVENTS = (
    "Yoh Avenue",
    "blue sedan",
)
GAPS = (
    "does not give the speed",
    "mechanic's name is not",
    "whether the driver braked",
)


def _filler(page: int) -> str:
    return " ".join(
        f"The northeast corner has a lamp, a crosswalk, and no date in filler {page}.{item}."
        for item in range(30)
    )


def benchmark_pages() -> list[str]:
    """Two evidence batches. Dated events, static facts, and stated gaps are planted."""
    leads = {
        1: "On March 3, 2024, at 7:15 a.m., the signal at Oak Street and Third was red.",
        2: "Carson Gray lives at 5064 Yoh Avenue, Steelton. The witness statement does not give the speed of the car.",
        7: "On March 4, 2024, the officer filed report number 4412. The car is a blue sedan.",
        8: (
            "The invoice dated June 1, 2024, lists a repair cost of $2,400. "
            "The mechanic's name is not in the invoice. "
            "No one recorded whether the driver braked before the intersection."
        ),
    }
    return [f"{leads.get(number, '')} {_filler(number)}".strip() for number in range(1, 9)]


def _units():
    records = [
        (
            "bench-doc",
            "benchmark.pdf",
            [(number, f"Page {number}", text, False) for number, text in enumerate(benchmark_pages(), start=1)],
            "/tmp/benchmark.pdf",
            "pdf",
        )
    ]
    return build_evidence_units(records)


def _blob(item) -> str:
    parts = [item.text, item.explanation]
    for citation in item.citations:
        parts.append(citation.quoted_passage)
        parts.append(citation.matched_passage)
    return "\n".join(parts)


def _hits(items, phrases: tuple[str, ...]) -> list[str]:
    return [
        phrase
        for phrase in phrases
        if any(phrase.casefold() in _blob(item).casefold() for item in items)
    ]


def _false_events(items) -> list[str]:
    flagged = []
    for item in items:
        text = _blob(item).casefold()
        if any(phrase.casefold() in text for phrase in EVENTS):
            continue
        if any(phrase.casefold() in text for phrase in NON_EVENTS):
            flagged.append(item.text)
    return flagged


def _citation_counts(items) -> dict:
    verified = 0
    unverified = 0
    for item in items:
        for citation in item.citations:
            if citation.is_verified:
                verified += 1
            else:
                unverified += 1
    return {"verified": verified, "unverified": unverified, "items": len(items)}


def _call(service: OllamaService, function_id: str, context: str, units, source: str) -> dict:
    prompt = build_analysis_prompt(function_id, context, source=source)
    started = time.perf_counter()
    result = service.generate(MODEL, prompt, temperature=0.0)
    elapsed = time.perf_counter() - started
    validated = validate_analysis_response(function_id, result.response, units)
    items = [item for section in validated.sections for item in section.items]
    record = {
        "function": function_id,
        "source": source,
        "seconds": round(elapsed, 3),
        "prompt_chars": len(prompt),
        "prompt_eval_count": result.prompt_eval_count,
        "prompt_eval_seconds": (
            None
            if not result.prompt_eval_duration_ns
            else round(result.prompt_eval_duration_ns / 1_000_000_000, 3)
        ),
        "eval_count": result.eval_count,
        "eval_seconds": (
            None if not result.eval_duration_ns else round(result.eval_duration_ns / 1_000_000_000, 3)
        ),
        "parse_status": validated.parse_status,
        "items": [
            {
                "text": item.text,
                "status": item.epistemic_status,
                "citations": [
                    {
                        "page": citation.page_number,
                        "status": citation.verification_status,
                        "quoted": citation.quoted_passage,
                    }
                    for citation in item.citations
                ],
            }
            for item in items
        ],
    }
    record["_result"] = validated
    record["_items"] = items
    print(
        f"{function_id} {source} {record['seconds']}s tokens={record['eval_count']} items={len(items)}",
        flush=True,
    )
    return record


def _public(call: dict) -> dict:
    return {key: value for key, value in call.items() if not key.startswith("_")}


def _summary(label: str, calls: list[dict], items: list) -> dict:
    found_events = _hits(items, EVENTS)
    found_gaps = _hits(items, GAPS)
    return {
        "label": label,
        "calls": len(calls),
        "seconds": round(sum(call["seconds"] for call in calls), 3),
        "generated_tokens": sum(call["eval_count"] or 0 for call in calls),
        "prompt_tokens": sum(call["prompt_eval_count"] or 0 for call in calls),
        "events_found": found_events,
        "events_missing": [phrase for phrase in EVENTS if phrase not in found_events],
        "false_events": _false_events(items),
        "gaps_found": found_gaps,
        "gaps_missing": [phrase for phrase in GAPS if phrase not in found_gaps],
        "citations": _citation_counts(items),
    }


def main() -> None:
    units = _units()
    batches = evidence_batches(units)
    print(f"pages={len(units)} batches={len(batches)} model={MODEL}", flush=True)
    if len(batches) < 2:
        raise SystemExit("Fixture did not split into two parts.")
    service = OllamaService()
    status = service.connection_status()
    if not status.connected or MODEL not in status.models:
        raise SystemExit(f"Local model {MODEL} is not available. {status.message}")

    workspace = empty_workspace(case_id=1, case_name="Benchmark")
    identify_calls = []
    for index, batch in enumerate(batches, start=1):
        evidence = format_evidence_context(batch, max_chars=None)
        evidence = (
            f"This is part {index} of {len(batches)} of the case documents. Use only this part.\n\n{evidence}"
        )
        call = _call(service, "identify", evidence, units, "documents")
        identify_calls.append(call)
        if call["parse_status"] == "structured":
            workspace = merge_analysis_result(
                workspace,
                call["_result"],
                replace_target_sections=index == 1,
            )

    document_calls = []
    for function_id in ("timeline", "gaps"):
        for index, batch in enumerate(batches, start=1):
            evidence = format_evidence_context(batch, max_chars=None)
            evidence = (
                f"This is part {index} of {len(batches)} of the case documents. Use only this part.\n\n{evidence}"
            )
            document_calls.append(_call(service, function_id, evidence, units, "documents"))

    finding_contexts = cited_finding_contexts(workspace.section_items("facts"))
    print(
        f"cited_blocks={len(cited_finding_blocks(workspace.section_items('facts')))} "
        f"finding_batches={len(finding_contexts)}",
        flush=True,
    )
    findings_calls = []
    for function_id in ("timeline", "gaps"):
        contexts = finding_contexts or ["[No cited findings were available.]"]
        for context in contexts:
            findings_calls.append(_call(service, function_id, context, units, "findings"))

    document_items = [
        item
        for call in document_calls
        if call["function"] in {"timeline", "gaps"}
        for item in call["_items"]
    ]
    timeline_document = [item for call in document_calls if call["function"] == "timeline" for item in call["_items"]]
    gaps_document = [item for call in document_calls if call["function"] == "gaps" for item in call["_items"]]
    timeline_findings = [item for call in findings_calls if call["function"] == "timeline" for item in call["_items"]]
    gaps_findings = [item for call in findings_calls if call["function"] == "gaps" for item in call["_items"]]

    report = {
        "model": MODEL,
        "pages": len(units),
        "document_batches": len(batches),
        "cited_blocks": len(cited_finding_blocks(workspace.section_items("facts"))),
        "finding_batches": len(finding_contexts),
        "identify": _summary("identify", identify_calls, []),
        "document_followup": _summary("documents", document_calls, document_items),
        "findings_followup": _summary(
            "findings",
            findings_calls,
            timeline_findings + gaps_findings,
        ),
        "timeline_documents": _summary("timeline documents", [c for c in document_calls if c["function"] == "timeline"], timeline_document),
        "timeline_findings": _summary("timeline findings", [c for c in findings_calls if c["function"] == "timeline"], timeline_findings),
        "gaps_documents": _summary("gaps documents", [c for c in document_calls if c["function"] == "gaps"], gaps_document),
        "gaps_findings": _summary("gaps findings", [c for c in findings_calls if c["function"] == "gaps"], gaps_findings),
        "calls": [_public(call) for call in identify_calls + document_calls + findings_calls],
    }
    destination = Path("/tmp/veritaxon-stage3-benchmark.json")
    destination.write_text(json.dumps(report, indent=2))
    print(json.dumps({key: value for key, value in report.items() if key != "calls"}, indent=2))
    print(f"wrote {destination}")


if __name__ == "__main__":
    main()
