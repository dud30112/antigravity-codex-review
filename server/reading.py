"""Bound automatic MCP responses. Explicit expansion uses revision-checked chunks."""
from server.models import TurnDetail


def compact(turns: list[TurnDetail]) -> list[TurnDetail]:
    result = []
    budget = 480 * 1024
    for turn in reversed(turns):
        # Never drop a round: preserve its identity, counts and an answer preview.
        final = [m for m in turn.assistant_messages if m.phase != "commentary"]
        row = turn.model_copy(update={
            "commands": [], "reasoning_summaries": [], "assistant_messages": final,
            "deferred": bool(turn.commands or turn.reasoning_summaries or len(final)!=len(turn.assistant_messages)),
        })
        size = len(row.model_dump_json().encode())
        if size > min(120*1024, budget):
            n = max(48, min(1600, budget//(10*max(1,len(turns)-len(result)))))
            row = row.model_copy(update={
                "prompt": row.prompt[:n], "changed_files": [], "workspace_changes": [], "preexisting_changes": [], "deferred": True, "preview_only":True,
                "assistant_messages": [m.model_copy(update={"text":m.text[:n]}) for m in final[-1:]],
                "error_reason": row.error_reason[:n] if row.error_reason else None,
            })
            size = len(row.model_dump_json().encode())
        result.append(row)
        budget -= size
    return result[::-1]
