"""A three-turn Microsoft AutoGen AgentChat team with typed JSON messages."""

import asyncio
import json
from autogen_agentchat.agents import BaseChatAgent
from autogen_agentchat.base import Response
from autogen_agentchat.messages import TextMessage
from autogen_agentchat.teams import RoundRobinGroupChat
from planner import read, plan, verify


class SurveyAgent(BaseChatAgent):
    def __init__(self, name, action):
        super().__init__(name, description="Field survey " + name)
        self.action = action

    @property
    def produced_message_types(self):
        return (TextMessage,)

    async def on_messages(self, messages, cancellation_token):
        if cancellation_token.is_cancelled():
            raise asyncio.CancelledError
        result = self.action(json.loads(messages[-1].content))
        return Response(chat_message=TextMessage(content=json.dumps(result), source=self.name))

    async def on_reset(self, cancellation_token):
        pass


async def team_run(packet):
    team = RoundRobinGroupChat([
        SurveyAgent("reader", read),
        SurveyAgent("planner", lambda data: [data, plan(data)]),
        SurveyAgent("verifier", lambda pair: verify(*pair)),
    ], max_turns=3)
    outcome = await team.run(task=json.dumps(packet))
    if outcome.messages[-1].source != "verifier":
        raise RuntimeError("Team ended without verification")
    return json.loads(outcome.messages[-1].content)


def run(packet):
    return asyncio.run(team_run(packet))
