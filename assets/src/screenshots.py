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

URL = os.environ.get("FLOWCOST_DASHBOARD", "http://localhost:8501").rstrip("/")
OUT = Path(__file__).resolve().parent.parent / "screenshots"
VIEWPORT = {"width": 1440, "height": 1000}
# file name -> page path (dashboard/app.py, st.navigation url_path)
PAGES = {
    "overview": "",
    "forecast": "forecast",
    "new-site": "new-site",
    "unit-cost": "unit-cost",
    "anomalies": "anomalies",
    "pr-cost": "pr-cost",
    "savings": "savings",
    "tags": "tags",
}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=os.environ.get("CHROME_PATH") or None)
        page = browser.new_page(viewport=VIEWPORT, device_scale_factor=1)
        for name, path in PAGES.items():
            page.goto(f"{URL}/{path}")
            page.locator("h1").first.wait_for(timeout=60_000)
            page.wait_for_load_state("networkidle")
            page.wait_for_timeout(3500)  # charts and the new-site estimate render after the page script
            page.screenshot(path=OUT / f"{name}.png")
            print(OUT / f"{name}.png")
        browser.close()


if __name__ == "__main__":
    main()
