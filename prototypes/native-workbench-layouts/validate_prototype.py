"""Capture and smoke-test the throwaway native-workbench layout prototype."""

from pathlib import Path

from playwright.sync_api import sync_playwright


ROOT = Path(__file__).resolve().parent
PAGE_URL = (ROOT / "index.html").as_uri()


def main() -> None:
    errors: list[str] = []
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1600, "height": 1000}, device_scale_factor=1)
        page.on("pageerror", lambda error: errors.append(str(error)))

        for key, name in (
            ("a", "三栏并置工作台"),
            ("b", "BOM 主画布 + 对话停靠栏"),
            ("c", "分步配置 + 即时顾问"),
        ):
            page.goto(f"{PAGE_URL}?variant={key}", wait_until="load")
            assert name in page.locator(".variant-name").inner_text()
            assert page.get_by_text("测试版", exact=True).count() == 1
            assert page.get_by_text("已连接", exact=True).count() == 1
            assert "当前报价" in page.locator("body").inner_text()
            page.screenshot(path=str(ROOT / f"layout-{key}.png"), full_page=True)

        page.goto(f"{PAGE_URL}?variant=a", wait_until="load")
        page.keyboard.press("ArrowRight")
        assert "BOM 主画布" in page.locator(".variant-name").inner_text()
        assert page.url.endswith("?variant=b")

        page.get_by_role("button", name="下一个布局").click()
        assert "分步配置" in page.locator(".variant-name").inner_text()

        browser.close()

    if errors:
        raise AssertionError(f"Browser errors: {errors}")
    print("Verified 3 layout variants, connection/version labels, quote state, keyboard cycling, and URL switching.")


if __name__ == "__main__":
    main()
