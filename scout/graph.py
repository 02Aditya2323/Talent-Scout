r"""The Talent Market Scout graph.

intake -> assess -?-> clarify (pause) -> assess
                 \-> plan -> review_plan (pause) -> fetch -> search -> collect
collect -?-> broaden -> fetch                       (at most twice)
        \-> analyse_batch x N (Send, in parallel) -> measure
measure -> write_brief -> check_brief -?-> write_brief   (one rewrite)
                                     \-> finish
"""

from langgraph.checkpoint.memory import MemorySaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer
from langgraph.graph import END, START, StateGraph
from langgraph.prebuilt import ToolNode
from pydantic import BaseModel

from . import nodes, schemas
from .state import ScoutContext, ScoutState
from .stats import Market
from .tools import search_jobs


def build_graph(checkpointer=None, store=None):
    g = StateGraph(ScoutState, context_schema=ScoutContext)

    g.add_node("intake", nodes.intake)
    g.add_node("assess", nodes.assess)
    g.add_node("clarify", nodes.clarify)
    g.add_node("plan", nodes.plan)
    g.add_node("review_plan", nodes.review_plan)
    g.add_node("fetch", nodes.fetch)
    g.add_node("search", ToolNode([search_jobs]))
    g.add_node("collect", nodes.collect)
    g.add_node("broaden", nodes.broaden)
    g.add_node("analyse_batch", nodes.analyse_batch)
    g.add_node("measure", nodes.measure)
    g.add_node("write_brief", nodes.write_brief)
    g.add_node("check_brief", nodes.check_brief)
    g.add_node("finish", nodes.finish)

    g.add_edge(START, "intake")
    g.add_edge("intake", "assess")
    g.add_conditional_edges("assess", nodes.route_after_assess, ["clarify", "plan"])
    g.add_edge("clarify", "assess")
    g.add_edge("plan", "review_plan")
    g.add_edge("review_plan", "fetch")
    g.add_edge("fetch", "search")
    g.add_edge("search", "collect")
    g.add_conditional_edges(
        "collect", nodes.route_after_collect, ["broaden", "analyse_batch", "measure"]
    )
    g.add_edge("broaden", "fetch")
    g.add_edge("analyse_batch", "measure")
    g.add_edge("measure", "write_brief")
    g.add_edge("write_brief", "check_brief")
    g.add_conditional_edges("check_brief", nodes.route_after_check, ["write_brief", "finish"])
    g.add_edge("finish", END)

    return g.compile(checkpointer=checkpointer or MemorySaver(serde=serializer()), store=store)


def serializer() -> JsonPlusSerializer:
    """Checkpoints hold our Pydantic models; allow exactly those types to be restored."""
    models = [Market] + [
        obj
        for obj in vars(schemas).values()
        if isinstance(obj, type)
        and issubclass(obj, BaseModel)
        and obj.__module__ == schemas.__name__
    ]
    return JsonPlusSerializer(allowed_msgpack_modules=[(m.__module__, m.__name__) for m in models])
