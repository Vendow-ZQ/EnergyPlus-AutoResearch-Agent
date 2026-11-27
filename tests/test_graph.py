import unittest
from unittest.mock import Mock

from agent.research.graph import build_loop
from agent.research.loop import make_nodes, stream_python


class AgentLoopTest(unittest.TestCase):
    def setUp(self):
        self.action = {"kind": "tool", "name": "test_step", "arguments": {}}
        self.plan = Mock(return_value=self.action)
        self.execute = Mock(return_value={})
        self.observe = Mock(return_value={"summary": "继续", "goal_reached": False})
        self.graph = build_loop(plan=self.plan, execute=self.execute, observe=self.observe)

    def run_graph(self, goal="测试循环", max_rounds=3):
        return self.graph.invoke({"goal": goal, "max_rounds": max_rounds})

    def test_observation_informs_next_plan_then_goal_stops_loop(self):
        first_observation = {"summary": "第一轮结果", "goal_reached": False}
        self.observe.side_effect = [first_observation, {"summary": "完成", "goal_reached": True}]

        result = self.run_graph()

        self.assertEqual(result["stop_reason"], "goal_reached")
        self.assertEqual(result["rounds"], 2)
        self.assertIsNone(self.plan.call_args_list[0].args[0]["observation"])
        self.assertEqual(self.plan.call_args_list[1].args[0]["observation"], first_observation)
        self.assertEqual(self.execute.call_count, 2)

    def test_round_limit_prevents_another_plan_and_tool_call(self):
        result = self.run_graph(max_rounds=1)

        self.assertEqual(result["stop_reason"], "round_limit")
        self.assertEqual(result["rounds"], 1)
        self.plan.assert_called_once()
        self.execute.assert_called_once_with(self.action)

    def test_explicit_stop_does_not_call_tool(self):
        self.plan.return_value = {"kind": "stop", "reason": "需要新的输入"}

        result = self.run_graph()

        self.assertEqual(result["stop_reason"], "planner_stop")
        self.assertEqual(result["detail"], "需要新的输入")
        self.assertEqual(result["rounds"], 0)
        self.execute.assert_not_called()
        self.observe.assert_not_called()

    def test_invalid_input_does_not_enter_loop(self):
        for goal, max_rounds in ((" ", 1), ("目标", 0)):
            with self.subTest(goal=goal, max_rounds=max_rounds):
                result = self.run_graph(goal=goal, max_rounds=max_rounds)
                self.assertEqual(result["stop_reason"], "invalid_input")
                self.assertEqual(result["rounds"], 0)
        self.plan.assert_not_called()
        self.execute.assert_not_called()

    def test_invalid_plan_does_not_call_tool(self):
        self.plan.return_value = {"kind": "tool", "name": " ", "arguments": {}}

        result = self.run_graph()

        self.assertEqual(result["stop_reason"], "failed")
        self.assertIn("plan", result["detail"])
        self.execute.assert_not_called()

    def test_tool_error_stops_before_observation(self):
        self.execute.side_effect = RuntimeError("占位动作失败")

        result = self.run_graph()

        self.assertEqual(result["stop_reason"], "failed")
        self.assertIn("占位动作失败", result["detail"])
        self.assertEqual(result["rounds"], 1)
        self.observe.assert_not_called()

    def test_invalid_observation_stops_without_planning_again(self):
        self.observe.return_value = {"summary": "坏结果", "goal_reached": "false"}

        result = self.run_graph()

        self.assertEqual(result["stop_reason"], "failed")
        self.assertIn("goal_reached", result["detail"])
        self.plan.assert_called_once()

    def test_python_while_and_langgraph_agree_on_loop_steps(self):
        def plan(state):
            return {**self.action, "arguments": {"round": state["rounds"] + 1}}

        def execute(action):
            return action["arguments"]

        def observe(_action, result):
            return {"summary": "本轮完成", "goal_reached": result["round"] == 2}

        nodes = make_nodes(plan=plan, execute=execute, observe=observe)
        graph = build_loop(plan=plan, execute=execute, observe=observe)
        for goal, max_rounds in (("目标", 3), ("目标", 1), (" ", 3), ("目标", 0)):
            with self.subTest(goal=goal, max_rounds=max_rounds):
                inputs = {"goal": goal, "max_rounds": max_rounds}
                graph_steps = [step for updates in graph.stream(inputs, stream_mode="updates") for step in updates.items()]
                self.assertEqual(list(stream_python(inputs, nodes)), graph_steps)


if __name__ == "__main__":
    unittest.main()
