"""Compare real transient results in copies of the RC and CMOS examples, then render the desktop."""
import os
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = (("proj_e0747679", "R1"), ("proj_2d2961ad", "MP"))


def check(home: Path) -> None:
    os.environ.update(ICPLATO_HOME=str(home), ICPLATO_NO_HTTP="1")
    sys.path[:0] = [str(ROOT / "backend"), str(ROOT)]
    shutil.copytree(ROOT / "libraries", home / "libraries")
    for pid, _ in EXAMPLES:
        source, target = ROOT / "projects" / pid, home / "projects" / pid
        target.mkdir(parents=True)
        for name in ("project.json", "circuit.json"):
            shutil.copy2(source / name, target / name)
        if (source / "worktrees").exists():
            shutil.copytree(source / "worktrees", target / "worktrees")

    from app.connectivity import build_view
    from app.main import registry, sim, store
    from app.netlist import build_deck
    from app.ops import apply_ops

    def measure(project):
        doc = project.doc
        nets = sorted((n.spice_name, sorted((p.device_id, p.pin) for p in n.pins)) for n in build_view(doc).nets)
        deck = build_deck(doc, registry)
        assert not deck.errors, deck.errors
        statements = [line for line in deck.body.splitlines() if not line.startswith("*")]
        settings = doc.sim.model_copy(update={"analysis": "tran"})
        rid, _, _ = sim.prepare(project, settings, "acceptance", timeout_s=30)
        sim.execute_sync(rid, timeout=30)
        result = sim.result_for(project, rid)
        assert result and result["mode"] == "real" and result["series"], sim.info_for(project, rid)
        return nets, statements, result["scale"], [(s["expr"], s["values"]) for s in result["series"]]

    for pid, part in EXAMPLES:
        project = store.open(pid)
        baseline = measure(project)
        dev = project.doc.device_by_name(part)
        move = {"op": "move_device", "device_id": dev.id, "x": dev.layout.x + 20}
        store.commit(apply_ops(project.doc, [move], registry).doc, project=project,
                     author="test", summary="move", ops=[move])
        assert baseline == measure(project), f"{project.name}: {part} changed the circuit or waveforms"
        print(f"{project.name}: {len(baseline[3])} real traces × {len(baseline[2])} identical samples")
        store.undo(project=project)

    from PySide6.QtCore import Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from desktop.app import MainWindow, apply_theme

    app = QApplication([])
    apply_theme(app)
    window = MainWindow()
    window.setAttribute(Qt.WA_DontShowOnScreen)
    window.resize(1400, 880)
    window.show()
    QTest.qWait(500)
    window.canvas.fit()
    app.processEvents()
    assert window.run_btn.isVisible()
    assert window.grab().save(str(ROOT / "evidence" / "editor-workspace.png"))
    window.close()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory(prefix="icplato-spice-") as tmp:
        check(Path(tmp))
