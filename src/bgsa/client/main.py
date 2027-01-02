import sys

import fluentqt
from PySide6.QtWidgets import QApplication, QInputDialog, QMessageBox
from fluentqt import Button

from bgsa.client.api import ApiError, BgsaApiClient
from bgsa.client.credentials import CredentialStoreWithMemoryFallback, DpapiCredentialStore
from bgsa.client.local_state import DpapiLocalStateStore, LocalStateStoreWithMemoryFallback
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
    credential_store = CredentialStoreWithMemoryFallback(DpapiCredentialStore())
    local_state_store = LocalStateStoreWithMemoryFallback(DpapiLocalStateStore())
    storage_warning_error: PermissionError | None = None
    window: WorkbenchWindow | None = None

    def show_storage_fallback_warning(error: PermissionError) -> None:
        nonlocal storage_warning_error
        if window is not None:
            window.show_storage_warning()
        if storage_warning_error is not None:
            return
        storage_warning_error = error
        if window is not None:
            _show_local_storage_fallback_warning(error, window)

    credential_store.permission_notice = show_storage_fallback_warning
    local_state_store.permission_notice = show_storage_fallback_warning
    workspace = ProjectWorkspace(api, credential_store, local_state_store)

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
        except PermissionError as error:
            _show_local_data_error(error)
            return
    except ApiError as error:
        QMessageBox.critical(None, "无法恢复访问主体", f"服务端请求失败：{error.code}")
        return
    except PermissionError as error:
        _show_local_data_error(error)
        return

    window = WorkbenchWindow(workspace)
    window.show()
    application.processEvents()
    if storage_warning_error is not None:
        _show_local_storage_fallback_warning(storage_warning_error, window)
    application.exec()
    api.close()


def _show_local_data_error(error: PermissionError) -> None:
    """Show the inaccessible local-data path instead of letting startup crash."""
    details = f"文件位置 {error.filename}" if error.filename else "文件位置未知"
    QMessageBox.critical(
        None,
        "本机数据无法访问",
        f"BGSA 无法读取或保存本机访问主体数据。\n{details}\n"
        "请检查该文件及其上级目录的权限，然后重新启动。",
    )


def _show_local_storage_fallback_warning(
    error: PermissionError, parent: WorkbenchWindow | None = None
) -> None:
    """Warn that session credentials, drafts, and recovery data cannot be saved to disk."""
    file_location = f"本机文件位置 {error.filename}" if error.filename else "本机文件位置未知"
    QMessageBox.warning(
        parent,
        "本机数据无法保存",
        "Windows 拒绝访问本机数据。无法保存的会话、草稿、缓存和待确认操作只保存在内存，"
        "关闭后会丢失。本机原文件仍保留，已提交的配置可从服务端恢复。\n"
        "请先备份未提交的内容。若从受限目录运行，请将可信发布包完整解压到普通用户目录后启动。"
        "若仍无法保存，请检查数据目录的读写权限。\n"
        f"{file_location}",
    )


if __name__ == "__main__":
    main()
