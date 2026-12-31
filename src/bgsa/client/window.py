from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QFormLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QToolBar,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import ComboBox, LineEdit, PrimaryPushButton, PushButton, TextEdit

from bgsa.client.api import ApiError
from bgsa.client.workbench import ProjectWorkspace


class WorkbenchWindow(QMainWindow):
    def __init__(self, workspace: ProjectWorkspace):
        super().__init__()
        self.workspace = workspace
        self.project_ids: list[str] = []
        self.setWindowTitle("BGSA 桌游配置助手 · 测试版")
        self.resize(980, 680)
        self._build_toolbar()
        self._build_project_editor()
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
        self.access_key_button.clicked.connect(self._authorize_with_key)
        toolbar.addWidget(self.access_key_button)

    def _build_project_editor(self) -> None:
        host = QWidget(self)
        layout = QVBoxLayout(host)
        layout.setContentsMargins(36, 30, 36, 24)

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
        form.addRow("项目名称", self.name_input)
        form.addRow("需求摘要", self.brief_input)
        layout.addSpacing(24)
        layout.addLayout(form)

        self.save_button = PrimaryPushButton("保存到服务端")
        self.save_button.clicked.connect(self._save_project)
        layout.addWidget(self.save_button, alignment=Qt.AlignmentFlag.AlignLeft)
        layout.addStretch(1)

        self.setCentralWidget(host)
        self.statusBar().showMessage("已连接 · 测试版")

    def _refresh_projects(self) -> None:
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
            self.project_selector.addItem(project["name"])
            self.project_ids.append(project["project_id"])
            if project["project_id"] == current_id:
                selected_index = index
        self.project_selector.setCurrentIndex(selected_index)
        self.project_selector.blockSignals(False)
        self.save_button.setEnabled(self.workspace.current_project is not None)
        if self.workspace.current_project:
            self._show_project(self.workspace.current_project)
        else:
            self.name_input.clear()
            self.brief_input.clear()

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
        self.save_button.setEnabled(True)

    def _create_project(self) -> None:
        name = self.name_input.text().strip()
        if not name:
            name = f"我的配置项目 {len(self.workspace.projects) + 1}"
        try:
            self.workspace.create_project(name, self.brief_input.toPlainText())
        except ApiError as error:
            self.statusBar().showMessage(_error_message(error))
            return
        self._refresh_projects()
        self.statusBar().showMessage("配置项目已提交到服务端")

    def _save_project(self) -> None:
        try:
            self.workspace.save_project(
                self.name_input.text(), {"brief": self.brief_input.toPlainText()}
            )
        except ApiError as error:
            self.statusBar().showMessage(_error_message(error))
            return
        self._refresh_projects()
        self.statusBar().showMessage("项目内容已保存到服务端")

    def _authorize_with_key(self) -> None:
        access_key, accepted = QInputDialog.getText(
            self,
            "使用客户访问密钥",
            "输入管理员发放的密钥。密钥只用于兑换访问会话，不会保存在本机。",
            QLineEdit.EchoMode.Password,
        )
        if not accepted or not access_key.strip():
            return
        try:
            self.workspace.authorize_with_key(access_key.strip())
        except ApiError as error:
            self.statusBar().showMessage(_error_message(error))
            return
        self._refresh_projects()
        self.statusBar().showMessage("客户访问密钥已兑换，访问会话已安全保存")

    def _show_project(self, project: dict) -> None:
        self.name_input.setText(project["name"])
        self.brief_input.setPlainText(project.get("content", {}).get("brief", ""))


def _error_message(error: ApiError) -> str:
    if error.code == "trial_project_limit_reached":
        return "一次性试用模式仅允许创建一个配置项目。"
    if error.code == "project_creation_requires_access_key":
        return "新建配置项目需要有效的客户访问密钥和项目额度。"
    if error.code == "project_limit_reached":
        return "访问主体的项目额度已用完。"
    return f"服务端拒绝了请求（{error.code}，HTTP {error.status_code}）。"
