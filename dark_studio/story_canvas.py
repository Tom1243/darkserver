"""Clickable quest and conversation cards, laid out by branch."""
from PySide6.QtCore import QPointF, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QGraphicsScene, QGraphicsView, QPushButton, QLabel, QVBoxLayout


class StoryCanvas(QGraphicsView):
    activated = Signal(str)

    def __init__(self):
        super().__init__()
        self.board = QGraphicsScene(self)
        self.setScene(self.board)
        self.setRenderHint(QPainter.RenderHint.Antialiasing)
        self.setBackgroundBrush(QColor("#171d24"))
        self.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.cards = []

    def clear(self):
        self.board.clear()
        self.cards.clear()

    def draw(self, nodes):
        self.clear()
        if not nodes:
            return
        children = [[] for _ in nodes]
        heights = []
        widgets = []
        for i, (parent, text, field) in enumerate(nodes):
            button = QPushButton()
            button.setCheckable(True)
            button.setFixedWidth(195)
            button.setStyleSheet("QPushButton{background:#263746;border:1px solid #59778d;border-radius:14px;}"
                                 "QPushButton:hover,QPushButton:checked{border:2px solid #e5ba70;}")
            layout = QVBoxLayout(button)
            label = QLabel(text)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setStyleSheet("background:transparent")
            label.setWordWrap(True)
            label.setFixedWidth(167)
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            layout.addWidget(label)
            height = max(50, label.heightForWidth(167) + 24)
            button.setFixedHeight(height)
            button.setAccessibleName(text)
            button.clicked.connect(lambda checked=False, key=field, btn=button: self._select(btn, key))
            widgets.append(self.board.addWidget(button))
            self.cards.append(button)
            heights.append(height)
            if parent is not None:
                children[parent].append(i)
        spans = heights.copy()
        for i in reversed(range(len(nodes))):
            spans[i] = max(spans[i], sum(spans[c] + 14 for c in children[i]) - 14)

        def place(i, x, y):
            mid = y + spans[i] / 2
            widgets[i].setPos(x, mid - heights[i] / 2)
            for child in children[i]:
                next_mid = place(child, x + 227, y)
                path = QPainterPath(QPointF(x + 195, mid))
                path.cubicTo(x + 211, mid, x + 211, next_mid, x + 227, next_mid)
                self.board.addPath(path, QPen(QColor("#86a9bf"), 2))
                y += spans[child] + 14
            return mid
        place(0, 12, 12)
        self.board.setSceneRect(self.board.itemsBoundingRect().adjusted(-12, -12, 12, 12))

    def _select(self, button, field):
        for card in self.cards:
            card.setChecked(card is button)
        self.activated.emit(field)
