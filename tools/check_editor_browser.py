"""Real browser drag/undo acceptance. Requires a built frontend, Playwright and Chrome."""
import os
import socket
import sys
import tempfile
from pathlib import Path
from threading import Thread

import uvicorn
from playwright.sync_api import expect, sync_playwright


def check(home: str) -> None:
    os.environ["ICPLATO_HOME"] = home
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
    from app.main import app, store
    from app.model import CircuitDoc, Device, Layout, Wire

    other = store.require()
    group = store.catalog.create_project("Browser check")
    project = store.create("Browser drag", group_id=group["id"])
    original = CircuitDoc(name=project.name, devices=[
        Device(id=name, name=name, type="R", layout=Layout(x=x, y=0), params={"r": "1k"})
        for name, x in (("R1", 0), ("R2", 160))], wires=[
            Wire(id="bridge", points=[[0, -30], [0, -60], [160, -60], [160, -30]])])
    store.commit(original, project=project, author="test", summary="fixture", ops=[])
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        sock.listen()
        url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = Thread(target=server.run, kwargs={"sockets": [sock]})
        thread.start()
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(channel="chrome")
                page = browser.new_page(viewport={"width": 1400, "height": 880})
                errors = []
                page.on("pageerror", lambda e: errors.append(str(e)))
                page.goto(url, wait_until="networkidle")
                page.get_by_title("项目管理器").click()
                catalog = page.get_by_role("dialog", name="项目管理器")
                row = catalog.locator("details").filter(has=page.locator("summary").filter(has_text="Browser check"))
                schematic = row.get_by_role("button", name="Browser drag · v1")
                expect(schematic).not_to_be_visible()
                row.locator("summary").click()
                expect(schematic).to_be_visible()
                row.get_by_role("button", name="归档项目", exact=True).click()
                expect(row).to_have_count(0)
                catalog.locator('label').filter(has_text="已归档").locator("input").check()
                row.locator("summary").click()
                expect(schematic).to_be_visible()
                row.get_by_role("button", name="恢复项目").click()
                expect(row).to_have_count(0)
                catalog.locator('label').filter(has_text="已归档").locator("input").uncheck()
                row.locator("summary").click()
                schematic.click()
                expect(catalog).not_to_be_visible()
                sheet = page.locator(".canvas-wrap > svg > g")
                wire = sheet.locator(":scope > polyline")
                before = wire.get_attribute("points")
                # Simulate another client opening a different project behind this tab.
                assert page.request.post(f"{url}/api/projects/{other.id}/open").ok

                def point(x, y):
                    return sheet.evaluate("(g, [x,y]) => { const p = new DOMPoint(x,y)"
                                          ".matrixTransform(g.getScreenCTM()); return [p.x,p.y]; }", [x, y])

                def drag():
                    page.mouse.move(*point(0, 0))
                    page.mouse.down()
                    with page.expect_response("**/api/circuit/preview-move") as resp:
                        page.mouse.move(*point(40, 20))
                    assert resp.value.ok, resp.value.text()
                    frame = resp.value.json()
                    expect(wire).not_to_have_attribute("points", before)
                    assert project.version == 1
                    return frame

                drag()
                page.keyboard.press("Escape")
                page.mouse.up()
                expect(wire).to_have_attribute("points", before)
                assert project.version == 1
                frame = drag()
                with page.expect_response("**/api/circuit/apply") as resp:
                    page.mouse.up()
                assert resp.value.json()["payload"]["view"] == frame
                assert project.version == 2 and project.doc.device("R1").layout.x == 40
                page.get_by_title("撤销 Ctrl+Z").click()
                expect(wire).to_have_attribute("points", before)
                assert project.version == 3 and project.doc.canonical_json() == original.canonical_json()
                # An outdated edit must reload this project's latest document, not the active one.
                assert page.request.post(url + "/api/circuit/apply", data={"project_id": project.id,
                    "base_version": 3, "ops": [{"op": "update_device", "device_id": "R1",
                                                "params": {"r": "2k"}}]}).ok
                page.mouse.move(*point(0, 0)); page.mouse.down()
                page.mouse.move(*point(40, 20))
                with page.expect_response(f"**/api/project?project_id={project.id}"):
                    page.mouse.up()
                expect(page.get_by_title("项目管理器")).to_contain_text(project.name)
                expect(sheet.get_by_text("2k", exact=True)).to_be_visible()
                assert project.version == 4 and project.doc.device("R1").layout.x == 0
                assert store.active is other and other.version == 0
                assert not errors, errors
                browser.close()
        finally:
            server.should_exit = True
            thread.join()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="icplato-browser-") as tmp:
        check(tmp)
    print("Browser OK: project tree/archive/restore, preview, Escape, drop, undo and stale edit; second project unchanged.")
