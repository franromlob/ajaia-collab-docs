"""End-to-end browser smoke test (Playwright). Usage: python scripts/e2e_smoke.py [BASE_URL]
Requires a fresh database (it expects the seeded welcome document) and `playwright install chromium`."""
import sys
from pathlib import Path

from playwright.sync_api import expect, sync_playwright

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://localhost:8000"
SHOTS = Path(__file__).resolve().parent.parent / "docs" / "screenshots"
SHOTS.mkdir(parents=True, exist_ok=True)
MD = Path(__file__).resolve().parent.parent / "samples" / "sample-notes.md"

errors = []

with sync_playwright() as p:
    browser = p.chromium.launch()
    alice_ctx = browser.new_context(viewport={"width": 1366, "height": 860})
    page = alice_ctx.new_page()
    page.on("console", lambda m: errors.append(f"alice console {m.type}: {m.text}") if m.type == "error" else None)
    page.on("pageerror", lambda e: errors.append(f"alice pageerror: {e}"))

    page.goto(BASE)
    page.get_by_text("Alice Martin").click()
    expect(page.locator("#owned-list")).to_contain_text("Welcome to Ajaia Docs")
    page.screenshot(path=SHOTS / "01-alice-doc-list.png")

    # Create + rename + rich text
    page.click("#new-doc-btn")
    page.wait_for_function("location.hash.startsWith('#/d/')")
    page.fill("#title-input", "Q3 Product Plan")
    page.press("#title-input", "Enter")
    editor = page.locator(".ql-editor")
    editor.click()
    page.locator(".ql-header .ql-picker-label").click()
    page.locator(".ql-header .ql-picker-item[data-value='1']").click()
    page.keyboard.type("Q3 goals")
    page.keyboard.press("Enter")
    page.keyboard.press("Control+b"); page.keyboard.type("Bold"); page.keyboard.press("Control+b")
    page.keyboard.type(" ")
    page.keyboard.press("Control+i"); page.keyboard.type("italic"); page.keyboard.press("Control+i")
    page.keyboard.type(" ")
    page.keyboard.press("Control+u"); page.keyboard.type("underline"); page.keyboard.press("Control+u")
    page.keyboard.press("Enter")
    page.locator("button.ql-list[value='bullet']").click()
    page.keyboard.type("Ship the editor"); page.keyboard.press("Enter")
    page.keyboard.type("Ship sharing"); page.keyboard.press("Enter"); page.keyboard.press("Enter")
    page.locator("button.ql-list[value='ordered']").click()
    page.keyboard.type("First"); page.keyboard.press("Enter"); page.keyboard.type("Second")
    expect(page.locator("#save-status")).to_have_text("All changes saved", timeout=8000)
    page.screenshot(path=SHOTS / "02-editor-formatting.png")
    doc_url = page.url

    # Persistence after refresh
    page.reload()
    expect(page.locator("#title-input")).to_have_value("Q3 Product Plan")
    html = editor.inner_html()
    for tag in ("<h1>", "<strong>", "<em>", "<u>", "<ul>", "<ol>"):
        assert tag in html, f"missing {tag} after reload: {html}"
    print("persistence OK")

    # Share with Bob as viewer
    page.click("#share-btn")
    page.select_option("#share-user", "bob@ajaia.test")
    page.select_option("#share-role", "viewer")
    page.click("#share-form button[type=submit]")
    expect(page.locator("#share-list")).to_contain_text("Bob Chen")
    page.screenshot(path=SHOTS / "03-share-dialog.png")
    page.keyboard.press("Escape")

    # Import a markdown file as a new doc
    page.set_input_files("#import-new-input", str(MD))
    expect(page.locator("#title-input")).to_have_value("sample-notes", timeout=5000)
    assert "<ol>" in editor.inner_html() and "<strong>three</strong>" in editor.inner_html()
    page.screenshot(path=SHOTS / "04-imported-markdown.png")
    print("import OK")

    # Bob's view
    bob_ctx = browser.new_context(viewport={"width": 1366, "height": 860})
    bob = bob_ctx.new_page()
    bob.on("pageerror", lambda e: errors.append(f"bob pageerror: {e}"))
    bob.goto(BASE)
    bob.get_by_text("Bob Chen").click()
    expect(bob.locator("#shared-list")).to_contain_text("Q3 Product Plan")
    expect(bob.locator("#shared-list")).to_contain_text("Welcome to Ajaia Docs")
    bob.locator("#shared-list li", has_text="Q3 Product Plan").click()
    expect(bob.locator("#role-badge")).to_have_text("View only")
    assert bob.locator(".ql-editor").get_attribute("contenteditable") == "false"
    assert bob.locator("#share-btn").is_hidden()
    bob.screenshot(path=SHOTS / "05-bob-view-only.png")
    print("viewer OK")

    # Live update: Bob edits the welcome doc (editor), Alice sees it via polling
    bob.locator("#shared-list li", has_text="Welcome to Ajaia Docs").click()
    expect(bob.locator("#role-badge")).to_have_text("Can edit")
    bob.locator(".ql-editor").click()
    bob.keyboard.press("Control+End")
    bob.keyboard.press("Enter")
    bob.keyboard.type("Edited by Bob")
    expect(bob.locator("#save-status")).to_have_text("All changes saved", timeout=8000)
    page.locator("#owned-list li", has_text="Welcome to Ajaia Docs").click()
    expect(page.locator(".ql-editor")).to_contain_text("Edited by Bob", timeout=8000)
    print("collab polling OK")

    browser.close()

print("ERRORS:", errors or "none")
