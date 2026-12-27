"""CrewAI Flow with an independent verifier. No model provider required."""

from crewai.flow.flow import Flow, listen, start
from planner import read, plan, verify


class Survey(Flow):
    @start()
    def reader(self):
        return read(self.state["packet"])

    @listen(reader)
    def planner(self, data):
        return {"data": data, "answer": plan(data)}

    @listen(planner)
    def verifier(self, result):
        return verify(result["data"], result["answer"])


def run(packet):
    return Survey().kickoff(inputs={"packet": packet})
