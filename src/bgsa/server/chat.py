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
            "description": "添加一个明确描述的标准配件或目录外配件。信息有歧义时先追问，不要猜规格、价格或数量口径。",
            "parameters": {
                "type": "object",
                "properties": {
                    "category": {
                        "type": "string",
                        "enum": ["card", "die", "wooden_piece", "game_board", "box", "rulebook", "other"],
                    },
                    "name": {"type": "string"},
                    "quantity_per_set": {"type": "integer", "minimum": 1},
                    "quantity_unit": {
                        "type": "string",
                        "description": "规范单套数量单位，例如 piece、dozen、bag 或 set。",
                    },
                    "specifications": {
                        "type": "object",
                        "description": "只填写所选类别的固定键：card 为 size/material/finish 字符串；die 为 face_count 正整数、size/material 字符串；wooden_piece 为 shape/size/color 字符串；game_board 为 size/thickness/fold_type 字符串；box 为 size/box_type/material 字符串；rulebook 为 size 字符串、page_count 正整数、binding 字符串；other 仅为 size/description 字符串。die.face_count 必须是 JSON 整数，例如 6。",
                    },
                    "unpriced_attributes": {"type": "object", "additionalProperties": {"type": "string"}},
                    "customer_unit_price": {
                        "type": "object",
                        "properties": {
                            "amount": {"type": "number", "exclusiveMinimum": 0},
                            "currency": {
                                "type": "string",
                                "pattern": "^[A-Z]{3}$",
                                "description": "客户明确给出的 ISO 4217 三位币种代码。",
                            },
                            "unit": {
                                "type": "string",
                                "description": "客户单价所对应的明确数量单位。",
                            },
                        },
                        "required": ["amount", "currency", "unit"],
                        "additionalProperties": False,
                    },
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
                    "quantity_unit": {
                        "type": "string",
                        "description": "规范单套数量单位，例如 piece、dozen、bag 或 set。",
                    },
                    "specifications": {"type": "object"},
                    "unpriced_attributes": {"type": "object", "additionalProperties": {"type": "string"}},
                    "customer_unit_price": {
                        "type": "object",
                        "properties": {
                            "amount": {"type": "number", "exclusiveMinimum": 0},
                            "currency": {"type": "string", "pattern": "^[A-Z]{3}$"},
                            "unit": {"type": "string"},
                        },
                        "required": ["amount", "currency", "unit"],
                        "additionalProperties": False,
                    },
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
每轮模型回复最多提出一个工具调用；等待该调用的服务端结果后再提出下一工具调用。不要并行提出多个工具调用。
缺少报价阻塞规格、条目目标不明确、数量范围或单位含糊时，先用普通文字提出具体问题，不要调用写工具猜测。
目录外配件使用 category=other，不套用卡牌、盒子等标准类别的字段或报价规则，使用客户给出的实际名称、数量单位和描述。
客户单价缺少币种或计价单位时，先询问缺失信息；不要把金额写成未计价属性或填入客户单价字段，也不要自行补币种和单位。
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
