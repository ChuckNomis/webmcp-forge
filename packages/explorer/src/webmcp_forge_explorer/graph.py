"""The explorer graph: START -> plan -> pick -> explore -> check -> pick ... -> finish -> END.

Example:
    graph = build_graph(deps)                       # deps: nodes.Deps
    final = await graph.ainvoke(new_state("shop", "http://localhost:8082/", identity))
    # out_dir/site-map.json and out_dir/explorer-transcript.json are written

plan and explore are async (the DevTools MCP tools are async), so run it with ainvoke/astream.
"""
from __future__ import annotations

from langgraph.graph import END, START, StateGraph

from webmcp_forge_explorer.nodes import Deps, check, explore, finish, pick, plan, route
from webmcp_forge_explorer.state import ExplorerState

# Each task takes three graph steps (pick, explore, check). Budgets and the task caps end a run
# long before this; LangGraph's default of 25 would stop after about 7 tasks.
GRAPH_RECURSION_LIMIT = 10_000


def build_graph(deps: Deps, checkpointer=None):
    async def plan_node(state: ExplorerState) -> dict:
        return await plan(state, deps)

    async def explore_node(state: ExplorerState) -> dict:
        return await explore(state, deps)

    graph = StateGraph(ExplorerState)
    graph.add_node("plan", plan_node)
    graph.add_node("pick", lambda state: pick(state, deps))
    graph.add_node("explore", explore_node)
    graph.add_node("check", lambda state: check(state, deps))
    graph.add_node("finish", lambda state: finish(state, deps))
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "pick")
    graph.add_conditional_edges("pick", route, {"explore": "explore", "finish": "finish"})
    graph.add_edge("explore", "check")
    graph.add_edge("check", "pick")
    graph.add_edge("finish", END)
    return graph.compile(checkpointer=checkpointer).with_config(
        recursion_limit=GRAPH_RECURSION_LIMIT)
