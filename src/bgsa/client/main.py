import sys

import fluentqt
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox
from fluentqt import Button

from bgsa.client.api import ApiError, BgsaApiClient
from bgsa.client.credentials import DpapiCredentialStore
from bgsa.client.local_state import DpapiLocalStateStore
from bgsa.client.settings import SERVICE_URL
from bgsa.client.theme import apply_workbench_theme
from bgsa.client.window import WorkbenchWindow
from bgsa.client.workbench import ProjectWorkspace, SubjectCredentialRequired


def main() -> None:
    """Launch the BGSA desktop client or run the packaged smoke test."""
    if QApplication.instance() is None:
        fluentqt.prepare_high_dpi_application()
    application = QApplication.instance() or QApplication(sys.argv)
    apply_workbench_theme(application)
    if "--smoke-test" in sys.argv[1:]:
        button = Button("BGSA smoke test")
        button.setFluentStyle(Button.ButtonStyle.Accent)
        button.close()
        return

    api = BgsaApiClient(SERVICE_URL)
    workspace = ProjectWorkspace(api, DpapiCredentialStore(), DpapiLocalStateStore())

    try:
        workspace.open()
    except SubjectCredentialRequired:
        nickname, accepted = QInputDialog.getText(
            None, "开始使用 BGSA", "请输入用于展示的昵称"
        )
        if not accepted:
            return
        try:
            workspace.open(nickname)
        except ApiError as error:
            QMessageBox.critical(None, "无法启动", f"服务端请求失败：{error.code}")
            return
    except ApiError as error:
        QMessageBox.critical(None, "无法恢复访问主体", f"服务端请求失败：{error.code}")
        return

    window = WorkbenchWindow(workspace)
    window.show()
    application.exec()
    api.close()


if __name__ == "__main__":
    main()
