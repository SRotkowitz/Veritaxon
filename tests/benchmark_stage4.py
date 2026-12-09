"""Compare context lengths for the current analysis path.

Runs locally against Ollama. Does not read or write the case database.
The fixture is the same synthetic file used for the stage 3 comparison.
"""

from __future__ import annotations

import json
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import benchmark_stage3 as stage3
from app.ai_service import OllamaService
from app.analysis import build_analysis_prompt, validate_analysis_response
from app.citations import evidence_batches, format_evidence_context
from app.workspace import cited_finding_blocks, cited_finding_contexts, empty_workspace, merge_analysis_result

MODEL = stage3.MODEL
# 8,192 cannot hold the largest observed prompt plus the 4,096-token generation cap.
CONTEXTS = (262144, 32768, 16384)
DESTINATION = Path("/tmp/veritaxon-stage4-benchmark.json")


def _rate(count: int | None, seconds: float | None) -> float | None:
    if not count or not seconds:
        return None
    return round(count / seconds, 2)


def _ollama_ps(host: str) -> list[dict]:
    request = urllib.request.Request(f"{host}/api/ps", method="GET")
    with urllib.request.urlopen(request, timeout=5) as response:
        payload = json.loads(response.read().decode("utf-8"))
    rows = []
    for model in payload.get("models") or []:
        rows.append(
            {
                "name": model.get("name") or model.get("model"),
                "size": model.get("size"),
                "size_vram": model.get("size_vram"),
                "context_length": model.get("context_length"),
            }
        )
    return rows


def _process_rss() -> dict:
    completed = subprocess.run(
        ["ps", "-axo", "rss=,command="],
        check=False,
        capture_output=True,
        text=True,
    )
    totals = {"ollama": 0}
    for line in completed.stdout.splitlines():
        piece = line.strip().split(maxsplit=1)
        if len(piece) != 2 or not piece[0].isdigit():
            continue
        if "ollama" in piece[1].casefold():
            totals["ollama"] += int(piece[0]) * 1024
    return totals


def _runner_context() -> int | None:
    completed = subprocess.run(
        ["ps", "-axo", "command="],
        check=False,
        capture_output=True,
        text=True,
    )
    for line in completed.stdout.splitlines():
        if "ollama runner" not in line or f"--model {MODEL}" not in line:
            continue
        marker = "--ctx-size "
        if marker not in line:
            return None
        return int(line.split(marker, 1)[1].split()[0])
    return None


