"""Screenshots of the Streamlit dashboard for the README (assets/screenshots/*.png).

The dashboard must be running on the data of `make demo`:

    make dashboard
    uv run --with playwright python assets/src/screenshots.py

Browser: Playwright's own (`playwright install chromium`), or any Chrome via CHROME_PATH.
"""

from __future__ import annotations

import os
from pathlib import Path

from playwright.sync_api import sync_playwright

URL = os.environ.get("FLOWCOST_DASHBOARD", "http://localhost:8501/")
OUT = Path(__file__).resolve().parent.parent / "screenshots"
VIEWPORT = {"width": 1440, "height": 1000}
TABS = {
    "forecast": "Site forecast",
    "unit-cost": "Unit cost",
    "anomalies": "Anomalies",
    "new-site": "New site",
    "savings": "Savings",
    "tags": "Tags",
}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROME_PATH") or None)
        page = browser.new_page(viewport=VIEWPORT, device_scale_factor=1)
        page.goto(URL)
        page.get_by_role("tab", name=TABS["forecast"]).wait_for(timeout=60_000)
        for name, label in TABS.items():
            page.get_by_role("tab", name=label).click()
            if name == "new-site":
                page.get_by_role("button", name="Estimate").click()
            page.wait_for_timeout(2500)  # charts render after the tab switch
            panel = page.locator('[role="tabpanel"]:visible').first.bounding_box()
            height = min(VIEWPORT["height"], int(panel["y"] + panel["height"] + 40))
            page.screenshot(
                path=OUT / f"{name}.png", clip={"x": 0, "y": 90, "width": VIEWPORT["width"], "height": height - 90}
            )
            print(OUT / f"{name}.png")
        browser.close()


if __name__ == "__main__":
    main()
