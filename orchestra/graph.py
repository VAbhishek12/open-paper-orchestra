"""The PaperOrchestra workflow as a LangGraph state machine.

    START -> outline -> approve_outline (human-in-the-loop interrupt, optional)
          -> plotting  ┐  (fan-out: run in parallel)
          -> literature┘
          -> writing (draft v0 + compile/fix loop)
          -> review_initial
          -> [should_refine?] -> refine -> [compiled?] -> review_candidate -> [should_refine?] ...
          -> finalize -> END

Heavy objects (LLM clients, output folder, tracker) live on the `PaperOrchestra`
instance; the graph state only holds JSON-serialisable data, so LangGraph can
checkpoint it and resume after the human approval interrupt.
"""
from __future__ import annotations

import operator
from typing import Annotated, Any, TypedDict

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.types import interrupt


class PaperState(TypedDict, total=False):
    plan: dict
    figures: list
    litres: dict
    best: dict           # best draft so far {"abstract", "sections"}
    best_review: dict
    best_tex: str        # path of the best compiled .tex
    candidate: dict
    candidate_tex: str
    history: Annotated[list, operator.add]   # overall score per reviewed version
    iteration: int
    stop_reason: str
    final_tex: str
    pdf: bool


NODES = ["outline", "approve_outline", "plotting", "literature", "writing",
         "review_initial", "refine", "review_candidate", "finalize"]


def build_graph(orch: Any, checkpointer=None):
    """`orch` is a PaperOrchestra; each node delegates to one of its step methods."""

    def node(name, fn):
        def wrapped(state: PaperState) -> dict:
            orch.current_stage = name
            with orch.tracker.stage(name):
                return fn(state) or {}
        wrapped.__name__ = name
        return wrapped

    def approve_outline(state: PaperState) -> dict:
        if not orch.cfg.get("approve_outline"):
            return {}
        orch.tracker.event("awaiting_approval", stage="approve_outline")
        edited = interrupt({"type": "outline_approval", "outline": state["plan"]})
        plan = edited if isinstance(edited, dict) and edited.get("title") else state["plan"]
        orch.ctx.save_json("outline.json", plan)
        orch.tracker.event("approved", stage="approve_outline", edited=plan != state["plan"])
        return {"plan": plan}

    def should_refine(state: PaperState) -> str:
        if state.get("stop_reason"):
            return "finalize"
        if state.get("iteration", 0) >= orch.cfg.get("refine_iterations", 3):
            return "finalize"
        if not (state.get("best_review") or {}).get("weaknesses"):
            return "finalize"
        return "refine"

    def compiled(state: PaperState) -> str:
        return "finalize" if state.get("stop_reason") else "review_candidate"

    g = StateGraph(PaperState)
    g.add_node("outline", node("outline", orch.step_outline))
    g.add_node("approve_outline", node("approve_outline", approve_outline))
    g.add_node("plotting", node("plotting", orch.step_plotting))
    g.add_node("literature", node("literature", orch.step_literature))
    g.add_node("writing", node("writing", orch.step_writing))
    g.add_node("review_initial", node("review_initial", orch.step_review_initial))
    g.add_node("refine", node("refine", orch.step_refine))
    g.add_node("review_candidate", node("review_candidate", orch.step_review_candidate))
    g.add_node("finalize", node("finalize", orch.step_finalize))

    g.add_edge(START, "outline")
    g.add_edge("outline", "approve_outline")
    g.add_edge("approve_outline", "plotting")      # fan-out
    g.add_edge("approve_outline", "literature")
    g.add_edge(["plotting", "literature"], "writing")  # fan-in (waits for both)
    g.add_edge("writing", "review_initial")
    g.add_conditional_edges("review_initial", should_refine, ["refine", "finalize"])
    g.add_conditional_edges("refine", compiled, ["review_candidate", "finalize"])
    g.add_conditional_edges("review_candidate", should_refine, ["refine", "finalize"])
    g.add_edge("finalize", END)
    return g.compile(checkpointer=checkpointer or MemorySaver())


def mermaid() -> str:
    """Mermaid source of the graph (for docs and the dashboard)."""
    class _Stub:
        cfg: dict = {}

        def __getattr__(self, _):
            return lambda s: {}
    return build_graph(_Stub()).get_graph().draw_mermaid()
