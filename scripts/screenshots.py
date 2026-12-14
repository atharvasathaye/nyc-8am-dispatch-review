"""Screenshot every late-pickup page of the app and print the operations brief to PDF.

Runs in the `screenshots` GitHub Actions workflow (needs Playwright and Chromium):

    python scripts/screenshots.py --out docs/screenshots

Fails if any page shows a Streamlit exception or the brief does not print on one letter page."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "app"))
PAGES = ["monday", "challenge", "replay", "trust", "what-if", "ask-review", "brief"]


def wait_for(url: str, seconds: int = 90) -> None:
    end = time.time() + seconds
    while time.time() < end:
        try:
            if urllib.request.urlopen(url + "/_stcore/health", timeout=2).read() == b"ok":
                return
        except Exception:
            time.sleep(1)
    raise TimeoutError("streamlit did not start")


def settle(page) -> None:
    page.wait_for_load_state("networkidle")
    page.wait_for_selector('[data-testid="stAppViewContainer"]', timeout=60_000)
    end = time.time() + 60
    while time.time() < end and page.locator('[data-testid="stStatusWidget"]').count():
        time.sleep(0.5)
    time.sleep(2.5)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "docs" / "screenshots")
    ap.add_argument("--port", type=int, default=8599)
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    from playwright.sync_api import sync_playwright

    env = {**os.environ, "DR_RELIABILITY_DIR": str(ROOT / "reports" / "results" / "reliability")}
    app = subprocess.Popen([sys.executable, "-m", "streamlit", "run", str(ROOT / "app" / "streamlit_app.py"),
                            "--server.headless", "true", "--server.port", str(a.port),
                            "--browser.gatherUsageStats", "false"], env=env)
    url = f"http://localhost:{a.port}"
    report: dict = {"pages": {}, "brief": {}}
    try:
        wait_for(url)
        with sync_playwright() as p:
            browser = p.chromium.launch()
            for width, suffix in ((1440, ""), (390, "-phone")):
                ctx = browser.new_context(viewport={"width": width, "height": 900}, device_scale_factor=2 if suffix else 1)
                page = ctx.new_page()
                errors: list[str] = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                for key in PAGES if not suffix else ["monday", "brief"]:
                    t0 = time.time()
                    page.goto(f"{url}/{'' if key == 'monday' else key}")
                    settle(page)
                    if page.get_by_text("Page not found").count():
                        errors.append(f"page {key} not found")
                    if key == "challenge":
                        page.get_by_text("Hold the ride mix constant").click()
                        settle(page)
                    if key == "ask-review":
                        box = page.get_by_label("Question", exact=True)
                        box.fill("Why is number 1 on the list?")
                        box.press("Enter")
                        settle(page)
                    exc = page.locator('[data-testid="stException"]').all_inner_texts()
                    page.screenshot(path=str(a.out / f"{key}{suffix}.png"), full_page=True)
                    report["pages"][key + suffix] = {"seconds_to_settle": round(time.time() - t0, 1),
                                                     "exceptions": exc, "page_errors": list(errors)}
                    errors.clear()
                ctx.close()
            page = browser.new_page()
            page.goto((ROOT / "reports" / "ops-brief.html").as_uri())
            pdf = a.out / "ops-brief.pdf"
            page.pdf(path=str(pdf), format="Letter", print_background=False)
            pages = len(re.findall(rb"/Type\s*/Page[^s]", pdf.read_bytes()))
            report["brief"] = {"pdf_pages": pages}
            browser.close()
    finally:
        app.terminate()
    (a.out / "screenshots.json").write_text(json.dumps(report, indent=2))
    print(json.dumps(report, indent=2))
    bad = [k for k, v in report["pages"].items() if v["exceptions"] or v["page_errors"]]
    if bad or report["brief"].get("pdf_pages") != 1:
        print(f"problems: pages with errors {bad}, brief pages {report['brief'].get('pdf_pages')}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
