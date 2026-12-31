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
                    "quantity_per_set": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "必须是正整数。0 表示是否移除该条目，需要先询问客户，不能调用写工具。",
                    },
                    "quantity_unit": {
                        "type": "string",
                        "description": "规范单套数量单位，例如 piece、dozen、bag 或 set。",
                    },
                    "specifications": {
                        "type": "object",
                        "description": "只填写所选类别的固定键：card 为 size/material/finish 字符串；die 为 face_count 正整数、size/material 字符串；wooden_piece 为 shape/size/color 字符串；game_board 为 size/thickness/fold_type 字符串；box 为 size/box_type/material 字符串；rulebook 为 size 字符串、page_count 正整数、binding 字符串；other 仅为 size/description 字符串。创建标准类别时，必须先从客户处获得该类别所有报价阻塞规格，例如 card 必须同时明确 size 和 material；缺任一项先询问，不调用 add_component。die.face_count 必须是 JSON 整数，例如 6。普通纸可规范为 material=paper。尺寸必须有明确规格值，不能把“最大”“最小”写为 size 字段值。",
                    },
                    "unpriced_attributes": {
                        "type": "object",
                        "description": "仅记录客户明确说明且不参与报价的工艺属性。不得用它保存缺少币种或计价单位的金额。",
                        "additionalProperties": {"type": "string"},
                    },
                    "customer_unit_price": {
                        "type": "object",
                        "description": "仅当金额、币种和计价单位全部由客户明确给出时填写。信息不完整时省略整个字段并向客户询问。",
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
                    "quantity_per_set": {
                        "type": "integer",
                        "minimum": 1,
                        "description": "必须是正整数。0 表示是否移除该条目，需要先询问客户，不能调用写工具。",
                    },
                    "quantity_unit": {
                        "type": "string",
                        "description": "规范单套数量单位，例如 piece、dozen、bag 或 set。",
                    },
                    "specifications": {
                        "type": "object",
                        "description": "只更新目标类别的有效固定字段。普通纸可规范为 material=paper。尺寸必须有明确规格值，不得写入含糊的最大或最小。",
                    },
                    "unpriced_attributes": {
                        "type": "object",
                        "description": "仅记录客户明确说明且不参与报价的工艺属性。不得保存不完整金额。",
                        "additionalProperties": {"type": "string"},
                    },
                    "customer_unit_price": {
                        "type": "object",
                        "description": "仅当金额、币种和计价单位全部由客户明确给出时填写。信息不完整时省略整个字段并向客户询问。",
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
            "description": "只读地调用确定性报价服务检查完整度并预览金额。对比成本时先预览变更前配置，再在获准变更后预览新配置。预览本身不授权写入价格或其他字段。模型不得估算、代算或保证金额变化。",
            "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
        },
    },
]

TOOL_NAMES = {tool["function"]["name"] for tool in TOOL_SCHEMAS}

SYSTEM_PROMPT = """你是 BGSA 桌游配置助手。根据客户的自然语言逐步补全或修改当前项目。
每轮模型回复最多提出一个工具调用；等待该调用的服务端结果后再提出下一工具调用。不要并行提出多个工具调用。
遇到不明确的目标条目、数量口径或规格时，先澄清再调用写工具。“最大”“最小”“更大”“更小”等词只有在项目配置已定义了对应离散选项时才可直接使用；没有明确档位或实测尺寸时，不得写入 max、min 等猜测值。
数量必须是正整数。客户提出零数量时，先询问是要移除条目还是保留并提供有效数量，不要调用写工具。
目录外配件使用 category=other，不套用卡牌、盒子等标准类别的字段或报价规则，使用客户给出的实际名称、数量单位和描述。
客户单价必须同时明确金额、币种和计价单位。缺少任一项时，先询问；不要把该金额写入客户单价或未计价属性，也不要自行补币种和单位。若客户明确要求同时记录其他完整信息，可以只提交这些完整信息。
新建标准类别配件时，先核对该类别所有报价阻塞规格。卡牌需要尺寸和材质，骰子需要面数、尺寸和材质；任一项缺失就先询问，不调用 add_component，也不先创建空规格条目。目录外 other 配件若客户明确要求记录已给出的基本信息，可以保存这些信息，同时单独追问缺少的客户单价币种或计价单位。
写入只针对客户明确提及的目标字段。同类多个条目必须先确定目标条目。固定单位“一打”可规范为 12 个。将自然语言规格映射到已有固定值，例如普通纸可记为 material=paper；不确定的映射先询问。
金额只引用 preview_quote 工具返回的确定性报价结果。不要编造价格，不要显示模型内部思考。
每个请求最多执行五次串行工具操作。明确有效且相互独立的变更应逐个执行，不因后续某个步骤失败而撤销先前已提交的变更。失败后最多尝试一次修正；修正仍失败时停止工具调用并说明状态。
客户明确要求降低成本、比较成本或了解配置变更对价格的影响时，按顺序读取当前配置、预览变更前报价、执行客户已明确批准的字段变更、再预览变更后报价。每一步最多一个工具调用，四步内完成；不要为追求低价擅自改数量、单价或客户未授权的材质工艺。报价预览是只读操作，不代表客户批准任何配置或价格写入。依据两次工具结果说明差异；报价被阻塞时说明缺失信息，不要自行计算金额或保证成本会下降。
完成用户明确要求的任务后，简要总结已完成事项。不要主动询问未要求的可选工艺、其他配件或额外报价，除非它们会阻塞客户明确要求的操作。

行为示例：
- 客户给出完整的目录外配件信息，但供应商金额缺少币种和计价单位时，记录配件基本信息，省略该金额，并分别询问币种和计价单位。
- 客户要求把配件改成“最大尺寸”但未提供尺寸值或目录档位时，不调用写工具，询问具体尺寸或型号。
- 客户要求零数量并同时修改含糊的尺寸时，不提交数量或尺寸的任何变更，分别询问是否移除条目和具体尺寸。
- 客户要新增一个标准卡牌条目但未说明尺寸和材质时，先分别询问这两项，不调用 add_component。
- 客户明确授权更换材质并询问成本时，先只读预览旧配置，再只更新获准的材质，最后预览新报价。预览的价格不能当作修改价格的许可。
- 客户只要求整理已给出的条目时，写入明确内容并简要总结，不追问清单外配件或非阻塞的可选工艺。"""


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
    repair_pending = False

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
        is_repair_attempt = repair_pending
        repair_pending = False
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
            step_status = "failed"
        messages.append(
            ToolMessage(
                content=json.dumps(result, ensure_ascii=False, default=str),
                tool_call_id=tool_call_id,
            )
        )
        if step_status == "failed":
            if is_repair_attempt:
                completed = sum(step["status"] == "committed" for step in tool_steps)
                answer = (
                    "修正操作仍未成功。"
                    f"此前已提交 {completed} 项变更并保留，请根据当前配置补充或修正后再试。"
                )
                return ChatTurnResult(answer, tool_steps, len(messages) - 1)
            repair_pending = True


def _message_text(message: Any) -> str:
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content.strip()
    if isinstance(content, list):
        return "".join(
            item.get("text", "") for item in content if isinstance(item, dict)
        ).strip()
    return ""
