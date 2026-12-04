"""Lifetime of a single pointer drag. No project writes until release."""
from app.editor_move import MoveScene, snap


class DragGesture:
    def __init__(self, doc, view, origin, selection):
        self.scene = MoveScene(doc, view)
        self.origin = origin
        self.selection = selection
        self.delta = (0., 0.)
        self.preview = view
        self.error = ""

    @property
    def operation(self):
        if self.error or self.delta == (0., 0.):
            return None
        return {"op": "move_selection", **self.selection, "dx": self.delta[0], "dy": self.delta[1], "assist": True}

    def update(self, pos):
        delta = snap(pos[0] - self.origin[0]), snap(pos[1] - self.origin[1])
        if delta == self.delta:
            return
        self.delta = delta
        self.error = ""
        if self.operation is None:
            self.preview = self.scene.view
            return
        try:
            self.preview = self.scene.plan(self.operation)
        except ValueError as exc:
            self.error = str(exc)
