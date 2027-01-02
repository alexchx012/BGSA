import json
from decimal import Decimal, InvalidOperation

import fluentqt
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QMessageBox,
    QSplitter,
    QStatusBar,
    QTabWidget,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)
from fluentqt import (
    BackdropEffect,
    Button,
    Card,
    CheckBox,
    ComboBox,
    ContentDialog,
    Icons,
    LineEdit,
    ProgressBar,
    ScrollView,
    TextEdit,
    ToggleButton,
    Window,
)

from bgsa.client.api import ApiError
from bgsa.client.settings import CLIENT_VERSION, SERVICE_URL, TEST_BUILD_LABEL
from bgsa.client.theme import PALETTE
from bgsa.client.widgets import (
    ConstraintsStripWidget,
    QuoteOptionCardsRowWidget,
    SPECIFICATION_LABELS,
    StructuredSpecEditor,
    SubjectDialog,
    compute_bom_completeness,
    format_chat_transcript_html,
    format_money_fen,
    format_price_delta_fen,
    format_specifications_summary,
    format_timestamp_short,
    repolish,
)
from bgsa.client.workbench import ProjectWorkspace


class WorkbenchWindow(Window):
    """Split-ledger client workbench combining AI configuration chat with live BOM and quotes."""

    specification_labels = dict(SPECIFICATION_LABELS)

    category_labels = {
        "卡牌": "card",
        "骰子": "die",
        "木质配件": "wooden_piece",
        "游戏板": "game_board",
        "包装盒": "box",
        "规则书": "rulebook",
        "其他配件": "other",
    }
    category_key_to_label = {
        value: label for label, value in category_labels.items()
    }

    def __init__(self, workspace: ProjectWorkspace):
        """Build the split-ledger window chrome, panes, and load initial workspace state."""
        super().__init__()
        self.workspace = workspace
        self._loading_form = False
        self._syncing_specs = False
        self.project_ids: list[str] = []
        self.displayed_quotes: list[dict] = []
        self.setWindowTitle(f"BGSA 桌游配置助手 · v{CLIENT_VERSION} · {TEST_BUILD_LABEL}")
        self.setMinimumSize(1120, 700)
        self.resize(1380, 840)
        self.setBackdropEffect(BackdropEffect.Solid)
        self._configure_title_bar()
        self._status_bar = QStatusBar(self)
        self._build_workspace()
        self._build_status_bar()
        self._connect_local_draft_signals()
        self._refresh_projects()

    def _configure_title_bar(self) -> None:
        """Render the window title inside the Fluent-Qt custom title bar."""
        title_bar = self.titleBar()
        title_host = QWidget(title_bar)
        title_layout = QHBoxLayout(title_host)
        title_layout.setContentsMargins(16, 0, 12, 0)
        title_layout.setSpacing(8)
        self.window_title_label = QLabel(self.windowTitle(), title_host)
        self.window_title_label.setObjectName("MutedLabel")
        title_layout.addWidget(self.window_title_label)
        title_layout.addStretch(1)
        self.windowTitleChanged.connect(self.window_title_label.setText)
        title_bar.setContentWidget(title_host)

    def statusBar(self) -> QStatusBar:
        """Return the bottom status bar mounted inside the Fluent-Qt window."""
        return self._status_bar

    @staticmethod
    def _make_button(
        text: str,
        parent: QWidget,
        *,
        accent: bool = False,
        icon_glyph: str | None = None,
    ) -> Button:
        """Create a Fluent-Qt button with optional Accent style and Fluent icon glyph."""
        button = Button(text, parent)
        if accent:
            button.setFluentStyle(Button.ButtonStyle.Accent)
        if icon_glyph:
            button.setIconGlyph(icon_glyph)
        return button

    def _build_toolbar(self) -> QFrame:
        """Build the modern top header bar with Fluent project controls and compact subject menu."""
        self.top_bar = QFrame(self)
        self.top_bar.setObjectName("TopToolbar")
        self.top_bar.setMinimumHeight(58)
        control_height = 34

        layout = QHBoxLayout(self.top_bar)
        layout.setContentsMargins(18, 12, 18, 12)
        layout.setSpacing(12)

        brand = QLabel("BGSA", self.top_bar)
        brand.setObjectName("BrandMark")
        layout.addWidget(brand)

        divider = QLabel(self.top_bar)
        divider.setObjectName("ToolbarDivider")
        divider.setFixedHeight(22)
        layout.addWidget(divider)

        project_label = QLabel("项目", self.top_bar)
        project_label.setObjectName("FieldLabel")
        layout.addWidget(project_label)

        self.project_selector = ComboBox(self.top_bar)
        self.project_selector.setMinimumWidth(260)
        self.project_selector.currentIndexChanged.connect(self._select_project)
        layout.addWidget(self.project_selector)

        self.create_button = self._make_button("新建", self.top_bar, icon_glyph=Icons.Add)
        self.create_button.clicked.connect(self._create_project)
        layout.addWidget(self.create_button)

        self.project_info_button = ToggleButton("项目信息", self.top_bar)
        self.project_info_button.setIconGlyph(Icons.Info)
        self.project_info_button.setChecked(False)
        self.project_info_button.toggled.connect(self._toggle_project_drawer)
        layout.addWidget(self.project_info_button)

        self.toolbar_undo_button = self._make_button("撤销", self.top_bar, icon_glyph=Icons.Undo)
        self.toolbar_undo_button.setEnabled(False)
        self.toolbar_undo_button.clicked.connect(self._undo_latest_change)
        layout.addWidget(self.toolbar_undo_button)

        layout.addStretch(1)

        self.pending_operation_button = self._make_button(
            "待确认", self.top_bar, icon_glyph=Icons.Sync
        )
        self.pending_operation_button.setVisible(False)
        self.pending_operation_button.clicked.connect(self._recover_pending_operation)
        layout.addWidget(self.pending_operation_button)

        self.subject_button = self._make_button(
            "访问主体", self.top_bar, icon_glyph=Icons.People
        )
        self.subject_button.setMaximumWidth(180)
        self.subject_button.setToolTip("查看当前访问主体、项目额度或切换访问主体")
        self.subject_button.clicked.connect(self._switch_subject)
        layout.addWidget(self.subject_button)

        for control in (
            self.project_selector,
            self.create_button,
            self.project_info_button,
            self.toolbar_undo_button,
            self.pending_operation_button,
            self.subject_button,
        ):
            control.setFixedHeight(control_height)
        return self.top_bar

    def _build_workspace(self) -> None:
        """Assemble the top header bar, contextual alert bar, and split-ledger workspace."""
        host = QWidget(self)
        shell = QVBoxLayout(host)
        shell.setContentsMargins(0, 0, 0, 0)
        shell.setSpacing(0)
        shell.addWidget(self._build_toolbar())

        body = QWidget(host)
        root = QVBoxLayout(body)
        root.setContentsMargins(12, 10, 12, 10)
        root.setSpacing(8)

        self.alert_bar = QFrame(body)
        self.alert_bar.setObjectName("AlertBar")
        self.alert_bar.setProperty("severity", "warning")
        alert_layout = QHBoxLayout(self.alert_bar)
        alert_layout.setContentsMargins(12, 8, 12, 8)
        alert_layout.setSpacing(8)
        self.connection_status_label = QLabel(self.alert_bar)
        self.connection_status_label.setObjectName("AlertText")
        self.connection_status_label.setWordWrap(True)
        alert_layout.addWidget(self.connection_status_label, 1)
        self.alert_bar.setVisible(False)
        root.addWidget(self.alert_bar)

        self.main_splitter = QSplitter(Qt.Orientation.Horizontal, body)
        self.main_splitter.setChildrenCollapsible(False)
        self.main_splitter.addWidget(self._build_chat_panel())
        self.main_splitter.addWidget(self._build_right_ledger())
        self.main_splitter.setStretchFactor(0, 42)
        self.main_splitter.setStretchFactor(1, 58)
        self.main_splitter.setSizes([560, 780])
        root.addWidget(self.main_splitter, 1)

        shell.addWidget(body, 1)
        shell.addWidget(self._status_bar)
        self.setContentWidget(host)

    def _build_status_bar(self) -> None:
        """Populate permanent connection, service origin, version, and test-build badges."""
        status_bar = self.statusBar()
        self.connection_badge = QLabel("已连接", self)
        self.connection_badge.setObjectName("ConnectionBadge")
        self.connection_badge.setProperty("state", "ok")
        self.service_url_label = QLabel(SERVICE_URL, self)
        self.service_url_label.setObjectName("MutedLabel")
        self.version_label = QLabel(f"v{CLIENT_VERSION}", self)
        self.version_label.setObjectName("MutedLabel")
        self.beta_badge = QLabel(TEST_BUILD_LABEL, self)
        self.beta_badge.setObjectName("BetaBadge")
        self.storage_warning = QLabel("本机保存受限", self)
        self.storage_warning.setToolTip("无法写入本机的数据仅在本次运行中保留，关闭前请自行备份草稿。")
        status_bar.addPermanentWidget(self.storage_warning)
        self.storage_warning.setVisible(
            getattr(self.workspace.local_state_store, "using_memory_fallback", False)
            or getattr(self.workspace.credentials, "using_memory_fallback", False)
        )
        status_bar.addPermanentWidget(self.connection_badge)
        status_bar.addPermanentWidget(self.service_url_label)
        status_bar.addPermanentWidget(self.version_label)
        status_bar.addPermanentWidget(self.beta_badge)
        status_bar.showMessage(f"已连接 · {TEST_BUILD_LABEL}")

    def show_storage_warning(self) -> None:
        """Keep the local storage warning visible after the dialog is dismissed."""
        self.storage_warning.show()

    def _build_right_ledger(self) -> QWidget:
        """Build the right ledger pane with persistent quote banner, project drawer, and four flat tabs."""
        container = QWidget(self)
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        layout.addWidget(self._build_quote_banner())
        layout.addWidget(self._build_project_drawer())

        self.pages = QTabWidget(container)
        self.pages.setObjectName("LedgerTabs")
        self.pages.addTab(self._build_bom_page(), "BOM 与规格")
        self.pages.addTab(self._build_quote_options_page(), "三档方案")
        self.pages.addTab(self._build_quote_page(), "报价明细与历史")
        self.pages.addTab(self._build_changes_page(), "配置变更记录")
        layout.addWidget(self.pages, 1)
        return container

    def _build_quote_banner(self) -> Card:
        """Build the persistent header banner showing project identity, completeness, sets, and hero quote."""
        self.quote_banner = Card(self)
        self.quote_banner.setObjectName("QuoteBanner")
        layout = QHBoxLayout(self.quote_banner)
        layout.setContentsMargins(14, 10, 14, 10)
        layout.setSpacing(14)

        left_box = QVBoxLayout()
        left_box.setContentsMargins(0, 0, 0, 0)
        left_box.setSpacing(4)
        title_row = QHBoxLayout()
        title_row.setContentsMargins(0, 0, 0, 0)
        title_row.setSpacing(8)
        self.project_title_label = QLabel("未选择项目", self.quote_banner)
        self.project_title_label.setObjectName("ProjectTitle")
        self.version_tag_label = QLabel("v0", self.quote_banner)
        self.version_tag_label.setObjectName("VersionTag")
        self.local_draft_label = QLabel("已同步", self.quote_banner)
        self.local_draft_label.setObjectName("MutedLabel")
        title_row.addWidget(self.project_title_label)
        title_row.addWidget(self.version_tag_label)
        title_row.addWidget(self.local_draft_label)
        title_row.addStretch(1)
        left_box.addLayout(title_row)

        self.completeness_label = QLabel("配置完整度 0%", self.quote_banner)
        self.completeness_label.setObjectName("MutedLabel")
        left_box.addWidget(self.completeness_label)

        self.completeness_bar = ProgressBar(self.quote_banner)
        self.completeness_bar.setObjectName("CompletenessBar")
        self.completeness_bar.setRange(0, 100)
        self.completeness_bar.setValue(0)
        self.completeness_bar.setBarWidth(220)
        self.completeness_bar.setFixedHeight(10)
        self.completeness_bar.setFixedWidth(220)
        fluentqt.set_widget_theme_overrides(
            self.completeness_bar,
            {"light": {"accentDefault": PALETTE["accent"]}},
        )
        left_box.addWidget(self.completeness_bar)
        layout.addLayout(left_box)

        count_box = QVBoxLayout()
        count_box.setContentsMargins(0, 0, 0, 0)
        count_box.setSpacing(4)
        count_title = QLabel("生产套数", self.quote_banner)
        count_title.setObjectName("FieldLabel")
        count_box.addWidget(count_title)
        count_row = QHBoxLayout()
        count_row.setContentsMargins(0, 0, 0, 0)
        count_row.setSpacing(6)
        self.production_set_count_input = LineEdit(self.quote_banner)
        self.production_set_count_input.setPlaceholderText("正整数")
        self.production_set_count_input.setFixedWidth(92)
        self.save_production_count_button = self._make_button("应用套数", self.quote_banner)
        self.save_production_count_button.clicked.connect(self._save_production_count)
        count_row.addWidget(self.production_set_count_input)
        count_row.addWidget(self.save_production_count_button)
        count_box.addLayout(count_row)
        layout.addLayout(count_box)

        layout.addStretch(1)

        quote_box = QVBoxLayout()
        quote_box.setContentsMargins(0, 0, 0, 0)
        quote_box.setSpacing(2)
        self.quote_status_label = QLabel("当前配置尚无已保存报价。", self.quote_banner)
        self.quote_status_label.setObjectName("MutedLabel")
        self.quote_status_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.quote_status_label.setWordWrap(True)
        self.price_hero_label = QLabel("待报价", self.quote_banner)
        self.price_hero_label.setObjectName("PriceHero")
        self.price_hero_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        self.price_sub_label = QLabel("整批 — · 0 版历史", self.quote_banner)
        self.price_sub_label.setObjectName("PriceSub")
        self.price_sub_label.setAlignment(Qt.AlignmentFlag.AlignRight)
        quote_box.addWidget(self.quote_status_label)
        quote_box.addWidget(self.price_hero_label)
        quote_box.addWidget(self.price_sub_label)
        layout.addLayout(quote_box)

        return self.quote_banner

    def _connect_local_draft_signals(self) -> None:
        """Bind form input edits to DPAPI-backed local draft persistence."""
        for widget in (
            self.name_input,
            self.brief_input,
            self.chat_input,
            self.production_set_count_input,
        ):
            widget.textChanged.connect(lambda *_: self._save_local_draft())
        for widget in (
            self.component_name_input,
            self.component_quantity_input,
            self.component_specifications_input,
            self.component_attributes_input,
            self.component_unit_input,
            self.customer_price_input,
            self.quote_unit_input,
        ):
            widget.textChanged.connect(self._save_component_draft)
        for widget in (
            self.component_category,
            self.component_unit,
            self.customer_price_currency,
        ):
            widget.currentTextChanged.connect(self._save_component_draft)
        self.exclude_from_quote_input.toggled.connect(self._save_component_draft)

    def _build_project_drawer(self) -> Card:
        """Build the collapsible project metadata drawer keeping name and brief inputs mounted."""
        self.project_drawer = Card(self)
        self.project_drawer.setObjectName("ProjectDrawer")
        self.project_drawer.setAppearance(Card.Appearance.LayerAlt)
        layout = QVBoxLayout(self.project_drawer)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        title = QLabel("项目信息", self.project_drawer)
        title.setObjectName("FieldLabel")
        self.save_button = self._make_button(
            "保存项目信息", self.project_drawer, accent=True
        )
        self.save_button.clicked.connect(self._save_project)
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self.save_button)
        layout.addLayout(header)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)
        name_label = QLabel("项目名称", self.project_drawer)
        name_label.setObjectName("FieldLabel")
        self.name_input = LineEdit(self.project_drawer)
        self.name_input.setPlaceholderText("例如：群岛探险")
        brief_label = QLabel("需求摘要", self.project_drawer)
        brief_label.setObjectName("FieldLabel")
        self.brief_input = TextEdit(self.project_drawer)
        self.brief_input.setAutoResizeEnabled(False)
        self.brief_input.setPlaceholderText("输入桌游题材、人数与核心目标")
        self.brief_input.setMinimumHeight(56)
        self.brief_input.setMaximumHeight(82)
        grid.addWidget(name_label, 0, 0)
        grid.addWidget(self.name_input, 0, 1)
        grid.addWidget(brief_label, 1, 0, Qt.AlignmentFlag.AlignTop)
        grid.addWidget(self.brief_input, 1, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)

        self.project_drawer.setVisible(False)
        return self.project_drawer

    def _build_chat_panel(self) -> Card:
        """Build the left AI chat panel using QTextEdit for HTML history and Fluent-Qt TextEdit for input."""
        panel = Card(self)
        panel.setObjectName("PanelCard")
        panel.setMinimumWidth(380)
        layout = QVBoxLayout(panel)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        title = QLabel("AI 对话", panel)
        title.setObjectName("PanelTitle")
        header.addWidget(title)
        header.addStretch(1)
        layout.addLayout(header)

        self.constraints_strip = ConstraintsStripWidget(panel)
        layout.addWidget(self.constraints_strip)

        self.privacy_strip = QFrame(panel)
        self.privacy_strip.setObjectName("PrivacyStrip")
        self.privacy_strip.setProperty("acknowledged", "false")
        privacy_layout = QVBoxLayout(self.privacy_strip)
        privacy_layout.setContentsMargins(10, 8, 10, 8)
        privacy_layout.setSpacing(6)
        self.chat_privacy_notice = QLabel(
            "首次发送前请确认：项目、对话、BOM、变更与报价保存在服务端供恢复；"
            "本次消息及必要上下文将发送给 DeepSeek。管理员仅见访问主体、项目与报价概要"
            "及白名单诊断（保留七天）。受控删除请联系管理员，第三方留存以其政策为准。",
            self.privacy_strip,
        )
        self.chat_privacy_notice.setObjectName("MutedLabel")
        self.chat_privacy_notice.setWordWrap(True)
        privacy_layout.addWidget(self.chat_privacy_notice)
        self.chat_privacy_acknowledgement = CheckBox(
            "我已阅读并知悉上述数据处理说明", self.privacy_strip
        )
        self.chat_privacy_acknowledgement.toggled.connect(self._on_privacy_acknowledged)
        privacy_layout.addWidget(self.chat_privacy_acknowledgement)
        layout.addWidget(self.privacy_strip)

        self.chat_history = QTextEdit(panel)
        self.chat_history.setObjectName("ChatTranscript")
        self.chat_history.setReadOnly(True)
        self.chat_history.document().setDocumentMargin(6)
        layout.addWidget(self.chat_history, 1)

        compose_row = QHBoxLayout()
        compose_row.setContentsMargins(0, 0, 0, 0)
        compose_row.setSpacing(8)
        self.chat_input = TextEdit(panel)
        self.chat_input.setAutoResizeEnabled(False)
        self.chat_input.setPlaceholderText("描述要补充或修改的配件信息")
        self.chat_input.setMinimumHeight(64)
        self.chat_input.setMaximumHeight(96)
        self.send_chat_button = self._make_button(
            "发送", panel, accent=True, icon_glyph=Icons.Send
        )
        self.send_chat_button.setFixedHeight(34)
        self.send_chat_button.clicked.connect(self._send_chat_message)
        compose_row.addWidget(self.chat_input, 1)
        compose_row.addWidget(self.send_chat_button, alignment=Qt.AlignmentFlag.AlignBottom)
        layout.addLayout(compose_row)

        return panel

    def _build_quote_page(self) -> QWidget:
        """Build the quote history and line-item breakdown ledger tab."""
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        action_bar = QHBoxLayout()
        action_bar.setContentsMargins(0, 0, 0, 0)
        action_bar.setSpacing(8)
        self.preview_quote_button = self._make_button("预览报价", page, accent=True)
        self.preview_quote_button.clicked.connect(self._preview_quote)
        self.confirm_quote_button = self._make_button("保存本次报价", page)
        self.confirm_quote_button.clicked.connect(self._confirm_quote)
        self.confirm_quote_button.setEnabled(False)
        action_bar.addWidget(self.preview_quote_button)
        action_bar.addWidget(self.confirm_quote_button)
        action_bar.addStretch(1)
        layout.addLayout(action_bar)

        history_title = QLabel("报价历史", page)
        history_title.setObjectName("FieldLabel")
        layout.addWidget(history_title)

        self.quote_history_table = QTableWidget(0, 4, page)
        self.quote_history_table.setHorizontalHeaderLabels(
            ["报价时间", "整批总价", "平均单套价", "状态"]
        )
        self._configure_ledger_table(self.quote_history_table)
        self.quote_history_table.horizontalHeader().setSectionResizeMode(
            QHeaderView.ResizeMode.Stretch
        )
        self.quote_history_table.itemSelectionChanged.connect(self._show_selected_quote)
        layout.addWidget(self.quote_history_table, 1)

        detail_title = QLabel("报价明细", page)
        detail_title.setObjectName("FieldLabel")
        layout.addWidget(detail_title)

        self.quote_detail_table = QTableWidget(0, 8, page)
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
        self._configure_ledger_table(self.quote_detail_table)
        detail_header = self.quote_detail_table.horizontalHeader()
        detail_header.setStretchLastSection(False)
        for column in (1, 3, 5, 6):
            detail_header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        for column, width in ((0, 108), (2, 112), (4, 140)):
            detail_header.setSectionResizeMode(column, QHeaderView.ResizeMode.Interactive)
            self.quote_detail_table.setColumnWidth(column, width)
        detail_header.setSectionResizeMode(7, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.quote_detail_table, 2)
        return page

    def _build_quote_options_page(self) -> QWidget:
        """Build the three-option quote comparison and hard-constraints ledger tab."""
        scroll_area = ScrollView(self)
        scroll_area.setObjectName("CleanScroll")
        scroll_area.setWidgetResizable(True)
        page = QWidget(scroll_area)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        action_bar = QHBoxLayout()
        action_bar.setContentsMargins(0, 0, 0, 0)
        action_bar.setSpacing(8)
        budget_label = QLabel("整批预算（元）", page)
        budget_label.setObjectName("FieldLabel")
        self.option_budget_input = LineEdit(page)
        self.option_budget_input.setPlaceholderText("可留空，如 12000.00")
        self.option_budget_input.setFixedWidth(140)
        self.preview_options_button = self._make_button("生成三档对比", page, accent=True)
        self.preview_options_button.clicked.connect(self._preview_quote_options)
        self.accept_budget_conflict_checkbox = CheckBox("确认超预算应用", page)
        self.accept_budget_conflict_checkbox.setEnabled(False)
        self.apply_quote_option_button = self._make_button("应用所选方案", page)
        self.apply_quote_option_button.clicked.connect(self._apply_selected_quote_option)
        self.apply_quote_option_button.setEnabled(False)
        action_bar.addWidget(budget_label)
        action_bar.addWidget(self.option_budget_input)
        action_bar.addWidget(self.preview_options_button)
        action_bar.addWidget(self.accept_budget_conflict_checkbox)
        action_bar.addWidget(self.apply_quote_option_button)
        action_bar.addStretch(1)
        layout.addLayout(action_bar)

        self.quote_option_cards = QuoteOptionCardsRowWidget(page)
        self.quote_option_cards.option_selected.connect(self._select_quote_option_by_level)
        layout.addWidget(self.quote_option_cards)

        self.quote_options_table = QTableWidget(0, 6, page)
        self.quote_options_table.setHorizontalHeaderLabels(
            ["方案", "平均单套价", "整批总价", "相对标准差额", "差价说明", "预算"]
        )
        self._configure_ledger_table(self.quote_options_table)
        options_header = self.quote_options_table.horizontalHeader()
        options_header.setStretchLastSection(False)
        for column in (0, 1, 2, 3, 5):
            options_header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        options_header.setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        self.quote_options_table.itemSelectionChanged.connect(self._show_selected_quote_option)
        self.quote_options_table.setMinimumHeight(130)
        layout.addWidget(self.quote_options_table)

        self.quote_option_details = TextEdit(page)
        self.quote_option_details.setAutoResizeEnabled(False)
        self.quote_option_details.setReadOnly(True)
        self.quote_option_details.setPlaceholderText("选择方案查看规格差异与说明")
        self.quote_option_details.setMinimumHeight(88)
        self.quote_option_details.setMaximumHeight(112)
        layout.addWidget(self.quote_option_details)

        constraints_title = QLabel("硬性约束", page)
        constraints_title.setObjectName("FieldLabel")
        layout.addWidget(constraints_title)

        self.option_constraints_table = QTableWidget(0, 5, page)
        self.option_constraints_table.setHorizontalHeaderLabels(
            ["条目标识", "配件", "规格字段", "当前值", "硬性要求"]
        )
        self.option_constraints_table.setColumnHidden(0, True)
        self.option_constraints_table.setMinimumHeight(140)
        self._configure_ledger_table(self.option_constraints_table, select_rows=False)
        constraints_header = self.option_constraints_table.horizontalHeader()
        constraints_header.setStretchLastSection(False)
        for column in (2, 4):
            constraints_header.setSectionResizeMode(
                column, QHeaderView.ResizeMode.ResizeToContents
            )
        for column in (1, 3):
            constraints_header.setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)
        self.option_constraints_table.itemChanged.connect(self._on_constraint_item_changed)
        layout.addWidget(self.option_constraints_table)

        layout.addStretch(1)
        scroll_area.setWidget(page)
        return scroll_area

    def _build_bom_page(self) -> QWidget:
        """Build the BOM table and specification inspector split vertically inside Tab 0."""
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        bom_splitter = QSplitter(Qt.Orientation.Vertical, page)
        bom_splitter.setChildrenCollapsible(False)

        top_section = QWidget(bom_splitter)
        top_layout = QVBoxLayout(top_section)
        top_layout.setContentsMargins(0, 0, 0, 0)
        top_layout.setSpacing(6)

        top_header = QHBoxLayout()
        top_header.setContentsMargins(0, 0, 0, 0)
        top_header.setSpacing(8)
        bom_title = QLabel("配件清单", top_section)
        bom_title.setObjectName("PanelTitle")
        self.bom_count_label = QLabel("0 项", top_section)
        self.bom_count_label.setObjectName("MutedLabel")
        self.reload_bom_button = self._make_button("刷新", top_section, icon_glyph=Icons.Refresh)
        self.reload_bom_button.clicked.connect(self._reload_bom)
        self.add_component_button = self._make_button(
            "新增条目", top_section, icon_glyph=Icons.Add
        )
        self.add_component_button.clicked.connect(self._start_new_component)
        top_header.addWidget(bom_title)
        top_header.addWidget(self.bom_count_label)
        top_header.addStretch(1)
        top_header.addWidget(self.reload_bom_button)
        top_header.addWidget(self.add_component_button)
        top_layout.addLayout(top_header)

        self.bom_table = QTableWidget(0, 7, top_section)
        self.bom_table.setHorizontalHeaderLabels(
            ["条目标识", "配件类别", "配件名称", "规格", "单套数量", "总数量", "计价状态"]
        )
        self.bom_table.setColumnHidden(0, True)
        self._configure_ledger_table(self.bom_table)
        bom_header = self.bom_table.horizontalHeader()
        bom_header.setStretchLastSection(False)
        for column in (1, 4, 5, 6):
            bom_header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        bom_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        self.bom_table.setColumnWidth(2, 116)
        bom_header.setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.bom_table.itemSelectionChanged.connect(self._load_selected_component)
        top_layout.addWidget(self.bom_table, 1)

        inspector_scroll = ScrollView(bom_splitter)
        inspector_scroll.setObjectName("CleanScroll")
        inspector_scroll.setWidgetResizable(True)
        inspector = QWidget(inspector_scroll)
        self.component_inspector = inspector
        inspector_layout = QVBoxLayout(inspector)
        inspector_layout.setContentsMargins(0, 4, 0, 0)
        inspector_layout.setSpacing(8)

        inspector_header = QHBoxLayout()
        inspector_header.setContentsMargins(0, 0, 0, 0)
        inspector_header.setSpacing(8)
        self.component_inspector_title = QLabel("新增条目", inspector)
        self.component_inspector_title.setObjectName("PanelTitle")
        self.save_component_button = self._make_button("保存条目", inspector, accent=True)
        self.save_component_button.clicked.connect(self._save_component)
        self.remove_component_button = self._make_button("移除条目", inspector)
        self.remove_component_button.clicked.connect(self._remove_component)
        inspector_header.addWidget(self.component_inspector_title)
        inspector_header.addStretch(1)
        inspector_header.addWidget(self.save_component_button)
        inspector_header.addWidget(self.remove_component_button)
        inspector_layout.addLayout(inspector_header)

        grid = QGridLayout()
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setHorizontalSpacing(10)
        grid.setVerticalSpacing(6)

        self.component_category = ComboBox(inspector)
        for category, category_key in self.category_labels.items():
            self.component_category.addItem(category, userData=category_key)
        self.component_name_input = LineEdit(inspector)
        self.component_quantity_input = LineEdit(inspector)
        self.component_quantity_input.setPlaceholderText("正整数")
        self.component_unit = ComboBox(inspector)
        self.component_unit.addItems(["个", "打"])
        self.component_unit_input = LineEdit(inspector)
        self.component_unit_input.setText("piece")
        self.component_unit_input.setPlaceholderText("piece、box 等")
        self.customer_price_input = LineEdit(inspector)
        self.customer_price_input.setPlaceholderText("例如 0.08")
        self.customer_price_currency = ComboBox(inspector)
        self.customer_price_currency.addItem("CNY")
        self.quote_unit_input = LineEdit(inspector)
        self.quote_unit_input.setPlaceholderText("单价单位，如 piece")
        self.quote_unit_input.setText("piece")
        self.exclude_from_quote_input = CheckBox("从本次报价排除此项", inspector)

        unit_holder = QHBoxLayout()
        unit_holder.setContentsMargins(0, 0, 0, 0)
        unit_holder.setSpacing(6)
        unit_holder.addWidget(self.component_unit, 1)
        unit_holder.addWidget(self.component_unit_input, 1)

        price_meta = QHBoxLayout()
        price_meta.setContentsMargins(0, 0, 0, 0)
        price_meta.setSpacing(6)
        price_meta.addWidget(self.customer_price_currency)
        price_meta.addWidget(self.quote_unit_input, 1)

        grid.addWidget(self._field_label("配件类别", inspector), 0, 0)
        grid.addWidget(self.component_category, 0, 1)
        grid.addWidget(self._field_label("配件名称", inspector), 0, 2)
        grid.addWidget(self.component_name_input, 0, 3)
        grid.addWidget(self._field_label("单套数量", inspector), 1, 0)
        grid.addWidget(self.component_quantity_input, 1, 1)
        grid.addWidget(self._field_label("数量单位", inspector), 1, 2)
        grid.addLayout(unit_holder, 1, 3)
        grid.addWidget(self._field_label("客户提供单价", inspector), 2, 0)
        grid.addWidget(self.customer_price_input, 2, 1)
        grid.addWidget(self._field_label("币种 / 单位", inspector), 2, 2)
        grid.addLayout(price_meta, 2, 3)
        grid.addWidget(self.exclude_from_quote_input, 3, 1, 1, 3)
        grid.setColumnStretch(1, 1)
        grid.setColumnStretch(3, 1)
        inspector_layout.addLayout(grid)

        initial_category_key = self.category_labels[self.component_category.currentText()]
        inspector_layout.addWidget(self._field_label("标准规格", inspector))
        self.spec_editor = StructuredSpecEditor(initial_category_key, inspector)
        self.spec_editor.specs_changed.connect(self._on_structured_specs_changed)
        inspector_layout.addWidget(self.spec_editor)

        self.advanced_spec_toggle_button = ToggleButton("高级规格 JSON", inspector)
        self.advanced_spec_toggle_button.setChecked(False)
        self.advanced_spec_toggle_button.toggled.connect(self._toggle_advanced_spec_editor)
        inspector_layout.addWidget(
            self.advanced_spec_toggle_button, alignment=Qt.AlignmentFlag.AlignLeft
        )

        self.advanced_spec_container = QWidget(inspector)
        advanced_layout = QVBoxLayout(self.advanced_spec_container)
        advanced_layout.setContentsMargins(0, 0, 0, 0)
        advanced_layout.setSpacing(4)
        self.component_specifications_input = TextEdit(self.advanced_spec_container)
        self.component_specifications_input.setAutoResizeEnabled(False)
        self.component_specifications_input.setObjectName("MonoEditor")
        self.component_specifications_input.setPlaceholderText('{"size": "standard"}')
        self.component_specifications_input.setMinimumHeight(64)
        self.component_specifications_input.setMaximumHeight(82)
        self.component_specifications_input.textChanged.connect(self._on_spec_json_changed)
        advanced_layout.addWidget(self.component_specifications_input)
        self.advanced_spec_container.setVisible(False)
        inspector_layout.addWidget(self.advanced_spec_container)

        self.component_attributes_input = TextEdit(inspector)
        self.component_attributes_input.setAutoResizeEnabled(False)
        self.component_attributes_input.setObjectName("MonoEditor")
        self.component_attributes_input.setPlaceholderText('{"custom_finish": "foil"}')
        self.component_attributes_input.setMinimumHeight(52)
        self.component_attributes_input.setMaximumHeight(65)
        inspector_layout.addWidget(self._field_label("未计价自定义属性", inspector))
        inspector_layout.addWidget(self.component_attributes_input)
        inspector_layout.addStretch(1)

        self._update_other_component_fields(self.component_category.currentText())
        self.component_category.currentTextChanged.connect(self._update_other_component_fields)

        inspector_scroll.setWidget(inspector)
        bom_splitter.addWidget(top_section)
        bom_splitter.addWidget(inspector_scroll)
        bom_splitter.setSizes([290, 310])
        layout.addWidget(bom_splitter, 1)
        return page

    def _build_changes_page(self) -> QWidget:
        """Build the field-level change audit trail and undo tab."""
        page = QWidget(self)
        layout = QVBoxLayout(page)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)

        header = QHBoxLayout()
        header.setContentsMargins(0, 0, 0, 0)
        header.setSpacing(8)
        title = QLabel("配置变更记录", page)
        title.setObjectName("PanelTitle")
        self.undo_change_button = self._make_button(
            "撤销所选变更", page, icon_glyph=Icons.Undo
        )
        self.undo_change_button.clicked.connect(self._undo_selected_change)
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(self.undo_change_button)
        layout.addLayout(header)

        self.changes_table = QTableWidget(0, 4, page)
        self.changes_table.setHorizontalHeaderLabels(
            ["版本", "时间", "字段前后值", "撤销来源"]
        )
        self._configure_ledger_table(self.changes_table)
        changes_header = self.changes_table.horizontalHeader()
        changes_header.setStretchLastSection(False)
        for column in (0, 1, 3):
            changes_header.setSectionResizeMode(column, QHeaderView.ResizeMode.ResizeToContents)
        changes_header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        layout.addWidget(self.changes_table, 1)
        return page

    @staticmethod
    def _configure_ledger_table(table: QTableWidget, select_rows: bool = True) -> None:
        """Apply shared press-proof ledger defaults to a table widget."""
        table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        if select_rows:
            table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        table.setAlternatingRowColors(True)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(32)
        table.setShowGrid(True)
        table.setHorizontalScrollMode(QTableWidget.ScrollMode.ScrollPerPixel)

    @staticmethod
    def _field_label(text: str, parent: QWidget) -> QLabel:
        """Create a styled secondary field label."""
        label = QLabel(text, parent)
        label.setObjectName("FieldLabel")
        return label

    def _toggle_project_drawer(self, checked: bool) -> None:
        """Show or hide the collapsible project metadata drawer."""
        self.project_drawer.setVisible(checked)

    def _toggle_advanced_spec_editor(self, checked: bool) -> None:
        """Show or hide the collapsible raw JSON specification editor."""
        self.advanced_spec_container.setVisible(checked)

    def _on_structured_specs_changed(self, specs: dict) -> None:
        """Sync structured specification field edits into the JSON specifications input."""
        if self._syncing_specs:
            return
        self._syncing_specs = True
        try:
            formatted = json.dumps(specs, ensure_ascii=False, indent=2) if specs else "{}"
            self.component_specifications_input.setPlainText(formatted)
        finally:
            self._syncing_specs = False

    def _on_spec_json_changed(self) -> None:
        """Sync valid JSON specification edits back into the structured field inputs."""
        if self._syncing_specs:
            return
        self._sync_structured_specs_from_json()

    def _sync_structured_specs_from_json(self) -> None:
        """Parse the JSON specification text and populate StructuredSpecEditor if valid."""
        raw_text = self.component_specifications_input.toPlainText().strip()
        if not raw_text:
            parsed = {}
        else:
            try:
                parsed = json.loads(raw_text)
            except json.JSONDecodeError:
                return
            if not isinstance(parsed, dict):
                return
        self._syncing_specs = True
        try:
            self.spec_editor.set_values(parsed)
        finally:
            self._syncing_specs = False

    def _on_privacy_acknowledged(self, checked: bool) -> None:
        """Collapse or expand the privacy notice text when the user toggles acknowledgement."""
        self.privacy_strip.setProperty("acknowledged", "true" if checked else "false")
        repolish(self.privacy_strip)
        self.chat_privacy_notice.setVisible(not checked)

    def _update_banner_header(self) -> None:
        """Sync project title, version badge, and completeness bar inside the quote banner."""
        project = self.workspace.current_project
        if project is None:
            self.project_title_label.setText("未选择项目")
            self.version_tag_label.setText("v0")
        else:
            self.project_title_label.setText(project.get("name", "未命名项目"))
            self.version_tag_label.setText(f"v{project.get('version', 0)}")

        completeness = compute_bom_completeness(
            self.workspace.bom, self.workspace.quote_state
        )
        self.completeness_bar.setValue(completeness.percent)
        if completeness.missing_count > 0:
            self.completeness_label.setText(
                f"配置完整度 {completeness.percent}% · 待补齐 {completeness.missing_count} 项"
            )
        elif completeness.confirmed_count == 0:
            self.completeness_label.setText("配置完整度 0% · 待添加配件")
        else:
            self.completeness_label.setText(
                f"配置完整度 {completeness.percent}% · 关键规格已齐"
            )

    def _is_writable(self) -> bool:
        """Return whether server write operations are currently allowed."""
        return not self.workspace.offline and self.workspace.write_block_reason is None

    def _update_toolbar_undo_state(self) -> None:
        """Enable quick toolbar undo when writes are permitted and change history is non-empty."""
        self.toolbar_undo_button.setEnabled(
            self._is_writable() and self.changes_table.rowCount() > 0
        )

    def _refresh_ledger_views(self) -> None:
        """Reload BOM, change history, and quotes together with a single banner refresh."""
        self._show_bom(self.workspace.bom)
        component_draft = self.workspace.draft_for().get("component")
        if component_draft:
            self._restore_component_draft(component_draft)
        self._refresh_changes()
        self._show_quotes()

    def _update_connection_chrome(self) -> None:
        """Refresh alert bar, connection badge, pending-operation button, and subject button label."""
        pending_count = len(self.workspace.pending_operations)
        self.pending_operation_button.setText(
            f"待确认 ({pending_count})" if pending_count else "待确认"
        )
        self.pending_operation_button.setVisible(pending_count > 0)
        raw_nickname = (
            self.workspace.subject.get("nickname")
            if isinstance(self.workspace.subject, dict)
            else None
        )
        subject_nickname = raw_nickname.strip() if isinstance(raw_nickname, str) else ""
        self.subject_button.setText(subject_nickname or "访问主体")

        if self.workspace.write_block_reason == "client_api_incompatible":
            self.connection_status_label.setText(
                "客户端与服务端 API 版本不兼容。已保留本机内容并阻止所有写入，请获取匹配的客户端版本。"
            )
            self.alert_bar.setProperty("severity", "danger")
            self.alert_bar.setVisible(True)
            self.connection_badge.setText("API 不兼容")
            self.connection_badge.setProperty("state", "danger")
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
            self.alert_bar.setProperty("severity", "warning")
            self.alert_bar.setVisible(True)
            self.connection_badge.setText("离线缓存")
            self.connection_badge.setProperty("state", "warning")
        elif self.workspace.write_block_reason == "subject_session_revoked":
            self.connection_status_label.setText(
                "当前访问主体会话已失效，所有写入已暂停。请重新授权后继续。"
            )
            self.alert_bar.setProperty("severity", "danger")
            self.alert_bar.setVisible(True)
            self.connection_badge.setText("会话失效")
            self.connection_badge.setProperty("state", "danger")
        elif pending_count > 0:
            self.connection_status_label.setText(
                f"有 {pending_count} 项待确认写入操作，请点击「待确认」查询服务端回执。"
            )
            self.alert_bar.setProperty("severity", "warning")
            self.alert_bar.setVisible(True)
            self.connection_badge.setText("待确认")
            self.connection_badge.setProperty("state", "warning")
        else:
            self.connection_status_label.setText(f"已连接 · {TEST_BUILD_LABEL}")
            self.alert_bar.setVisible(False)
            self.connection_badge.setText("已连接")
            self.connection_badge.setProperty("state", "ok")

        repolish(self.alert_bar)
        repolish(self.connection_badge)

    def _refresh_projects(self) -> None:
        """Reload project selector, toolbar permissions, and all ledger views from workspace state."""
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
            label = (
                f"{project['name']}（离线缓存）"
                if project.get("offline_cache")
                else project["name"]
            )
            self.project_selector.addItem(label)
            self.project_ids.append(project["project_id"])
            if project["project_id"] == current_id:
                selected_index = index
        self.project_selector.setCurrentIndex(selected_index)
        self.project_selector.blockSignals(False)

        writable = self._is_writable()
        has_project = self.workspace.current_project is not None
        self.save_button.setEnabled(has_project and writable)
        self.preview_quote_button.setEnabled(has_project and writable)
        self.create_button.setEnabled(writable)
        self.add_component_button.setEnabled(has_project and writable)
        self.save_component_button.setEnabled(has_project and writable)
        self.component_inspector.setEnabled(has_project)
        self.production_set_count_input.setEnabled(has_project)
        self.save_production_count_button.setEnabled(has_project and writable)
        self.chat_input.setEnabled(has_project)
        self.chat_input.setPlaceholderText(
            "描述要补充或修改的配件信息" if has_project else "请先新建或选择项目"
        )
        self.send_chat_button.setEnabled(has_project and writable)
        self.reload_bom_button.setEnabled(has_project and not self.workspace.offline)
        self.undo_change_button.setEnabled(has_project and writable)
        self.preview_options_button.setEnabled(has_project and writable)
        self.confirm_quote_button.setEnabled(False)

        self._update_connection_chrome()
        if self.workspace.quote_options is None:
            self._clear_quote_options_view()
        self._refresh_ledger_views()
        self._show_chat()
        if self.workspace.current_project:
            self._show_project(self.workspace.current_project)
        else:
            self.name_input.clear()
            self.brief_input.clear()
            self.chat_input.clear()
            self.local_draft_label.setText("未选择项目")
        self._loading_form = previous_loading_state

    def _select_project(self, index: int) -> None:
        """Switch the active project from the toolbar selector and reload all views."""
        if index < 0:
            return
        project_id = self.project_ids[index]
        try:
            project = self.workspace.select_project(project_id)
        except ApiError as error:
            self.statusBar().showMessage(_error_message(error))
            return
        previous_loading_state = self._loading_form
        self._loading_form = True
        try:
            self._clear_quote_options_view()
            self._refresh_ledger_views()
            self._show_chat()
            self._show_project(project)
            writable = self._is_writable()
            self.save_button.setEnabled(writable)
            self.preview_quote_button.setEnabled(writable)
            self.preview_options_button.setEnabled(writable)
        finally:
            self._loading_form = previous_loading_state

    def _create_project(self) -> None:
        """Create a new configuration project on the server and refresh the workbench."""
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
            self.workspace.clear_project_metadata_draft(previous_project_id)
        self._refresh_projects()
        self.statusBar().showMessage("配置项目已提交到服务端")

    def _save_project(self) -> None:
        """Save project name and brief changes to the server using optimistic versioning."""
        name = self.name_input.text()
        content = {"brief": self.brief_input.toPlainText()}
        if not self._run_versioned_edit(
            lambda version: self.workspace.save_project(name, content, version),
            "项目内容已保存到服务端",
        ):
            return
        self._refresh_projects()

    def _reload_bom(self) -> None:
        """Reload the authoritative BOM from the server and refresh dependent views."""
        try:
            self.workspace.reload_bom()
        except ApiError as error:
            self.statusBar().showMessage(_error_message(error))
            return
        self._refresh_ledger_views()
        self.statusBar().showMessage("配件清单已从服务端重新加载")

    def _send_chat_message(self) -> None:
        """Validate privacy acknowledgement and send a configuration chat message to the server."""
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
        tool_steps = result.get("tool_steps", [])
        tool_count = sum(step["status"] in {"committed", "completed"} for step in tool_steps)
        if result.get("failed"):
            self.statusBar().showMessage("AI 服务未完成，消息和已提交变更已保存")
        elif any(step["status"] == "pending" for step in tool_steps):
            self.statusBar().showMessage("消息已保存，请确认 AI 提议的配件变更")
        else:
            self.statusBar().showMessage(f"消息已保存，完成 {tool_count} 项工具操作")

    def _show_chat(self) -> None:
        """Render persisted conversation messages as press-proof HTML in the transcript box."""
        if not hasattr(self, "chat_history"):
            return
        if not self.workspace.chat_messages:
            self.chat_history.clear()
            return
        self.chat_history.setHtml(format_chat_transcript_html(self.workspace.chat_messages))
        QTimer.singleShot(0, self.chat_history, self._scroll_to_latest_message)

    def _scroll_to_latest_message(self) -> None:
        """Scroll once after Qt has laid out the transcript at its visible size."""
        scrollbar = self.chat_history.verticalScrollBar()
        if scrollbar is not None:
            scrollbar.setValue(scrollbar.maximum())

    def _save_production_count(self) -> None:
        """Validate and save the production set count to recalculate BOM totals."""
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
        self._clear_local_draft_field("production_set_count")
        self._refresh_ledger_views()

    def _start_new_component(self) -> None:
        """Open a blank component form without changing the saved BOM."""
        if self.bom_table.currentRow() >= 0:
            self._clear_component_form()
            self._clear_local_draft_field("component")
        self.component_name_input.setFocus()

    def _set_component_editor_mode(self, editing: bool) -> None:
        """Keep inspector controls consistent with the selected entry."""
        self.component_inspector_title.setText("编辑条目" if editing else "新增条目")
        self.component_category.setEnabled(not editing)
        self.remove_component_button.setEnabled(editing and self._is_writable())

    def _create_component(self) -> None:
        """Create a new BOM entry from the inspector form."""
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
        self._refresh_ledger_views()
        self._clear_component_form()
        self._clear_local_draft_field("component")

    def _clear_component_form(self) -> None:
        """Prepare a blank inspector form for the next new BOM entry."""
        previous_loading_state = self._loading_form
        self._loading_form = True
        try:
            self.bom_table.clearSelection()
            self.bom_table.setCurrentCell(-1, -1)
            self.component_name_input.clear()
            self.component_quantity_input.clear()
            self.component_unit.setCurrentIndex(0)
            self.component_unit_input.setText("piece")
            self.customer_price_input.clear()
            self.customer_price_currency.setCurrentText("CNY")
            self.quote_unit_input.setText("piece")
            self.exclude_from_quote_input.setChecked(False)
            self.component_specifications_input.setPlainText("{}")
            self.component_attributes_input.setPlainText("{}")
            self._set_component_editor_mode(editing=False)
        finally:
            self._loading_form = previous_loading_state

    def _save_component(self) -> None:
        """Save the inspector as a new entry or update its selected entry."""
        row = self.bom_table.currentRow()
        if row < 0:
            self._create_component()
            return
        try:
            quantity = self._positive_integer(self.component_quantity_input.text())
            entry_id = self.bom_table.item(row, 0).text()
            selected_component = next(
                component
                for component in self.workspace.bom["items"]
                if component["entry_id"] == entry_id
            )
            selected_category = self.category_labels[self.component_category.currentText()]
            if selected_category != selected_component["category"]:
                raise ValueError("配件类别不可直接修改，请添加新条目后再移除旧条目")
            component = self._component_payload(quantity, include_category=False)
            specifications = component["specifications"]
            for field in selected_component["specifications"].keys() - specifications.keys():
                specifications[field] = None
            if selected_component.get("customer_unit_price"):
                component.setdefault("customer_unit_price", None)
        except (ValueError, json.JSONDecodeError) as error:
            self.statusBar().showMessage(f"配件信息无效：{error}")
            return
        if not self._run_versioned_edit(
            lambda version: self.workspace.update_component(entry_id, component, version),
            "所选配件条目已保存到服务端",
        ):
            return
        self._refresh_ledger_views()
        self._clear_local_draft_field("component")

    def _remove_component(self) -> None:
        """Explicitly remove the currently selected BOM entry from the server."""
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
        self._refresh_ledger_views()
        self._clear_component_form()
        self._clear_local_draft_field("component")

    def _preview_quote(self) -> None:
        """Request an unsaved quote preview from the server and display it in the banner and details."""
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
        history_count = len(self.workspace.quote_state.get("history", []))
        self.quote_status_label.setText(
            "报价预览 · 未保存 · "
            f"{'部分报价' if preview.get('is_partial') else '完整报价'}"
        )
        self.price_hero_label.setText(f"{format_money_fen(preview['per_set_fen'])} / 套")
        self.price_sub_label.setText(
            f"整批 {format_money_fen(preview['total_fen'])} · {history_count} 版历史"
        )
        self.confirm_quote_button.setEnabled(True)
        self.statusBar().showMessage("报价预览已生成，保存本次报价后会写入历史")

    def _confirm_quote(self) -> None:
        """Persist the active quote preview to the server history."""
        try:
            self.workspace.confirm_quote()
        except ApiError as error:
            if error.code in {"project_version_conflict", "quote_blocked"}:
                self.workspace.reload_quotes()
                self._show_quotes()
            self.statusBar().showMessage(_error_message(error))
            return
        self._show_quotes()
        self.statusBar().showMessage("报价已保存到服务端")

    def _clear_quote_options_view(self) -> None:
        """Reset the quote option cards, options table, details box, and budget conflict controls."""
        self.quote_option_cards.clear()
        self.quote_options_table.setRowCount(0)
        self.quote_option_details.clear()
        self.apply_quote_option_button.setEnabled(False)
        self.accept_budget_conflict_checkbox.setChecked(False)
        self.accept_budget_conflict_checkbox.setEnabled(False)

    def _select_quote_option_by_level(self, level: str) -> None:
        """Select the quote options table row matching a clicked quote option card level."""
        for row in range(self.quote_options_table.rowCount()):
            item = self.quote_options_table.item(row, 0)
            if item is not None and item.data(Qt.ItemDataRole.UserRole) == level:
                self.quote_options_table.selectRow(row)
                return

    def _preview_quote_options(self) -> None:
        """Preview economy, standard, and premium options respecting locked hard constraints."""
        self._clear_quote_options_view()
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
                self._refresh_ledger_views()
            self.statusBar().showMessage(_error_message(error))
            return
        except ValueError as error:
            self.statusBar().showMessage(f"方案输入无效：{error}")
            return

        options = result["options"]
        self.quote_option_cards.set_options(options)
        self.quote_options_table.setRowCount(len(options))
        for row, option in enumerate(options):
            difference_text = format_price_delta_fen(option["difference_from_standard_fen"])
            values = [
                option["label"],
                format_money_fen(option["per_set_fen"]),
                format_money_fen(option["total_fen"]),
                difference_text,
                option["difference_reason"],
                option["budget_message"] or "预算内 / 未设预算",
            ]
            for column, value in enumerate(values):
                item = QTableWidgetItem(value)
                if column == 0:
                    item.setData(Qt.ItemDataRole.UserRole, option["level"])
                self.quote_options_table.setItem(row, column, item)
        if options:
            self.quote_options_table.selectRow(0)
        self.statusBar().showMessage("三档方案仅为预览，选择并应用后才会保存配置和报价版本")

    def _show_selected_quote_option(self) -> None:
        """Display pre-apply summary, specification diffs, highlight the option card, and update conflict state."""
        row = self.quote_options_table.currentRow()
        if row < 0 or self.workspace.quote_options is None:
            self.quote_option_cards.set_selected_level(None)
            self.apply_quote_option_button.setEnabled(False)
            self.accept_budget_conflict_checkbox.setEnabled(False)
            return
        level = self.quote_options_table.item(row, 0).data(Qt.ItemDataRole.UserRole)
        self.quote_option_cards.set_selected_level(level)
        option = next(
            item
            for item in self.workspace.quote_options["options"]
            if item["level"] == level
        )
        changes = option["changes"]
        locked_count = sum(len(fields) for fields in self._selected_hard_constraints().values())
        current_quote = self.workspace.quote_state.get("current_quote")
        if current_quote:
            current_summary = (
                f"当前 {format_money_fen(current_quote['total_fen'])}"
                f"（{format_money_fen(current_quote['per_set_fen'])} / 套）"
            )
        else:
            current_summary = "当前尚无已保存报价"
        selected_summary = (
            f"所选{option['label']} {format_money_fen(option['total_fen'])}"
            f"（{format_money_fen(option['per_set_fen'])} / 套）"
        )
        details = [
            f"应用前确认：{current_summary} → {selected_summary} · 已锁定 {locked_count} 项硬性约束"
        ]
        change_lines = [
            f"{change['component_name']}：{change['field_label']} {change['from']} → {change['to']}。"
            f"{change['reason']}"
            for change in changes
        ]
        if change_lines:
            details.extend(change_lines)
        else:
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
        """Apply the chosen quote option atomically and reload BOM, changes, and quotes."""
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
            self.workspace.apply_quote_option(level, accept_budget_conflict)
        except ApiError as error:
            if error.code in {
                "project_version_conflict",
                "quote_blocked",
                "quote_rule_version_conflict",
            }:
                self.workspace.clear_quote_options()
                self._clear_quote_options_view()
                self.workspace.reload_current_project()
                self._show_bom(self.workspace.bom)
                self._show_quotes()
            self.statusBar().showMessage(_error_message(error))
            return
        self._clear_quote_options_view()
        self._refresh_ledger_views()
        self.statusBar().showMessage(
            f"已应用{option['label']}方案并保存报价，可在变更记录中撤销"
        )

    def _read_option_budget(self) -> int | None:
        """Parse optional whole-batch CNY budget input into integer fen."""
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
        """Collect all checked specification constraints from the constraints table."""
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
        """Populate the quote banner summary, history table, and selected quote line items."""
        quote_state = self.workspace.quote_state
        blockers = quote_state.get("blocking_fields", [])
        current_quote = quote_state.get("current_quote")
        history = quote_state.get("history", [])
        if blockers:
            descriptions = [
                f"{item['component_name']}缺少{item['label']}" for item in blockers
            ]
            self.quote_status_label.setText("暂不能生成新报价。" + "；".join(descriptions))
            self.price_hero_label.setText("待补齐")
            self.price_sub_label.setText(f"缺 {len(blockers)} 项必填 · {len(history)} 版历史")
        elif current_quote:
            self.quote_status_label.setText(
                f"当前{'部分' if current_quote.get('is_partial') else '完整'}报价 · "
                f"{format_timestamp_short(current_quote.get('created_at'))}"
            )
            self.price_hero_label.setText(f"{format_money_fen(current_quote['per_set_fen'])} / 套")
            self.price_sub_label.setText(
                f"整批 {format_money_fen(current_quote['total_fen'])} · {len(history)} 版历史"
            )
        elif history:
            self.quote_status_label.setText("最新报价不对应当前配置，请重新预览并保存。")
            self.price_hero_label.setText("待重算")
            self.price_sub_label.setText(f"配置已变更 · {len(history)} 版历史")
        else:
            self.quote_status_label.setText("当前配置尚无已保存报价。")
            self.price_hero_label.setText("待报价")
            self.price_sub_label.setText("整批 — · 0 版历史")

        self._update_banner_header()
        self.confirm_quote_button.setEnabled(False)
        self.displayed_quotes = history
        self.quote_history_table.setRowCount(len(history))
        selected_row = -1
        for row, quote in enumerate(history):
            values = [
                format_timestamp_short(quote.get("created_at")),
                format_money_fen(quote["total_fen"]),
                format_money_fen(quote["per_set_fen"]),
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
        """Load line items for the currently selected quote history row."""
        row = self.quote_history_table.currentRow()
        if row < 0 or row >= len(self.displayed_quotes):
            return
        self._show_quote_details(self.displayed_quotes[row])

    def _show_quote_details(self, quote: dict) -> None:
        """Populate the 8-column quote detail table from a quote payload."""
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
                    else f"{format_money_fen(item['base_unit_price_fen'])} / "
                    f"{format_money_fen(item['average_unit_price_fen'])}"
                ),
                _format_specification_factor(item),
                tier_basis,
                format_money_fen(item.get("setup_fee_fen", 0)),
                format_money_fen(item["line_total_fen"]),
                (
                    f"已排除：{item.get('reason', '客户明确同意')}"
                    if not item.get("included_in_quote", True)
                    else assumptions
                ),
            ]
            for column, value in enumerate(values):
                self.quote_detail_table.setItem(row, column, QTableWidgetItem(value))

    def _run_versioned_edit(self, operation, success_message: str) -> bool:
        """Execute an optimistic-versioned write and resolve server conflicts interactively."""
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
        """Populate the change audit table from cached workspace change records."""
        records = self.workspace.list_changes(use_cache=True)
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
                format_timestamp_short(record.get("created_at")),
                fields,
                str(record["undo_of"] or ""),
            ]
            for column, value in enumerate(values):
                self.changes_table.setItem(row, column, QTableWidgetItem(value))
        self._update_toolbar_undo_state()

    def _undo_latest_change(self) -> None:
        """Select and undo the most recent configuration change from the top toolbar."""
        if self.changes_table.rowCount() == 0:
            self.statusBar().showMessage("没有可撤销的配置变更")
            return
        self.changes_table.selectRow(0)
        self._undo_selected_change()

    def _undo_selected_change(self) -> None:
        """Undo the selected change version by submitting a compensating change."""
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
        """Build a component API payload from the current BOM inspector inputs."""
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
        """Toggle category-specific controls and switch StructuredSpecEditor fields."""
        if not self._loading_form:
            self.component_specifications_input.setPlainText("{}")
            self.component_attributes_input.setPlainText("{}")
        is_other = category_label == "其他配件"
        self.component_unit_input.setVisible(is_other)
        self.customer_price_input.setVisible(True)
        self.customer_price_currency.setVisible(True)
        self.quote_unit_input.setVisible(True)
        self.exclude_from_quote_input.setVisible(is_other)
        self.component_unit.setVisible(not is_other)
        if not is_other:
            self.exclude_from_quote_input.setChecked(False)
        category_key = self.category_labels.get(category_label, "other")
        self.spec_editor.set_category(category_key)
        self._sync_structured_specs_from_json()

    def _show_bom(self, bom: dict) -> None:
        """Render BOM entries into the table and synchronize production count and constraints."""
        current_row = self.bom_table.currentRow()
        current_entry = self.bom_table.item(current_row, 0) if current_row >= 0 else None
        selected_entry_id = current_entry.text() if current_entry is not None else None
        draft = self.workspace.draft_for()
        component_draft = draft.get("component")
        is_new_component_draft = bool(component_draft) and not component_draft.get("entry_id")
        selected_row = -1 if is_new_component_draft else 0
        previous_loading_state = self._loading_form
        self._loading_form = True
        try:
            count = draft.get("production_set_count", str(bom["production_set_count"]))
            self.production_set_count_input.setText(count)
            self.bom_count_label.setText(f"{len(bom['items'])} 项")
            self.bom_table.clearSelection()
            self.bom_table.setRowCount(len(bom["items"]))
            for row, item in enumerate(bom["items"]):
                if not is_new_component_draft and item["entry_id"] == selected_entry_id:
                    selected_row = row
                label = self.category_key_to_label[item["category"]]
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
                    format_specifications_summary(
                        item.get("specifications"),
                        item.get("unpriced_attributes"),
                        self.specification_labels,
                    ),
                    f"{item['quantity_per_set']} {item.get('quantity_unit', 'piece')}",
                    f"{item['total_quantity']} {item.get('quantity_unit', 'piece')}",
                    pricing_status,
                ]
                for column, value in enumerate(values):
                    self.bom_table.setItem(row, column, QTableWidgetItem(value))
            if bom["items"]:
                if selected_row >= 0:
                    self.bom_table.selectRow(selected_row)
                else:
                    self.bom_table.setCurrentCell(-1, -1)
                    self._set_component_editor_mode(editing=False)
            else:
                self._clear_component_form()
            self._show_option_constraints(bom)
        finally:
            self._loading_form = previous_loading_state

    def _show_option_constraints(self, bom: dict) -> None:
        """Rebuild the checkable hard-constraints table and sync the left constraints strip."""
        constraints = self.option_constraints_table
        constraints.blockSignals(True)
        try:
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
        finally:
            constraints.blockSignals(False)
        self._sync_constraints_strip()

    def _on_constraint_item_changed(self, item: QTableWidgetItem) -> None:
        """Refresh the left pinned constraints strip whenever a lock checkbox changes."""
        if item.column() == 4:
            self._sync_constraints_strip()

    def _sync_constraints_strip(self) -> None:
        """Push current production set count and checked hard constraints to the chat strip."""
        self.constraints_strip.set_constraints(
            self.workspace.bom.get("production_set_count"),
            self._selected_hard_constraints(),
            self.workspace.bom.get("items"),
        )

    def _load_selected_component(self) -> None:
        """Populate the BOM inspector inputs from the currently selected table row."""
        row = self.bom_table.currentRow()
        if row < 0:
            self._set_component_editor_mode(editing=False)
            return
        entry_id = self.bom_table.item(row, 0).text()
        item = next(
            (
                component
                for component in self.workspace.bom["items"]
                if component["entry_id"] == entry_id
            ),
            None,
        )
        if item is None:
            return
        previous_loading_state = self._loading_form
        self._loading_form = True
        try:
            self._set_component_editor_mode(editing=True)
            category = self.category_key_to_label[item["category"]]
            self.component_category.setCurrentText(category)
            self.component_name_input.setText(item["name"])
            self.component_quantity_input.setText(str(item["quantity_per_set"]))
            self.component_unit.setCurrentText(
                "打" if item.get("quantity_unit") == "dozen" else "个"
            )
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
            self._sync_structured_specs_from_json()
        finally:
            self._loading_form = previous_loading_state

    @staticmethod
    def _positive_integer(value: str) -> int:
        """Parse and validate a strictly positive integer string."""
        number = int(value)
        if number < 1:
            raise ValueError("数量必须为正整数")
        return number

    def _switch_subject(self) -> None:
        """Open the unified Fluent-Qt subject dialog and apply the chosen switch and draft action."""
        self.workspace.refresh_subject()
        has_current_project = (
            self.workspace.subject is not None and self.workspace.current_project is not None
        )
        dialog = SubjectDialog(self.workspace.subject, has_current_project, self)
        try:
            if dialog.exec() != ContentDialog.ResultPrimary:
                return
            mode, value, draft_decision = dialog.submission()
        finally:
            if hasattr(dialog, "clear_sensitive_inputs"):
                dialog.clear_sensitive_inputs()
            if hasattr(dialog, "deleteLater"):
                dialog.deleteLater()
        if not value:
            self.statusBar().showMessage(
                "请输入客户访问密钥" if mode == "access_key" else "请输入新访问主体展示昵称"
            )
            return

        previous_subject_id = (
            self.workspace.subject["subject_id"] if self.workspace.subject else None
        )
        try:
            if mode == "trial":
                self.workspace.switch_to_trial_subject(value)
                success_message = f"已切换到新的试用访问主体「{value}」"
            else:
                self.workspace.authorize_with_key(value)
                success_message = "客户访问密钥已兑换，访问主体会话已安全保存"
        except ApiError as error:
            self.statusBar().showMessage(_error_message(error))
            return

        drafts_cleared = True
        if draft_decision == "discard" and previous_subject_id is not None:
            drafts_cleared = self.workspace.clear_subject_drafts(previous_subject_id)

        self._refresh_projects()
        if not drafts_cleared:
            success_message += "，本机存储受限，磁盘草稿未能确认清除"
        self.statusBar().showMessage(success_message)

    def _save_local_draft(self) -> None:
        """Persist changed project fields alongside any existing component draft."""
        project = self.workspace.current_project
        if self._loading_form or project is None:
            return
        draft = self.workspace.draft_for()
        for field, current, saved in (
            ("name", self.name_input.text(), project["name"]),
            ("brief", self.brief_input.toPlainText(), project.get("content", {}).get("brief", "")),
            ("chat_message", self.chat_input.toPlainText(), ""),
            ("production_set_count", self.production_set_count_input.text(),
             str(self.workspace.bom["production_set_count"])),
        ):
            if current != saved:
                draft[field] = current
            else:
                draft.pop(field, None)
        self.workspace.save_draft(project["project_id"], draft)
        self.local_draft_label.setText("未提交草稿" if draft else "已同步")

    def _save_component_draft(self) -> None:
        """Persist an edited component with the identifier of its current entry."""
        if self._loading_form or self.workspace.current_project is None:
            return
        draft = self.workspace.draft_for()
        row = self.bom_table.currentRow()
        entry_id = self.bom_table.item(row, 0).text() if row >= 0 else None
        draft["component"] = {
            "entry_id": entry_id,
            "category": self.component_category.currentData(),
            "name": self.component_name_input.text(),
            "quantity_per_set": self.component_quantity_input.text(),
            "component_unit": self.component_unit.currentText(),
            "quantity_unit": self.component_unit_input.text(),
            "specifications": self.component_specifications_input.toPlainText(),
            "attributes": self.component_attributes_input.toPlainText(),
            "customer_price": self.customer_price_input.text(),
            "customer_price_currency": self.customer_price_currency.currentText(),
            "quote_unit": self.quote_unit_input.text(),
            "excluded_from_quote": self.exclude_from_quote_input.isChecked(),
        }
        self.workspace.save_draft(self.workspace.current_project["project_id"], draft)
        self.local_draft_label.setText("未提交草稿")

    def _clear_local_draft_field(self, field: str) -> None:
        """Remove a committed or discarded field and refresh the draft indicator."""
        self.workspace.clear_draft_field(field)
        self.local_draft_label.setText("未提交草稿" if self.workspace.draft_for() else "已同步")

    def _recover_pending_operation(self) -> None:
        """Reconcile unknown-outcome writes with the server and let the user retry or discard."""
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
                self._update_connection_chrome()
                self.statusBar().showMessage("本机待查内容已丢弃，未重放写入")
        except ApiError as error:
            self.statusBar().showMessage(_error_message(error))

    def _show_project(self, project: dict) -> None:
        """Load project metadata and restore any saved encrypted local draft into form controls."""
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
            self._restore_component_draft(component)
        self._loading_form = previous_loading_state
        self.local_draft_label.setText("未提交草稿" if draft else "已同步")

    def _restore_component_draft(self, component: dict) -> None:
        """Restore a saved component draft without retargeting it to another BOM entry."""
        previous_loading_state = self._loading_form
        self._loading_form = True
        try:
            entry_id = component.get("entry_id")
            matching_row = next(
                (
                    row
                    for row in range(self.bom_table.rowCount())
                    if self.bom_table.item(row, 0).text() == entry_id
                ),
                None,
            )
            if matching_row is None:
                self._clear_component_form()
            else:
                self.bom_table.selectRow(matching_row)
            self.component_category.setCurrentIndex(
                max(0, self.component_category.findData(component.get("category")))
            )
            self.component_name_input.setText(component.get("name", ""))
            self.component_quantity_input.setText(component.get("quantity_per_set", ""))
            saved_unit = component.get("component_unit")
            if saved_unit in {"个", "打"}:
                self.component_unit.setCurrentText(saved_unit)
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
            self._sync_structured_specs_from_json()
        finally:
            self._loading_form = previous_loading_state


def _error_message(error: ApiError) -> str:
    """Translate an ApiError code into a concise user-facing Chinese status message."""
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
    """Format a before/after change value for conflict dialogs and audit records."""
    if not exists:
        return "（不存在）"
    if isinstance(value, str):
        return value
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _format_specification_factor(item: dict) -> str:
    """Format a quote line item's specification multiplier without exposing raw status enums."""
    if not item.get("included_in_quote", True) or item.get("pricing_status") == "customer_provided":
        return "—"
    raw_factor = item.get("specification_factor")
    if raw_factor is None or str(raw_factor).strip() == "":
        return "—"
    try:
        numeric = Decimal(str(raw_factor))
    except InvalidOperation:
        return f"×{raw_factor}"
    return f"×{numeric:.2f}"
