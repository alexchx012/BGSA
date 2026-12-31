import json
from collections.abc import Callable
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage


MAX_TOOL_CALLS = 5

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "read_configuration",
            "description": "读取当前项目的生产套数、BOM 条目和报价缺项。",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "add_component",
            "description": "添加一个明确描述的标准配件。信息有歧义时先追问，不要猜规格或数量口径。",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": ["card", "die", "wooden_piece", "game_board", "box", "rulebook"],
                    },
                    "name": {"type": "string"},
                    "quantity_per_set": {"type": "integer", "minimum": 1},
                    "quantity_unit": {"type": "string", "enum": ["piece", "dozen"]},
                    "specifications": {"type": "object"},
                    "unpriced_attributes": {"type": "object", "additionalProperties": {"type": "string"}},
                },
                "required": ["category", "name", "quantity_per_set", "specifications"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_component",
            "description": "只更新指定条目中客户明确提出的字段。不要修改未提及的字段。",
            "parameters": {
                "type": "object",
                "properties": {
                    "entry_id": {"type": "string"},
                    "name": {"type": "string"},
                    "quantity_per_set": {"type": "integer", "minimum": 1},
                    "quantity_unit": {"type": "string", "enum": ["piece", "dozen"]},
                    "specifications": {"type": "object"},
                    "unpriced_attributes": {"type": "object", "additionalProperties": {"type": "string"}},
                },
                "required": ["entry_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "remove_component",
            "description": "仅在客户明确要求移除时，按稳定条目标识移除一个配件。",
            "parameters": {
                "type": "object",
                "properties": {"entry_id": {"type": "string"}},
                "required": ["entry_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "preview_quote",
            "description": "调用确定性报价服务检查报价完整度并预览金额。模型不得估算或补造金额。",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
]

TOOL_NAMES = {tool["function"]["name"] for tool in TOOL_SCHEMAS}

SYSTEM_PROMPT = """你是 BGSA 桌游配置助手。根据客户的自然语言逐步补全或修改当前项目。
缺少报价阻塞规格、条目目标不明确、数量范围或单位含糊时，先用普通文字提出具体问题，不要调用写工具猜测。
写入只针对客户明确提及的目标字段。同类多个条目必须先确定目标条目。固定单位“一打”可规范为 12 个。
金额只引用 preview_quote 工具返回的确定性报价结果。不要编造价格，不要显示模型内部思考。
每个请求最多执行五次串行工具操作。说明哪些变更已提交、哪些操作失败，以及需要客户补充什么信息。"""


class ChatTurnResult:
    def __init__(
        self,
        answer: str,
        tool_steps: list[dict[str, Any]],
        message_count: int,
        failed: bool = False,
    ):
        self.answer = answer
        self.tool_steps = tool_steps
        self.message_count = message_count
        self.failed = failed


def run_chat_turn(
    model: Any,
    history: list[dict[str, str]],
    user_message: str,
    execute_tool: Callable[[str, dict[str, Any], int], tuple[Any, bool]],
) -> ChatTurnResult:
    messages = [SystemMessage(content=SYSTEM_PROMPT)]
    messages.extend(
        HumanMessage(content=item["content"])
        if item["role"] == "user"
        else AIMessage(content=item["content"])
        for item in history
    )
    messages.append(HumanMessage(content=user_message))
    model_with_tools = model.bind_tools(
        TOOL_SCHEMAS, tool_choice="auto", parallel_tool_calls=False
    )
    tool_steps: list[dict[str, Any]] = []
    tool_count = 0

    while True:
        try:
            response = model_with_tools.invoke(messages)
        except Exception:
            completed = sum(step["status"] == "committed" for step in tool_steps)
            answer = (
                f"AI 服务中断。此前已提交 {completed} 项变更并保留在服务端，请检查当前配置后继续。"
            )
            return ChatTurnResult(answer, tool_steps, len(messages) - 1, failed=True)
        calls = list(getattr(response, "tool_calls", []) or [])
        messages.append(response)
        if not calls:
            return ChatTurnResult(_message_text(response), tool_steps, len(messages) - 1)
        if len(calls) > 1:
            completed = sum(step["status"] == "committed" for step in tool_steps)
            answer = (
                "模型一次提出多个并行操作，服务端未执行这组操作。"
                f"此前已提交 {completed} 项变更，请重新描述一个明确的修改。"
            )
            return ChatTurnResult(answer, tool_steps, len(messages) - 1)

        if tool_count >= MAX_TOOL_CALLS:
            answer = "本次请求已达到五次工具操作上限。此前已提交的变更已保留，请检查当前配置后继续。"
            return ChatTurnResult(answer, tool_steps, len(messages) - 1)

        tool_count += 1
        call = calls[0]
        tool_name = call.get("name", "")
        tool_call_id = call.get("id", f"tool-{tool_count}")
        arguments = call.get("args", {})
        try:
            if tool_name not in TOOL_NAMES or not isinstance(arguments, dict):
                raise ValueError("工具名称或参数无效")
            result, committed = execute_tool(tool_name, arguments, tool_count)
            if isinstance(result, dict) and "error" in result:
                step_status = "failed"
            else:
                step_status = "committed" if committed else "completed"
            tool_steps.append(
                {"tool": tool_name, "status": step_status}
            )
        except Exception:
            result = {
                "error": "tool_operation_failed",
                "message": "操作未完成，请检查当前配置后重试。",
            }
            tool_steps.append({"tool": tool_name or "unknown", "status": "failed"})
        messages.append(
            ToolMessage(
                content=json.dumps(result, ensure_ascii=False, default=str),
                tool_call_id=tool_call_id,
            )
        )


def _message_text(message: Any) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return "".join(
            item.get("text", "") for item in content if isinstance(item, dict)
        ).strip()
    return ""