def _unload(host: str) -> None:
    payload = {"model": MODEL, "keep_alive": 0}
    request = urllib.request.Request(
        f"{host}/api/generate",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        response.read()
    for _ in range(40):
        if _runner_context() is None:
            return
        time.sleep(0.25)
    raise RuntimeError("The local model runner stayed loaded after an unload request.")


def _memory(host: str) -> dict:
    try:
        loaded = _ollama_ps(host)
    except Exception as exc:  # noqa: BLE001 - record a probe failure and keep going
        loaded = [{"error": str(exc)}]
    return {
        "loaded_models": loaded,
        "runner_context": _runner_context(),
        "process_rss_bytes": _process_rss(),
    }


def _seconds(body: dict, key: str) -> float | None:
    raw = body.get(key)
    if raw is None:
        return None
    return round(int(raw) / 1_000_000_000, 3)


def _warmup(host: str, num_ctx: int) -> dict:
    payload = {
        "model": MODEL,
        "prompt": "Reply with the single word ready.",
        "stream": False,
        "think": False,
        "options": {"temperature": 0, "seed": 0, "num_predict": 8, "num_ctx": num_ctx},
    }
    started = time.perf_counter()
    request = urllib.request.Request(
        f"{host}/api/generate",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=900) as response:
        body = json.loads(response.read().decode("utf-8"))
    return {
        "wall_seconds": round(time.perf_counter() - started, 3),
        "load_seconds": _seconds(body, "load_duration"),
        "prompt_eval_count": body.get("prompt_eval_count"),
        "prompt_eval_seconds": _seconds(body, "prompt_eval_duration"),
        "eval_count": body.get("eval_count"),
        "eval_seconds": _seconds(body, "eval_duration"),
        "total_seconds": _seconds(body, "total_duration"),
    }


def _call(service: OllamaService, function_id: str, context: str, units, source: str, num_ctx: int) -> dict:
    prompt = build_analysis_prompt(function_id, context, source=source)
    started = time.perf_counter()
    result = service.generate(MODEL, prompt, temperature=0.0, num_ctx=num_ctx)
    elapsed = time.perf_counter() - started
    validated = validate_analysis_response(function_id, result.response, units)
    items = [item for section in validated.sections for item in section.items]
    prompt_seconds = (
        None if not result.prompt_eval_duration_ns else result.prompt_eval_duration_ns / 1_000_000_000
    )
    eval_seconds = None if not result.eval_duration_ns else result.eval_duration_ns / 1_000_000_000
    record = {
        "function": function_id,
        "source": source,
        "seconds": round(elapsed, 3),
        "prompt_chars": len(prompt),
        "prompt_eval_count": result.prompt_eval_count,
        "prompt_eval_seconds": None if prompt_seconds is None else round(prompt_seconds, 3),
        "prompt_tokens_per_second": _rate(result.prompt_eval_count, prompt_seconds),
        "eval_count": result.eval_count,
        "eval_seconds": None if eval_seconds is None else round(eval_seconds, 3),
        "tokens_per_second": _rate(result.eval_count, eval_seconds),
        "total_seconds": (
            None if result.total_duration_ns is None else round(result.total_duration_ns / 1_000_000_000, 3)
        ),
        "parse_status": validated.parse_status,
        "items": len(items),
        "citations": stage3._citation_counts(items),
        "_items": items,
        "_validated": validated,
    }
    print(
        f"ctx={num_ctx} {function_id} {source} {record['seconds']}s "
        f"gen={record['tokens_per_second']} tok/s prompt={record['prompt_tokens_per_second']} tok/s "
        f"out={record['eval_count']} items={len(items)}",
        flush=True,
    )
    return record


def _quality(calls: list[dict]) -> dict:
    timeline = [item for call in calls if call["function"] == "timeline" for item in call["_items"]]
    gaps = [item for call in calls if call["function"] == "gaps" for item in call["_items"]]
    items = timeline + gaps
    prompt_tokens = sum(call["prompt_eval_count"] or 0 for call in calls)
    prompt_seconds = sum(call["prompt_eval_seconds"] or 0 for call in calls)
    generated = sum(call["eval_count"] or 0 for call in calls)
    eval_seconds = sum(call["eval_seconds"] or 0 for call in calls)
    found_events = stage3._hits(items, stage3.EVENTS)
    found_gaps = stage3._hits(items, stage3.GAPS)
    return {
        "calls": len(calls),
        "seconds": round(sum(call["seconds"] for call in calls), 3),
        "generated_tokens": generated,
        "prompt_tokens": prompt_tokens,
        "generation_tokens_per_second": _rate(generated, eval_seconds),
        "prompt_tokens_per_second": _rate(prompt_tokens, prompt_seconds),
        "events_found": found_events,
        "events_missing": [phrase for phrase in stage3.EVENTS if phrase not in found_events],
        "false_events": stage3._false_events(timeline),
        "timeline_items": [
            {"text": item.text, "page": [citation.page_number for citation in item.citations]}
            for item in timeline
        ],
        "gaps_found": found_gaps,
        "gaps_missing": [phrase for phrase in stage3.GAPS if phrase not in found_gaps],
        "gap_items": [item.text for item in gaps],
        "citations": stage3._citation_counts(items),
        "identify_items": sum(call["items"] for call in calls if call["function"] == "identify"),
    }


def _public(call: dict) -> dict:
    return {key: value for key, value in call.items() if not key.startswith("_")}


def _run_context(service: OllamaService, units, batches, num_ctx: int) -> dict:
    print(f"\ncontext {num_ctx}", flush=True)
    started = time.perf_counter()
    _unload(service.host)
    warmup = _warmup(service.host, num_ctx)
    loaded_context = _runner_context()
    print(
        f"warmup wall={warmup['wall_seconds']}s load={warmup['load_seconds']}s runner_ctx={loaded_context}",
        flush=True,
    )
    if loaded_context != num_ctx:
        raise RuntimeError(f"Runner loaded context {loaded_context} instead of {num_ctx}.")
    memory = _memory(service.host)
    print(f"memory {json.dumps(memory)}", flush=True)
    workspace = empty_workspace(case_id=1, case_name="Context benchmark")
    calls = []
    for index, batch in enumerate(batches, start=1):
        evidence = format_evidence_context(batch, max_chars=None)
        evidence = (
            f"This is part {index} of {len(batches)} of the case documents. Use only this part.\n\n{evidence}"
        )
        call = _call(service, "identify", evidence, units, "documents", num_ctx)
        calls.append(call)
        if call["parse_status"] == "structured":
            workspace = merge_analysis_result(
                workspace,
                call["_validated"],
                replace_target_sections=index == 1,
            )
    blocks = cited_finding_blocks(workspace.section_items("facts"))
    finding_contexts = cited_finding_contexts(workspace.section_items("facts"))
    print(f"cited_blocks={len(blocks)} finding_batches={len(finding_contexts)}", flush=True)
    for function_id in ("timeline", "gaps"):
        contexts = finding_contexts or ["[No cited findings were available.]"]
        for context in contexts:
            calls.append(_call(service, function_id, context, units, "findings", num_ctx))
    return {
        "num_ctx": num_ctx,
        "warmup": warmup,
        "memory_after_load": memory,
        "cited_blocks": len(blocks),
        "finding_batches": len(finding_contexts),
        "wall_seconds": round(time.perf_counter() - started, 3),
        "quality": _quality(calls),
        "calls": [_public(call) for call in calls],
    }


def main() -> None:
    units = stage3._units()
    batches = evidence_batches(units)
    print(f"pages={len(units)} batches={len(batches)} model={MODEL}", flush=True)
    if len(batches) < 2:
        raise SystemExit("Fixture did not split into two parts.")
    service = OllamaService(timeout_seconds=900)
    status = service.connection_status()
    if not status.connected or MODEL not in status.models:
        raise SystemExit(f"Local model {MODEL} is not available. {status.message}")

    report = {
        "model": MODEL,
        "settings": {"temperature": 0, "seed": 0, "num_predict": 4096, "think": False},
        "pages": len(units),
        "document_batches": len(batches),
        "path": "identify on each document batch, then timeline and gaps from cited findings",
        "contexts": [],
    }
    for num_ctx in CONTEXTS:
        try:
            report["contexts"].append(_run_context(service, units, batches, num_ctx))
        except Exception as exc:  # noqa: BLE001 - keep the contexts that already finished
            print(f"context {num_ctx} failed: {exc}", flush=True)
            report["contexts"].append({"num_ctx": num_ctx, "error": str(exc)})
        DESTINATION.write_text(json.dumps(report, indent=2))
        print(f"wrote {DESTINATION}", flush=True)
    try:
        _unload(service.host)
    except Exception as exc:  # noqa: BLE001 - the measured runs are already saved
        print(f"unload after benchmark failed: {exc}", flush=True)
    summary = []
    for row in report["contexts"]:
        summary.append(
            {
                "num_ctx": row.get("num_ctx"),
                "error": row.get("error"),
                "warmup": row.get("warmup"),
                "memory_after_load": row.get("memory_after_load"),
                "cited_blocks": row.get("cited_blocks"),
                "quality": row.get("quality"),
            }
        )
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
