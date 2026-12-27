"""LangGraph state machine with separate extraction, planning and verification."""

from typing import TypedDict
from langgraph.graph import START, END, StateGraph
from planner import read, plan, verify


class State(TypedDict, total=False):
    packet: dict
    data: dict
    answer: dict
    checked: dict


def run(packet):
    graph = StateGraph(State)
    graph.add_node("reader", lambda s: {"data": read(s["packet"])})
    graph.add_node("planner", lambda s: {"answer": plan(s["data"])})
    graph.add_node("verifier", lambda s: {"checked": verify(s["data"], s["answer"])})
    graph.add_edge(START, "reader")
    graph.add_edge("reader", "planner")
    graph.add_edge("planner", "verifier")
    graph.add_edge("verifier", END)
    return graph.compile().invoke({"packet": packet})["checked"]
