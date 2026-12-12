"""Transparent rules-based local responses."""

from __future__ import annotations

import ast
import operator
import re

from core.router import Intent, recognize_intent
from memory.manager import MemoryManager

_OPERATORS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
    ast.USub: operator.neg,
    ast.UAdd: operator.pos,
}


def safe_calculate(expression: str) -> int | float:
    expression = expression.replace("^", "**").replace(",", "")
    if len(expression) > 100:
        raise ValueError("That calculation is too long.")
    tree = ast.parse(expression, mode="eval")

    def evaluate(node: ast.AST) -> int | float:
        if isinstance(node, ast.Expression):
            return evaluate(node.body)
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            if abs(node.value) > 10**15:
                raise ValueError("That number is outside my safe calculation range.")
            return node.value
        if isinstance(node, ast.BinOp) and type(node.op) in _OPERATORS:
            left, right = evaluate(node.left), evaluate(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) > 10:
                raise ValueError("That exponent is too large.")
            result = _OPERATORS[type(node.op)](left, right)
            if isinstance(result, (int, float)) and abs(result) > 10**15:
                raise ValueError("That result is outside my safe calculation range.")
            return result
        if isinstance(node, ast.UnaryOp) and type(node.op) in _OPERATORS:
            return _OPERATORS[type(node.op)](evaluate(node.operand))
        raise ValueError("I can only calculate basic arithmetic.")

    result = evaluate(tree)
    if not isinstance(result, (int, float)) or not float(result) == float(result):
        raise ValueError("That calculation did not produce a finite number.")
    return result


class OfflineBrain:
    def __init__(self, memory: MemoryManager, status_provider=None):
        self.memory = memory
        self.status_provider = status_provider or (lambda: "I am running locally.")

    def reply(self, message: str) -> tuple[str, str]:
        intent = recognize_intent(message)
        try:
            return self._respond(intent, message), intent.name
        except (ValueError, SyntaxError, ZeroDivisionError, OverflowError):
            return "I couldn't safely evaluate that. Try a basic expression such as `12 * (4 + 3)`.", intent.name

    def _respond(self, intent: Intent, message: str) -> str:
        if intent.name == "remember":
            fact = self.memory.remember(intent.value)
            return f"Got it. I saved that locally as memory `{fact['id'][:8]}`."
        if intent.name == "forget":
            removed = self.memory.forget(intent.value)
            if removed:
                return f"Done. I removed {removed} matching memory item(s)."
            return "I couldn't find a matching memory to remove."
        if intent.name == "recall":
            facts = self.memory.recall(intent.value)
            if not facts:
                return "I don't have a saved memory that matches that yet."
            return "Here's what I have saved:\n" + "\n".join(f"- {fact['text']}" for fact in facts)
        if intent.name == "calculate":
            answer = safe_calculate(intent.value)
            return f"{intent.value} = {answer}"
        if intent.name == "help":
            return (
                "I work offline for greetings, basic arithmetic, diagnostics, and explicit memory "
                "commands such as `remember ...`, `recall ...`, and `forget ...`. I can also use "
                "configured language models, research the web, and work with confirmed files in "
                "the scoped workspace. Those features are separate and optional. My offline chat "
                "is rules-based, not a general language model."
            )
        if intent.name == "status":
            return self.status_provider()
        if intent.name == "greeting":
            if intent.value == "sw":
                return "Habari! HUNT-AI hapa—inafanya kazi kwenye kifaa hiki. Tunaendeleaje?"
            if intent.value == "lg":
                return "Gyebale! HUNT-AI ndi wano—ndi ku kyuma kino. Tuyambe ki?"
            return "Hey. HUNT-AI here—running locally and ready. What are we working on?"
        if intent.name == "thanks":
            return "Karibu! Nipo hapa nikusaidie." if intent.value == "sw" else "Kale, ndi wano okuyamba."
        memories = self.memory.recall(message)
        if memories:
            return "From your local memory:\n" + "\n".join(
                f"- {fact['text']}" for fact in memories
            )
        return (
            "I’m here. My offline brain is rules-based, so I may not understand open-ended requests "
            "like a full language model would. Try a calculation, `help`, or a memory command, or "
            "explicitly enable a configured local/online model for broader language understanding."
        )

