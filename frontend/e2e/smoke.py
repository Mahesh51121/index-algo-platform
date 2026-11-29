"""Browser end-to-end check against a running stack (dashboard, API, worker, PostgreSQL).

Usage: DASHBOARD_URL=http://localhost:8080 OPERATOR_TOKEN=... python e2e/smoke.py
Needs stored NIFTY 15m candles. Queues a real backtest from the UI and waits for the
worker's progress to arrive over /ws/v1/backtests and render, then visits every page.
"""
import asyncio
import os
import sys

from playwright.async_api import async_playwright

URL = os.environ.get("DASHBOARD_URL", "http://localhost:8080")
TOKEN = os.environ["OPERATOR_TOKEN"]
PAGES = ["/", "/market", "/strategies", "/patterns", "/signals", "/paper", "/trades", "/backtesting", "/reports"]


async def main() -> int:
    failures: list[str] = []
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        page = await browser.new_page(viewport={"width": 1440, "height": 900})
        page.on("pageerror", lambda e: failures.append(f"page error: {e}"))
        page.on("response", lambda r: failures.append(f"{r.status} {r.url}")
                if r.status >= 500 or (r.status >= 400 and "/api/" in r.url) else None)
        sockets: list[str] = []
        page.on("websocket", lambda ws: sockets.append(ws.url))

        await page.goto(URL)
        await page.fill("input[type=password]", TOKEN)
        await page.click("button[type=submit]")
        await page.wait_for_selector("nav")
        stored = await page.evaluate("JSON.stringify({...localStorage, ...sessionStorage}) + document.cookie")
        if TOKEN in stored:
            failures.append("token found in browser storage")

        await page.click("nav a[href='/backtesting']")
        await page.select_option("label:has-text('Signal source') select", "STR-01")
        await page.click("button:has-text('Run backtest')")
        await page.wait_for_selector("text=Backtest queued", timeout=10_000)
        # The result panel switches from the progress state to metrics once the worker finishes
        # and the COMPLETED message arrives over the backtest WebSocket.
        await page.wait_for_selector(".stat:has-text('Win rate')", timeout=180_000)
        if not any("/ws/v1/backtests/" in s for s in sockets):
            failures.append("no backtest WebSocket was opened")
        if any(TOKEN in s for s in sockets):
            failures.append("token appeared in a WebSocket URL")

        for path in PAGES:
            await page.click(f"nav a[href='{path}']")
            await page.wait_for_timeout(1500)
            if await page.query_selector(".state.error"):
                failures.append(f"error state on {path}")
        await browser.close()

    for f in failures:
        print("FAIL", f)
    print("e2e smoke:", "passed" if not failures else f"{len(failures)} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
