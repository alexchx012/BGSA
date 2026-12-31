import json
from decimal import Decimal, InvalidOperation

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFormLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QScrollArea,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QToolBar,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    CheckBox,
    ComboBox,
    LineEdit,
    PrimaryPushButton,
    PushButton,
    TextEdit,
)

from bgsa.client.api import ApiError
from bgsa.client.settings import CLIENT_VERSION, TEST_BUILD_LABEL
from bgsa.client.workbench import ProjectWorkspace


class WorkbenchWindow(QMainWindow):
    specification_labels = {
        "size": "尺寸",
        "material": "材质",
        "finish": "表面工艺",
        "face_count": "面数",
        "shape": "形状",
        "color": "颜色",
        "thickness": "厚度",
        "fold_type": "折叠方式",
        "box_type": "盒型",
        "page_count": "页数",
        "binding": "装订方式",
        "description": "描述",
    }

    category_labels = {
        "卡牌": "card",
        "骰子": "die",
        "木质配件": "wooden_piece",
        "游戏板": "game_board",
        "包装盒": "box",
        "规则书": "rulebook",
        "其他配件": "other",
    }

    def __init__(self, workspace: ProjectWorkspace):
        super().__init__()
        self.workspace = workspace
        self._loading_form = False
        self.project_ids: list[str] = []
        self.setWindowTitle(f"BGSA 桌游配置助手 · v{CLIENT_VERSION} · {TEST_BUILD_LABEL}")
        self.resize(980, 680)
        self._build_toolbar()
        self._build_pages()
        self._connect_local_draft_signals()
        self._refresh_projects()

    def _build_toolbar(self) -> None:
        toolbar = QToolBar("项目工具栏", self)
        toolbar.setMovable(False)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, toolbar)

        toolbar.addWidget(QLabel("配置项目"))
        self.project_selector = ComboBox()
        self.project_selector.setMinimumWidth(260)
        self.project_selector.currentIndexChanged.connect(self._select_project)
        toolbar.addWidget(self.project_selector)

        self.create_button = PushButton("＋ 新建")
        self.create_button.clicked.connect(self._create_project)
        toolbar.addWidget(self.create_button)

        self.access_key_button = PushButton("使用客户访问密钥")
        self.access_key_button.clicked.connect(self._switch_subject)
        toolbar.addWidget(self.access_key_button)

        self.pending_operation_button = PushButton("恢复待确认操作")
        self.pending_operation_button.clicked.connect(self._recover_pending_operation)
        toolbar.addWidget(self.pending_operation_button)

        self.switch_subject_button = PushButton("切换访问主体")
        self.switch_subject_button.clicked.connect(self._switch_subject)
        toolbar.addWidget(self.switch_subject_button)

    def _build_pages(self) -> None:
        host = QWidget(self)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(36, 30, 36, 24)
        self.connection_status_label = QLabel()
        self.connection_status_label.setWordWrap(True)
        layout.addWidget(self.connection_status_label)
        self.pages = QTabWidget()
        self.pages.addTab(self._build_project_page(), "项目概览")
        self.pages.addTab(self._build_bom_page(), "配件清单与规格")
        self.pages.addTab(self._build_chat_page(), "AI 配置对话")
        self.pages.addTab(self._build_changes_page(), "配置变更记录")
        self.pages.addTab(self._build_quote_page(), "报价与历史")
        layout.addWidget(self.pages)
        self.setCentralWidget(host)
        self.statusBar().showMessage(f"已连接 · {TEST_BUILD_LABEL}")

    def _connect_local_draft_signals(self) -> None:
        for widget in (
            self.name_input,
            self.brief_input,
            self.chat_input,
            self.production_set_count_input,
            self.component_name_input,
            self.component_quantity_input,
            self.component_specifications_input,
            self.component_attributes_input,
            self.component_unit_input,
            self.customer_price_input,
            self.quote_unit_input,
        ):
            widget.textChanged.connect(self._save_local_draft)
        for widget in (
            self.component_category,
            self.component_unit,
            self.customer_price_currency,
        ):
            widget.currentTextChanged.connect(self._save_local_draft)
        self.exclude_from_quote_input.toggled.connect(self._save_local_draft)

    def _build_project_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        heading = QLabel("配置项目")
        heading.setObjectName("Heading")
        layout.addWidget(heading)
        layout.addWidget(
            QLabel("项目列表和已提交内容由服务端保存，重启后会从当前访问主体重新载入。")
        )

        form = QFormLayout()
        self.name_input = LineEdit()
        self.name_input.setPlaceholderText("例如：群岛探险")
        self.brief_input = TextEdit()
        self.brief_input.setPlaceholderText("记录当前已提交的需求摘要")
        self.brief_input.setMinimumHeight(220)
        self.local_draft_label = QLabel("本机加密草稿尚未提交到服务端")
        self.local_draft_label.setStyleSheet("color: #6b7280")
        form.addRow("项目名称", self.name_input)
        form.addRow("需求摘要", self.brief_input)
        form.addRow("本机草稿", self.local_draft_label)
        layout.addSpacing(24)
        layout.addLayout(form)

        self.save_button = PrimaryPushButton("保存到服务端")
        self.save_button.clicked.connect(self._save_project)
        layout.addWidget(self.save_button, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch(1)
        return page

    def _build_chat_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.addWidget(
            QLabel("AI 只会提交明确的字段修改。缺项或数量范围不清时会先询问。")
        )
        self.chat_privacy_notice = QLabel(
            "首次发送前请确认：项目、对话、BOM、变更和报价会保存在服务端供恢复；"
            "本次消息及处理所需的项目上下文会发送给 DeepSeek。管理员只会看到访问主体、"
            "项目和报价概要，以及操作状态、模型/工具名称、轮次、耗时和标准错误码。"
            "AI 诊断在线保留七天后清理。需要删除访问主体或单个项目时，请联系管理员走受控删除流程。"
            "第三方模型服务的留存以其自身政策为准。"
        )
        self.chat_privacy_notice.setWordWrap(True)
        layout.addWidget(self.chat_privacy_notice)
        self.chat_privacy_acknowledgement = CheckBox("我已阅读并知悉上述数据处理说明")
        layout.addWidget(self.chat_privacy_acknowledgement)
        self.chat_history = TextEdit()
        self.chat_history.setReadOnly(True)
        layout.addWidget(self.chat_history, 1)
        self.chat_input = TextEdit()
        self.chat_input.setPlaceholderText("描述你要补充或修改的配件信息")
        self.chat_input.setMaximumHeight(110)
        layout.addWidget(self.chat_input)
        self.send_chat_button = PrimaryPushButton("发送消息")
        self.send_chat_button.clicked.connect(self._send_chat_message)
        layout.addWidget(self.send_chat_button, alignment=Qt.AlignmentFlag.AlignLeft)
        return page

    def _build_quote_page(self) -> QWidget:
        page = QTabWidget(self)
        quote_page = QWidget(page)
        layout = QVBoxLayout(quote_page)
        self.quote_status_label = QLabel("选择配置项目后查看报价状态。")
        self.quote_status_label.setWordWrap(True)
        layout.addWidget(self.quote_status_label)
        self.quote_rule_version_label = QLabel("当前报价规则版本：simulated-v1")
        self.quote_rule_version_label.setWordWrap(True)
        layout.addWidget(self.quote_rule_version_label)

        self.preview_quote_button = PrimaryPushButton("预览报价")
        self.preview_quote_button.clicked.connect(self._preview_quote)
        layout.addWidget(self.preview_quote_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.confirm_quote_button = PushButton("确认并保存报价")
        self.confirm_quote_button.clicked.connect(self._confirm_quote)
        self.confirm_quote_button.setEnabled(False)
        layout.addWidget(self.confirm_quote_button, alignment=Qt.AlignmentFlag.AlignLeft)

        self.quote_history_table = QTableWidget(0, 5)
        self.quote_history_table.setHorizontalHeaderLabels(
            ["报价时间", "规则版本", "整批总价", "平均单套价", "状态"]
        )
        self.quote_history_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.quote_history_table.itemSelectionChanged.connect(self._show_selected_quote)
        layout.addWidget(QLabel("当前报价与历史报价"))
        layout.addWidget(self.quote_history_table, 1)

        self.quote_detail_table = QTableWidget(0, 8)
        self.quote_detail_table.setHorizontalHeaderLabels(
            [
                "配件",
                "总数量",
                "基础 / 折后单价",
                "规格系数",
                "阶梯依据",
                "开机费",
                "条目金额",
                "报价假设",
            ]
        )
        self.quote_detail_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(QLabel("报价明细"))
        layout.addWidget(self.quote_detail_table, 2)
        self.displayed_quotes: list[dict] = []
        page.addTab(quote_page, "当前报价与历史")
        page.addTab(self._build_quote_options_page(page), "三档方案")
        return page

    def _build_quote_options_page(self, parent: QWidget) -> QWidget:
        scroll_area = QScrollArea(parent)
        scroll_area.setWidgetResizable(True)
        page = QWidget(scroll_area)
        layout = QVBoxLayout(page)
        layout.addWidget(
            QLabel(
                "系统按当前发布规则确定性计算三档金额。勾选的规格会作为硬性要求保留，"
                "方案差异不代表未经验证的品质承诺。"
            )
        )
        budget_form = QFormLayout()
        self.option_budget_input = LineEdit()
        self.option_budget_input.setPlaceholderText("可留空，例如 12000.00")
        budget_form.addRow("整批预算（元）", self.option_budget_input)
        layout.addLayout(budget_form)

        layout.addWidget(QLabel("勾选不得被方案更改的当前规格"))
        self.option_constraints_table = QTableWidget(0, 5)
        self.option_constraints_table.setHorizontalHeaderLabels(
            ["条目标识", "配件", "规格字段", "当前值", "硬性要求"]
        )
        self.option_constraints_table.setColumnHidden(0, True)
        self.option_constraints_table.setMaximumHeight(170)
        self.option_constraints_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.option_constraints_table)

        self.preview_options_button = PrimaryPushButton("比较经济、标准和精品方案")
        self.preview_options_button.clicked.connect(self._preview_quote_options)
        layout.addWidget(self.preview_options_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.quote_options_table = QTableWidget(0, 6)
        self.quote_options_table.setHorizontalHeaderLabels(
            ["方案", "平均单套价", "整批总价", "相对标准差额", "差价说明", "预算"]
        )
        self.quote_options_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.quote_options_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.quote_options_table.itemSelectionChanged.connect(self._show_selected_quote_option)
        self.quote_options_table.setMinimumHeight(145)
        layout.addWidget(self.quote_options_table)
        self.quote_option_details = TextEdit()
        self.quote_option_details.setReadOnly(True)
        self.quote_option_details.setPlaceholderText("选择一个方案以查看规格差异及建议理由")
        self.quote_option_details.setMaximumHeight(120)
        layout.addWidget(self.quote_option_details)
        self.accept_budget_conflict_checkbox = CheckBox("我已了解超出预算，仍要应用该方案")
        self.accept_budget_conflict_checkbox.setEnabled(False)
        layout.addWidget(self.accept_budget_conflict_checkbox)
        self.apply_quote_option_button = PushButton("预览后应用所选方案并保存报价")
        self.apply_quote_option_button.clicked.connect(self._apply_selected_quote_option)
        self.apply_quote_option_button.setEnabled(False)
        layout.addWidget(self.apply_quote_option_button, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch(1)
        scroll_area.setWidget(page)
        return scroll_area

    def _build_bom_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)

        production_form = QFormLayout()
        self.production_set_count_input = LineEdit()
        self.production_set_count_input.setPlaceholderText("正整数")
        production_form.addRow("生产套数", self.production_set_count_input)
        layout.addLayout(production_form)
        self.save_production_count_button = PushButton("保存生产套数")
        self.save_production_count_button.clicked.connect(self._save_production_count)
        layout.addWidget(self.save_production_count_button, alignment=Qt.AlignmentFlag.AlignLeft)

        self.bom_table = QTableWidget(0, 7)
        self.bom_table.setHorizontalHeaderLabels(
            ["条目标识", "配件类别", "配件名称", "规格", "单套数量", "总数量", "计价状态"]
        )
        self.bom_table.setColumnHidden(0, True)
        self.bom_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.bom_table.itemSelectionChanged.connect(self._load_selected_component)
        layout.addWidget(self.bom_table, 1)

        component_form = QFormLayout()
        self.component_category = ComboBox()
        for category in self.category_labels:
            self.component_category.addItem(category)
        self.component_name_input = LineEdit()
        self.component_quantity_input = LineEdit()
        self.component_quantity_input.setPlaceholderText("正整数")
        self.component_unit = ComboBox()
        self.component_unit.addItems(["个", "打"])
        self.component_specifications_input = TextEdit()
        self.component_specifications_input.setPlaceholderText('{"size": "standard"}')
        self.component_specifications_input.setMaximumHeight(82)
        self.component_attributes_input = TextEdit()
        self.component_attributes_input.setPlaceholderText('{"custom_finish": "foil"}')
        self.component_attributes_input.setMaximumHeight(65)
        self.component_unit_input = LineEdit()
        self.component_unit_input.setText("piece")
        self.component_unit_input.setPlaceholderText("piece、box 等")
        self.customer_price_input = LineEdit()
        self.customer_price_input.setPlaceholderText("客户明确提供时填写，例如 0.08")
        self.customer_price_currency = ComboBox()
        self.customer_price_currency.addItem("CNY")
        self.quote_unit_input = LineEdit()
        self.quote_unit_input.setPlaceholderText("单价适用单位，例如 piece")
        self.quote_unit_input.setText("piece")
        self.exclude_from_quote_input = CheckBox("客户明确同意从本次报价排除")
        component_form.addRow("配件类别", self.component_category)
        component_form.addRow("配件名称", self.component_name_input)
        component_form.addRow("单套数量", self.component_quantity_input)
        component_form.addRow("数量单位", self.component_unit)
        component_form.addRow("标准规格", self.component_specifications_input)
        component_form.addRow("未计价自定义属性", self.component_attributes_input)
        component_form.addRow("其他配件单位", self.component_unit_input)
        component_form.addRow("客户提供单价", self.customer_price_input)
        component_form.addRow("单价币种", self.customer_price_currency)
        component_form.addRow("单价单位", self.quote_unit_input)
        component_form.addRow("报价排除确认", self.exclude_from_quote_input)
        self._update_other_component_fields(self.component_category.currentText())
        self.component_category.currentTextChanged.connect(self._update_other_component_fields)
        layout.addLayout(component_form)

        self.reload_bom_button = PushButton("从服务端重新加载")
        self.reload_bom_button.clicked.connect(self._reload_bom)
        self.add_component_button = PushButton("添加配件条目")
        self.add_component_button.clicked.connect(self._create_component)
        self.save_component_button = PrimaryPushButton("保存所选条目")
        self.save_component_button.clicked.connect(self._save_component)
        self.remove_component_button = PushButton("明确移除所选条目")
        self.remove_component_button.clicked.connect(self._remove_component)
        for button in (
            self.reload_bom_button,
            self.add_component_button,
            self.save_component_button,
            self.remove_component_button,
        ):
            layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
        return page

    def _build_changes_page(self) -> QWidget:
        page = QWidget(self)
        layout = QVBoxLayout(page)
        self.changes_table = QTableWidget(0, 4)
        self.changes_table.setHorizontalHeaderLabels(
            ["版本", "时间", "字段前后值", "撤销来源"]
        )
        self.changes_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        layout.addWidget(self.changes_table)
        self.undo_change_button = PushButton("撤销所选变更")
        self.undo_change_button.clicked.connect(self._undo_selected_change)
        layout.addWidget(self.undo_change_button, alignment=Qt.AlignmentFlag.AlignLeft)
        return page

    def _refresh_projects(self) -> None:
        previous_loading_state = self._loading_form
        self._loading_form = True
        current_id = (
            self.workspace.current_project["project_id"]
            if self.workspace.current_project
            else None
        )
        self.project_selector.blockSignals(True)
        self.project_selector.clear()
        self.project_ids.clear()
        selected_index = -1
        for index, project in enumerate(self.workspace.projects):
            label = f"{project['name']}（离线缓存）" if project.get("offline_cache") else project["name"]
            self.project_selector.addItem(label)
            self.project_ids.append(project["project_id"])
            if project["project_id"] == current_id:
                selected_index = index
        self.project_selector.setCurrentIndex(selected_index)
        self.project_selector.blockSignals(False)
        writable = not self.workspace.offline and self.workspace.write_block_reason is None
        has_project = self.workspace.current_project is not None
        self.save_button.setEnabled(has_project and writable)
        self.preview_quote_button.setEnabled(has_project and writable)
        self.create_button.setEnabled(writable)
        self.add_component_button.setEnabled(writable)
        self.save_component_button.setEnabled(writable)
        self.remove_component_button.setEnabled(writable)
        self.save_production_count_button.setEnabled(writable)
        self.send_chat_button.setEnabled(writable)
        self.undo_change_button.setEnabled(writable)
        if self.workspace.write_block_reason == "client_api_incompatible":
            self.connection_status_label.setText(
                "客户端与服务端 API 版本不兼容。已保留本机内容并阻止所有写入，请获取匹配的客户端版本。"
            )
        elif self.workspace.offline:
            cached_version = (
                self.workspace.current_project.get("version", "未知")
                if self.workspace.current_project
                else "未知"
            )
            self.connection_status_label.setText(
                f"连接不可用（{self.workspace.offline_reason}）。当前显示的是上次已知缓存版本 {cached_version}，"
                "并非服务端最新数据。本机未提交草稿已使用当前 Windows 用户 DPAPI 加密保存。"
            )
        elif self.workspace.write_block_reason == "subject_session_revoked":
            self.connection_status_label.setText(
                "当前访问会话已失效，所有写入已暂停。请重新授权后继续。"
            )
        else:
            self.connection_status_label.setText(f"已连接 · {TEST_BUILD_LABEL}")
        self.preview_options_button.setEnabled(has_project and writable)
        self.confirm_quote_button.setEnabled(False)
        self._show_bom(self.workspace.bom)
        self._show_chat()
        self._refresh_changes()
        self._show_quotes()
        if self.workspace.current_project:
            self._show_project(self.workspace.current_project)
        else:
            self._loading_form = True
            self.name_input.clear()
            self.brief_input.clear()
            self.chat_input.clear()
            self.local_draft_label.setText("选择项目后可保存本机草稿")
        self._loading_form = previous_loading_state

    def _select_project(self, index: int) -> None:
        if index < 0:
            return
        project_id = self.project_ids[index]
        try:
            project = self.workspace.select_project(project_id)
        except ApiError as error:
            self.statusBar().showMessage(_error_message(error))
            return
        self._show_project(project)
        self._show_bom(self.workspace.bom)
        self._show_chat()
        self._refresh_changes()
        self._show_quotes()
        writable = not self.workspace.offline and self.workspace.write_block_reason is None
        self.save_button.setEnabled(writable)
        self.preview_quote_button.setEnabled(writable)
        self.preview_options_button.setEnabled(writable)

    def _create_project(self) -> None:
        previous_project_id = (
            self.workspace.current_project["project_id"]
            if self.workspace.current_project is not None
            else None
        )
        name = self.name_input.text().strip()
        if not name:
            name = f"我的配置项目 {len(self.workspace.projects) + 1}"
        try:
            self.workspace.create_project(name, self.brief_input.toPlainText())
        except ApiError as error:
            self.statusBar().showMessage(_error_message(error))
            return
        if previous_project_id is not None:
            self.workspace.clear_draft(previous_project_id)
        self._refresh_projects()
        self.statusBar().showMessage("配置项目已提交到服务端")

    def _save_project(self) -> None:
        name = self.name_input.text()
        content = {"brief": self.brief_input.toPlainText()}
        if not self._run_versioned_edit(
            lambda version: self.workspace.save_project(name, content, version),
            "项目内容已保存到服务端",
        ):
            return
        self._refresh_projects()
        self._refresh_changes()
        self._show_quotes()

    def _reload_bom(self) -> None:
        try:
            self.workspace.reload_bom()
        except ApiError as error:
            self.statusBar().showMessage(_error_message(error))
            return
        self._show_bom(self.workspace.bom)
        self._show_quotes()
        self.statusBar().showMessage("配件清单已从服务端重新加载")

    def _send_chat_message(self) -> None:
        if not self.chat_privacy_acknowledgement.isChecked():
            self.statusBar().showMessage("首次发送前请先阅读并确认数据处理说明")
            return
        message = self.chat_input.toPlainText().strip()
        if not message:
            self.statusBar().showMessage("请先输入配置需求或修改内容")
            return
        try:
            result = self.workspace.send_chat_message(message)
        except ApiError as error:
            self.statusBar().showMessage(_error_message(error))
            return
        self.chat_input.clear()
        self._refresh_projects()
        self._show_chat()
        self._show_project(self.workspace.current_project)
        tool_count = len(result.get("tool_steps", []))
        if result.get("failed"):
            self.statusBar().showMessage("AI 服务未完成，消息和已提交变更已保存")
        elif any(step["status"] == "failed" for step in result.get("tool_steps", [])):
            self.statusBar().showMessage("部分工具操作未完成，已提交的变更仍保留")
        else:
            self.statusBar().showMessage(f"消息已保存，完成 {tool_count} 项工具操作")

    def _show_chat(self) -> None:
        if not hasattr(self, "chat_history"):
            return
        self.chat_history.setPlainText(
            "\n\n".join(
                f"{'你' if message['role'] == 'user' else 'AI'}\n{message['content']}"
                for message in self.workspace.chat_messages
            )
        )

    def _save_production_count(self) -> None:
        try:
            count = self._positive_integer(self.production_set_count_input.text())
        except ValueError as error:
            self.statusBar().showMessage(f"生产套数无效：{error}")
            return
        if not self._run_versioned_edit(
            lambda version: self.workspace.update_production_set_count(count, version),
            "生产套数及配件总数量已保存到服务端",
        ):
            return
        self._show_bom(self.workspace.bom)
        self._refresh_changes()
        self._show_quotes()
        self.workspace.clear_draft_field("production_set_count")

    def _create_component(self) -> None:
        try:
            quantity = self._positive_integer(self.component_quantity_input.text())
            component = self._component_payload(quantity)
        except (ValueError, json.JSONDecodeError) as error:
            self.statusBar().showMessage(f"配件信息无效：{error}")
            return
        if not self._run_versioned_edit(
            lambda version: self.workspace.create_component(component, version),
            "配件条目已保存到服务端",
        ):
            return
        self._show_bom(self.workspace.bom)
        self._refresh_changes()
        self._show_quotes()
        self.workspace.clear_draft_field("component")

    def _save_component(self) -> None:
        row = self.bom_table.currentRow()
        if row < 0:
            self.statusBar().showMessage("请先选择要编辑的配件条目")
            return
        try:
            quantity = self._positive_integer(self.component_quantity_input.text())
            entry_id = self.bom_table.item(row, 0).text()
            selected_component = next(
                component for component in self.workspace.bom["items"]
                if component["entry_id"] == entry_id
            )
            selected_category = self.category_labels[self.component_category.currentText()]
            if selected_category != selected_component["category"]:
                raise ValueError("配件类别不可直接修改，请添加新条目后再移除旧条目")
            component = self._component_payload(quantity, include_category=False)
        except (ValueError, json.JSONDecodeError) as error:
            self.statusBar().showMessage(f"配件信息无效：{error}")
            return
        if not self._run_versioned_edit(
            lambda version: self.workspace.update_component(entry_id, component, version),
            "所选配件条目已保存到服务端",
        ):
            return
        self._show_bom(self.workspace.bom)
        self._refresh_changes()
        self._show_quotes()
        self.workspace.clear_draft_field("component")

    def _remove_component(self) -> None:
        row = self.bom_table.currentRow()
        if row < 0:
            self.statusBar().showMessage("请先选择要移除的配件条目")
            return
        entry_id = self.bom_table.item(row, 0).text()
        if not self._run_versioned_edit(
            lambda version: self.workspace.remove_component(entry_id, version),
            "所选配件条目已明确移除",
        ):
            return
        self._show_bom(self.workspace.bom)
        self._refresh_changes()
        self._show_quotes()
        self.workspace.clear_draft_field("component")

    def _preview_quote(self) -> None:
        self.confirm_quote_button.setEnabled(False)
        try:
            preview = self.workspace.preview_quote()
        except ApiError as error:
            if error.code in {
                "project_version_conflict",
                "quote_blocked",
            }:
                self.workspace.reload_quotes()
                self._show_quotes()
            self.statusBar().showMessage(_error_message(error))
            return
        self._show_quote_details(preview)
        self.quote_status_label.setText(
            f"模拟报价预览 · 规则 {preview['rule_version']} · 未保存 · "
            f"{'部分报价' if preview.get('is_partial') else '完整报价'} · "
            f"整批 {_format_money(preview['total_fen'])} · "
            f"平均单套 {_format_money(preview['per_set_fen'])}"
        )
        self.confirm_quote_button.setEnabled(True)
        self.statusBar().showMessage("报价预览已生成，确认后才会保存为报价版本")

    def _confirm_quote(self) -> None:
        try:
            self.workspace.confirm_quote()
        except ApiError as error:
            if error.code in {"project_version_conflict", "quote_blocked"}:
                self.workspace.reload_quotes()
                self._show_quotes()
            self.statusBar().showMessage(_error_message(error))
            return
        self._show_quotes()
        self.statusBar().showMessage("报价版本已保存到服务端")

    def _preview_quote_options(self) -> None:
        self.quote_options_table.setRowCount(0)
        self.quote_option_details.clear()
        self.apply_quote_option_button.setEnabled(False)
        self.accept_budget_conflict_checkbox.setChecked(False)
        self.accept_budget_conflict_checkbox.setEnabled(False)
        try:
            budget_total_fen = self._read_option_budget()
            hard_constraints = self._selected_hard_constraints()
            result = self.workspace.preview_quote_options(hard_constraints, budget_total_fen)
        except ApiError as error:
            if error.code in {
                "project_version_conflict",
                "quote_blocked",
            }:
                self.workspace.reload_current_project()
                self._show_bom(self.workspace.bom)
                self._show_quotes()
            self.statusBar().showMessage(_error_message(error))
            return
        except ValueError as error:
            self.statusBar().showMessage(f"方案输入无效：{error}")
            return

        self.quote_options_table.setRowCount(len(result["options"]))
        for row, option in enumerate(result["options"]):
            difference = option["difference_from_standard_fen"]
            difference_text = (
                "基准"
                if difference == 0
                else f"{'+' if difference > 0 else '−'}{_format_money(abs(difference))}"
            )
            values = [
                option["label"],
                _format_money(option["per_set_fen"]),
                _format_money(option["total_fen"]),
                difference_text,
                option["difference_reason"],
                option["budget_message"] or "预算内 / 未设预算",
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, option["level"])
                self.quote_options_table.setItem(row, column, item)
        if result["options"]:
            self.quote_options_table.selectRow(0)
        self.statusBar().showMessage("三档方案仅为预览，选择并应用后才会保存配置和报价版本")

    def _show_selected_quote_option(self) -> None:
        row = self.quote_options_table.currentRow()
        if row < 0 or self.workspace.quote_options is None:
            self.apply_quote_option_button.setEnabled(False)
            self.accept_budget_conflict_checkbox.setEnabled(False)
            return
        level = self.quote_options_table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        option = next(
            item
            for item in self.workspace.quote_options["options"]
            if item["level"] == level
        )
        changes = option["changes"]
        details = [
            f"{change['component_name']}：{change['field_label']} {change['from']} → {change['to']}。"
            f"{change['reason']}"
            for change in changes
        ]
        if not details:
            details.append("此方案未改动当前规格。可以继续比较金额或保留当前配置。")
        if option.get("budget_message"):
            details.append(f"预算提醒：{option['budget_message']}。")
        self.quote_option_details.setPlainText("\n".join(details))
        conflict = option.get("budget_conflict", False)
        self.accept_budget_conflict_checkbox.setEnabled(conflict)
        if not conflict:
            self.accept_budget_conflict_checkbox.setChecked(False)
        self.apply_quote_option_button.setEnabled(True)

    def _apply_selected_quote_option(self) -> None:
        row = self.quote_options_table.currentRow()
        if row < 0 or self.workspace.quote_options is None:
            self.statusBar().showMessage("请先预览并选择一个方案")
            return
        level = self.quote_options_table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        option = next(
            item
            for item in self.workspace.quote_options["options"]
            if item["level"] == level
        )
        accept_budget_conflict = self.accept_budget_conflict_checkbox.isChecked()
        if option.get("budget_conflict") and not accept_budget_conflict:
            self.statusBar().showMessage("超出预算时请勾选确认后再应用方案")
            return
        try:
            quote = self.workspace.apply_quote_option(level, accept_budget_conflict)
        except ApiError as error:
            if error.code in {
                "project_version_conflict",
                "quote_blocked",
                "quote_rule_version_conflict",
            }:
                self.workspace.clear_quote_options()
                self.quote_options_table.setRowCount(0)
                self.quote_option_details.clear()
                self.apply_quote_option_button.setEnabled(False)
                self.accept_budget_conflict_checkbox.setChecked(False)
                self.accept_budget_conflict_checkbox.setEnabled(False)
                self.workspace.reload_current_project()
                self._show_bom(self.workspace.bom)
                self._show_quotes()
            self.statusBar().showMessage(_error_message(error))
            return
        self.quote_options_table.setRowCount(0)
        self.quote_option_details.clear()
        self.accept_budget_conflict_checkbox.setChecked(False)
        self.accept_budget_conflict_checkbox.setEnabled(False)
        self.apply_quote_option_button.setEnabled(False)
        self._show_bom(self.workspace.bom)
        self._refresh_changes()
        self._show_quotes()
        self.statusBar().showMessage(
            f"已应用{option['label']}方案并保存规则 {quote['rule_version']} 报价，可在变更记录中撤销"
        )

    def _read_option_budget(self) -> int | None:
        value = self.option_budget_input.text().strip()
        if not value:
            return None
        try:
            amount = Decimal(value)
        except InvalidOperation as error:
            raise ValueError("预算应为人民币金额") from error
        if not amount.is_finite() or amount <= 0 or amount * 100 != (amount * 100).to_integral_value():
            raise ValueError("预算须为正数且最多保留两位小数")
        return int(amount * 100)

    def _selected_hard_constraints(self) -> dict[str, dict[str, object]]:
        constraints: dict[str, dict[str, object]] = {}
        for row in range(self.option_constraints_table.rowCount()):
            checkbox = self.option_constraints_table.item(row, 4)
            if checkbox is None or checkbox.checkState() != Qt.CheckState.Checked:
                continue
            entry_id = self.option_constraints_table.item(row, 0).text()
            field = self.option_constraints_table.item(row, 2).data(Qt.ItemDataRole.UserRole)
            value = self.option_constraints_table.item(row, 3).data(Qt.ItemDataRole.UserRole)
            constraints.setdefault(entry_id, {})[field] = value
        return constraints

    def _show_quotes(self) -> None:
        quote_state = self.workspace.quote_state
        blockers = quote_state.get("blocking_fields", [])
        current_quote = quote_state.get("current_quote")
        history = quote_state.get("history", [])
        active_rule_version = quote_state.get("current_rule_version", "simulated-v1")
        self.quote_rule_version_label.setText(
            f"当前报价规则版本：{active_rule_version}。每条历史报价保留其创建时的版本。"
        )
        if blockers:
            descriptions = [
                f"{item['component_name']}缺少{item['label']}" for item in blockers
            ]
            self.quote_status_label.setText("暂不能生成新报价。" + "；".join(descriptions))
        elif current_quote:
            self.quote_status_label.setText(
                f"当前{'部分' if current_quote.get('is_partial') else '完整'}模拟报价 "
                f"{_format_money(current_quote['total_fen'])} · "
                f"规则 {current_quote['rule_version']} · {current_quote['created_at']}"
            )
        elif history:
            self.quote_status_label.setText("最新报价不对应当前配置，请重新预览并确认。")
        else:
            self.quote_status_label.setText("当前配置尚无已保存报价。")

        self.confirm_quote_button.setEnabled(False)
        self.displayed_quotes = history
        self.quote_history_table.setRowCount(len(history))
        selected_row = -1
        for row, quote in enumerate(history):
            values = [
                quote["created_at"],
                quote["rule_version"],
                _format_money(quote["total_fen"]),
                _format_money(quote["per_set_fen"]),
                (
                    "当前部分报价"
                    if quote.get("is_current") and quote.get("is_partial")
                    else "历史部分报价"
                    if quote.get("is_partial")
                    else "当前报价"
                    if quote.get("is_current")
                    else "历史报价"
                ),
            ]
            for column, value in enumerate(values):
                self.quote_history_table.setItem(row, column, QTableWidgetItem(value))
            if current_quote and quote["quote_id"] == current_quote["quote_id"]:
                selected_row = row

        if selected_row < 0 and history:
            selected_row = 0
        if selected_row >= 0:
            self.quote_history_table.selectRow(selected_row)
        else:
            self.quote_detail_table.setRowCount(0)

    def _show_selected_quote(self) -> None:
        row = self.quote_history_table.currentRow()
        if row < 0 or row >= len(self.displayed_quotes):
            return
        self._show_quote_details(self.displayed_quotes[row])

    def _show_quote_details(self, quote: dict) -> None:
        lines = quote.get("line_items", [])
        self.quote_detail_table.setRowCount(len(lines))
        for row, item in enumerate(lines):
            tier_basis = "、".join(
                f"{tier['first_set']}–{tier['last_set']} 套 × {tier['factor']}"
                for tier in item.get("quantity_tiers", [])
            )
            quantity_tiers = item.get("quantity_tiers", [])
            if quantity_tiers and quantity_tiers[-1]["last_set"] >= 2000:
                tier_basis += "，后续套数按末档系数"
            assumptions = "；".join(
                f"{assumption['field']}={assumption['value']}（{assumption['reason']}）"
                for assumption in item.get("assumptions", [])
            ) or "无"
            values = [
                item["name"],
                f"{item['total_quantity']} {item.get('quantity_unit', 'piece')}",
                (
                    f"客户提供 {item['customer_unit_price']['amount']} "
                    f"{item['customer_unit_price']['currency']} / "
                    f"{item['customer_unit_price']['unit']}"
                    if item.get("pricing_status") == "customer_provided"
                    else "不计入报价"
                    if not item.get("included_in_quote", True)
                    else f"{_format_money(item['base_unit_price_fen'])} / "
                    f"{_format_money(item['average_unit_price_fen'])}"
                ),
                item.get("pricing_status", "rule_priced"),
                tier_basis,
                _format_money(item.get("setup_fee_fen", 0)),
                _format_money(item["line_total_fen"]),
                (
                    f"已排除：{item.get('reason', '客户明确同意')}"
                    if not item.get("included_in_quote", True)
                    else assumptions
                ),
            ]
            for column, value in enumerate(values):
                self.quote_detail_table.setItem(row, column, QTableWidgetItem(value))

    def _run_versioned_edit(self, operation, success_message: str) -> bool:
        try:
            operation(None)
        except ApiError as error:
            if error.code != "project_version_conflict":
                self.statusBar().showMessage(_error_message(error))
                return False
            detail = error.detail
            conflict_fields = detail.get("conflict_fields", [])
            field_summary = ", ".join(conflict_fields) if conflict_fields else "无重叠字段"
            current_values = detail.get("current_values", {})
            ordered_paths = [
                *[field for field in conflict_fields if field in current_values],
                *[field for field in current_values if field not in conflict_fields],
            ]
            current_values = "; ".join(
                f"{field} = {_display_change_value(value, True)}"
                for field in ordered_paths
                for value in [detail["current_values"][field]]
            )
            dialog = QMessageBox(self)
            dialog.setWindowTitle("项目版本已更新")
            dialog.setText(
                f"服务端当前版本为 {detail.get('current_version')}。"
                f"冲突字段：{field_summary}。当前值：{current_values or '无'}。"
                "请选择如何处理本次编辑。"
            )
            reload_button = dialog.addButton(
                "采用服务端版本", QMessageBox.ButtonRole.AcceptRole
            )
            retry_label = "合并并重试" if not conflict_fields else "重新应用我的修改"
            retry_button = dialog.addButton(retry_label, QMessageBox.ButtonRole.ActionRole)
            dialog.addButton("稍后处理", QMessageBox.ButtonRole.RejectRole)
            dialog.exec()
            if dialog.clickedButton() == reload_button:
                self.workspace.reload_current_project()
                self._refresh_projects()
                self.statusBar().showMessage("已采用服务端当前版本")
                return False
            if dialog.clickedButton() != retry_button:
                self.statusBar().showMessage("当前编辑仍保留，尚未提交")
                return False
            try:
                operation(detail.get("current_version"))
            except ApiError as retry_error:
                self.statusBar().showMessage(_error_message(retry_error))
                return False
        self.statusBar().showMessage(success_message)
        return True

    def _refresh_changes(self) -> None:
        records = self.workspace.list_changes()
        self.changes_table.setRowCount(len(records))
        for row, record in enumerate(records):
            fields = "; ".join(
                f"{change['path']} "
                f"{_display_change_value(change['before'], change['before_exists'])} → "
                f"{_display_change_value(change['after'], change['after_exists'])}"
                for change in record["changes"]
            )
            values = [
                str(record["version"]),
                record["created_at"],
                fields,
                str(record["undo_of"] or ""),
            ]
            for column, value in enumerate(values):
                self.changes_table.setItem(row, column, QTableWidgetItem(value))

    def _undo_selected_change(self) -> None:
        row = self.changes_table.currentRow()
        if row < 0:
            self.statusBar().showMessage("请先选择要撤销的配置变更")
            return
        change_version = int(self.changes_table.item(row, 0).text())
        if not self._run_versioned_edit(
            lambda version: self.workspace.undo_change(change_version, version),
            "配置变更已通过新的反向记录撤销",
        ):
            return
        self._refresh_projects()

    def _component_payload(self, quantity: int, include_category: bool = True) -> dict:
        specifications = json.loads(self.component_specifications_input.toPlainText() or "{}")
        attributes = json.loads(self.component_attributes_input.toPlainText() or "{}")
        if not isinstance(specifications, dict) or not isinstance(attributes, dict):
            raise ValueError("规格和未计价属性须为 JSON 对象")
        label = self.component_category.currentText()
        category = self.category_labels[label]
        component = {
            "name": self.component_name_input.text(),
            "quantity_per_set": quantity,
            "quantity_unit": (
                self.component_unit_input.text().strip()
                if category == "other"
                else "dozen" if self.component_unit.currentText() == "打" else "piece"
            ),
            "specifications": specifications,
            "unpriced_attributes": attributes,
            "excluded_from_quote": self.exclude_from_quote_input.isChecked(),
        }
        if self.customer_price_input.text().strip():
            component["customer_unit_price"] = {
                "amount": self.customer_price_input.text().strip(),
                "currency": self.customer_price_currency.currentText(),
                "unit": self.quote_unit_input.text().strip(),
            }
        if include_category:
            component["category"] = category
        return component

    def _update_other_component_fields(self, category_label: str) -> None:
        is_other = category_label == "其他配件"
        self.component_unit_input.setVisible(is_other)
        self.customer_price_input.setVisible(True)
        self.customer_price_currency.setVisible(True)
        self.quote_unit_input.setVisible(True)
        self.exclude_from_quote_input.setVisible(is_other)
        self.component_unit.setVisible(not is_other)
        if not is_other:
            self.exclude_from_quote_input.setChecked(False)

    def _show_bom(self, bom: dict) -> None:
        self.production_set_count_input.setText(str(bom["production_set_count"]))
        self.bom_table.clearSelection()
        self.bom_table.setRowCount(len(bom["items"]))
        for row, item in enumerate(bom["items"]):
            label = next(
                name
                for name, category in self.category_labels.items()
                if category == item["category"]
            )
            customer_price = item.get("customer_unit_price")
            if item.get("excluded_from_quote"):
                pricing_status = "客户排除"
            elif customer_price:
                pricing_status = (
                    f"客户提供 {customer_price['amount']} "
                    f"{customer_price['currency']}/{customer_price['unit']}"
                )
            elif item["category"] == "other":
                pricing_status = "待客户提供单价"
            else:
                pricing_status = "标准报价规则"
            values = [
                item["entry_id"],
                label,
                item["name"],
                json.dumps(
                    {"fixed": item["specifications"], "unpriced": item["unpriced_attributes"]},
                    ensure_ascii=False,
                ),
                f"{item['quantity_per_set']} {item.get('quantity_unit', 'piece')}",
                f"{item['total_quantity']} {item.get('quantity_unit', 'piece')}",
                pricing_status,
            ]
            for column, value in enumerate(values):
                self.bom_table.setItem(row, column, QTableWidgetItem(value))
        if bom["items"]:
            self.bom_table.selectRow(0)
        else:
            self.component_name_input.clear()
            self.component_quantity_input.clear()
            self.component_specifications_input.clear()
            self.component_attributes_input.clear()
            self.component_category.setEnabled(True)
        self._show_option_constraints(bom)

    def _show_option_constraints(self, bom: dict) -> None:
        constraints = self.option_constraints_table
        constraints.setRowCount(0)
        content = (
            self.workspace.current_project.get("content", {})
            if self.workspace.current_project is not None
            else {}
        )
        stored_constraints = content.get("hard_constraints", {})
        for component in bom["items"]:
            for field, value in component.get("specifications", {}).items():
                if value is None or value == "":
                    continue
                row = constraints.rowCount()
                constraints.insertRow(row)
                constraints.setItem(row, 0, QTableWidgetItem(component["entry_id"]))
                constraints.setItem(row, 1, QTableWidgetItem(component["name"]))
                field_item = QTableWidgetItem(
                    self.specification_labels.get(field, field)
                )
                field_item.setData(Qt.ItemDataRole.UserRole, field)
                constraints.setItem(row, 2, field_item)
                value_item = QTableWidgetItem(str(value))
                value_item.setData(Qt.ItemDataRole.UserRole, value)
                constraints.setItem(row, 3, value_item)
                hard_item = QTableWidgetItem()
                hard_item.setFlags(
                    hard_item.flags() | Qt.ItemFlag.ItemIsUserCheckable
                )
                locked_value = stored_constraints.get(component["entry_id"], {}).get(field)
                lock_is_current = locked_value == value
                hard_item.setCheckState(
                    Qt.CheckState.Checked if lock_is_current else Qt.CheckState.Unchecked
                )
                hard_item.setText("锁定")
                constraints.setItem(row, 4, hard_item)

    def _load_selected_component(self) -> None:
        row = self.bom_table.currentRow()
        if row < 0:
            self.component_category.setEnabled(True)
            return
        entry_id = self.bom_table.item(row, 0).text()
        item = next(
            (component for component in self.workspace.bom["items"]
             if component["entry_id"] == entry_id),
            None,
        )
        if item is None:
            return
        category = next(
            label for label, value in self.category_labels.items()
            if value == item["category"]
        )
        self.component_category.setCurrentText(category)
        self.component_name_input.setText(item["name"])
        self.component_quantity_input.setText(str(item["quantity_per_set"]))
        self.component_unit.setCurrentText("个")
        self.component_unit_input.setText(item.get("quantity_unit", "piece"))
        customer_price = item.get("customer_unit_price")
        self.customer_price_input.setText(customer_price["amount"] if customer_price else "")
        self.customer_price_currency.setCurrentText(
            customer_price["currency"] if customer_price else "CNY"
        )
        self.quote_unit_input.setText(
            customer_price["unit"] if customer_price else item.get("quantity_unit", "piece")
        )
        self.exclude_from_quote_input.setChecked(item.get("excluded_from_quote", False))
        self.component_specifications_input.setPlainText(
            json.dumps(item["specifications"], ensure_ascii=False, indent=2)
        )
        self.component_attributes_input.setPlainText(
            json.dumps(item["unpriced_attributes"], ensure_ascii=False, indent=2)
        )

    @staticmethod
    def _positive_integer(value: str) -> int:
        number = int(value)
        if number < 1:
            raise ValueError("数量必须为正整数")
        return number

    def _authorize_with_key(self, draft_decision: str | None = None) -> None:
        access_key, accepted = QInputDialog.getText(
            self,
            "使用客户访问密钥",
            "输入管理员发放的密钥。密钥只用于兑换访问会话，不会保存在本机。",
            QLineEdit.EchoMode.Password,
        )
        if not accepted or not access_key.strip():
            return
        previous_subject_id = (
            self.workspace.subject["subject_id"] if self.workspace.subject else None
        )
        try:
            self.workspace.authorize_with_key(access_key.strip())
        except ApiError as error:
            self.statusBar().showMessage(_error_message(error))
            return
        if draft_decision == "discard" and previous_subject_id is not None:
            previous_state = self.workspace.local_state_store.load_subject(previous_subject_id)
            previous_state["drafts"] = {}
            self.workspace.local_state_store.save_subject(previous_subject_id, previous_state)
            if self.workspace.subject["subject_id"] == previous_subject_id:
                self.workspace.local_state["drafts"] = {}
        self._refresh_projects()
        self.statusBar().showMessage("客户访问密钥已兑换，访问会话已安全保存")

    def _switch_subject(self) -> None:
        decision = "save"
        if self.workspace.subject is not None and self.workspace.current_project is not None:
            dialog = QMessageBox(self)
            dialog.setWindowTitle("切换访问主体")
            dialog.setText("切换后会清除当前界面和内存中的项目数据。如何处理本机草稿？")
            save_button = dialog.addButton("保留加密草稿", QMessageBox.ButtonRole.AcceptRole)
            discard_button = dialog.addButton(
                "丢弃草稿", QMessageBox.ButtonRole.DestructiveRole
            )
            cancel_button = dialog.addButton("取消", QMessageBox.ButtonRole.RejectRole)
            dialog.exec()
            selected = dialog.clickedButton()
            if selected == cancel_button:
                return
            if selected == save_button:
                self._save_local_draft()
            elif selected == discard_button:
                decision = "discard"

        self._authorize_with_key(decision)

    def _save_local_draft(self) -> None:
        if self._loading_form or self.workspace.current_project is None:
            return
        project_id = self.workspace.current_project["project_id"]
        self.workspace.save_draft(
            project_id,
            {
                "name": self.name_input.text(),
                "brief": self.brief_input.toPlainText(),
                "chat_message": self.chat_input.toPlainText(),
                "production_set_count": self.production_set_count_input.text(),
                "component": {
                    "category": self.component_category.currentData(),
                    "name": self.component_name_input.text(),
                    "quantity_per_set": self.component_quantity_input.text(),
                    "quantity_unit": self.component_unit_input.text(),
                    "specifications": self.component_specifications_input.toPlainText(),
                    "attributes": self.component_attributes_input.toPlainText(),
                    "customer_price": self.customer_price_input.text(),
                    "customer_price_currency": self.customer_price_currency.currentText(),
                    "quote_unit": self.quote_unit_input.text(),
                    "excluded_from_quote": self.exclude_from_quote_input.isChecked(),
                },
            },
        )
        self.local_draft_label.setText("草稿已使用当前 Windows 用户 DPAPI 加密保存在本机")

    def _recover_pending_operation(self) -> None:
        recovered_before = len(self.workspace.local_state.get("recovered_operations", []))
        pending = self.workspace.reconcile_pending_operations()
        if not pending:
            recovered_after = len(self.workspace.local_state.get("recovered_operations", []))
            message = (
                "服务端已确认待查操作完成，项目内容已重新加载。"
                if recovered_after > recovered_before
                else "没有等待确认的写入操作"
            )
            self._refresh_projects()
            self.statusBar().showMessage(message)
            return
        labels = [
            f"{record['kind']} · {record['operation_id']} / {record['step_id']} · "
            f"{record.get('recovery_status', '待查询')}"
            for record in pending
        ]
        label, accepted = QInputDialog.getItem(
            self, "恢复待确认操作", "选择一项服务端结果待确认的写入", labels, 0, False
        )
        if not accepted:
            return
        record = pending[labels.index(label)]
        dialog = QMessageBox(self)
        dialog.setWindowTitle("确认写入结果")
        dialog.setText(
            "已查询服务端操作回执。若回执尚不存在，重试会复用原操作标识和步骤标识。"
        )
        retry_button = dialog.addButton("明确重试原操作", QMessageBox.ButtonRole.AcceptRole)
        discard_button = dialog.addButton(
            "丢弃本机待查内容", QMessageBox.ButtonRole.DestructiveRole
        )
        dialog.addButton("稍后处理", QMessageBox.ButtonRole.RejectRole)
        dialog.exec()
        selected = dialog.clickedButton()
        try:
            if selected == retry_button:
                self.workspace.retry_pending_operation(
                    record["operation_id"], record["step_id"]
                )
                self._refresh_projects()
                self.statusBar().showMessage("已使用原操作标识重试并确认结果")
            elif selected == discard_button:
                self.workspace.discard_pending_operation(
                    record["operation_id"], record["step_id"]
                )
                self.statusBar().showMessage("本机待查内容已丢弃，未重放写入")
        except ApiError as error:
            self.statusBar().showMessage(_error_message(error))

    def _show_project(self, project: dict) -> None:
        draft = self.workspace.draft_for(project["project_id"])
        previous_loading_state = self._loading_form
        self._loading_form = True
        self.name_input.setText(draft.get("name", project["name"]))
        self.brief_input.setPlainText(
            draft.get("brief", project.get("content", {}).get("brief", ""))
        )
        self.chat_input.setPlainText(draft.get("chat_message", ""))
        if draft.get("production_set_count") is not None:
            self.production_set_count_input.setText(draft["production_set_count"])
        component = draft.get("component", {})
        if component:
            self.component_category.setCurrentIndex(
                max(0, self.component_category.findData(component.get("category")))
            )
            self.component_name_input.setText(component.get("name", ""))
            self.component_quantity_input.setText(component.get("quantity_per_set", ""))
            self.component_unit_input.setText(component.get("quantity_unit", "piece"))
            self.component_specifications_input.setPlainText(
                component.get("specifications", "")
            )
            self.component_attributes_input.setPlainText(component.get("attributes", ""))
            self.customer_price_input.setText(component.get("customer_price", ""))
            self.customer_price_currency.setCurrentText(
                component.get("customer_price_currency", "CNY")
            )
            self.quote_unit_input.setText(component.get("quote_unit", "piece"))
            self.exclude_from_quote_input.setChecked(
                component.get("excluded_from_quote", False)
            )
        self._loading_form = previous_loading_state
        self.local_draft_label.setText(
            "已恢复加密本机草稿，尚未提交到服务端"
            if draft
            else "本机加密草稿尚未提交到服务端"
        )


def _error_message(error: ApiError) -> str:
    if error.code == "chat_operation_pending":
        return "上一条消息的服务端结果尚未确认，请重试原消息后再继续。"
    if error.code == "trial_project_limit_reached":
        return "一次性试用模式仅允许创建一个配置项目。"
    if error.code == "project_creation_requires_access_key":
        return "新建配置项目需要有效的客户访问密钥和项目额度。"
    if error.code == "project_limit_reached":
        return "访问主体的项目额度已用完。"
    if error.code == "quote_blocked":
        return "报价阻塞字段尚未补齐，请检查报价页提示。"
    if error.code == "project_version_conflict":
        return "配置已发生变化，请重新预览报价。"
    if error.code == "quote_rule_version_conflict":
        return "报价规则已更新，请重新预览三档方案。"
    if error.code == "request_timeout":
        return "请求超时，服务端结果尚未确认。可在恢复页查询回执后明确重试原操作。"
    if error.code == "service_unavailable":
        return "服务端暂不可用。项目写入结果可能未知，请先查询操作回执。"
    if error.code == "network_unavailable":
        return "连接暂不可用，报价结果未确认。可以重试同一操作。"
    return f"服务端拒绝了请求（{error.code}，HTTP {error.status_code}）。"


def _display_change_value(value, exists: bool) -> str:
    if not exists:
        return "（不存在）"
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _format_money(amount_fen: int) -> str:
    yuan, fen = divmod(amount_fen, 100)
    return f"¥{yuan:,}.{fen:02d}"
