# qpooler.ui.monitor_panel - Visual pool monitoring widget
"""
Visual monitoring panel for qpooler connection pool.
Displays connections as colored circles with real-time updates.
"""
from typing import Dict, Optional, List
import time

from qgis.PyQt.QtCore import Qt, QTimer
from qgis.PyQt.QtGui import QColor, QPainter, QBrush, QPen, QFont
from qgis.PyQt.QtWidgets import (
    QWidget,
    QVBoxLayout,
    QHBoxLayout,
    QLabel,
    QGraphicsView,
    QGraphicsScene,
    QGraphicsEllipseItem,
    QGraphicsTextItem,
    QFrame,
    QProgressBar,
    QListWidget,
    QListWidgetItem,
    QSplitter,
)

from qpooler.core.api import db


class ConnectionNode(QGraphicsEllipseItem):
    """Visual node representing a connection with dynamic size."""

    COLORS = {
        "idle": QColor(76, 175, 80),       # Green
        "executing": QColor(255, 152, 0),  # Orange
        "transaction": QColor(33, 150, 243),  # Blue
        "error": QColor(244, 67, 54),      # Red
    }
    
    MIN_RADIUS = 20
    MAX_RADIUS = 60
    GROWTH_RATE = 0.5  # Radius growth per second

    def __init__(self, plugin_id: str, x: float, y: float):
        radius = self.MIN_RADIUS
        super().__init__(-radius, -radius, radius * 2, radius * 2)
        self.plugin_id = plugin_id
        self.radius = radius
        self._current_state = "idle"
        self._age = 0.0
        self.setPos(x, y)

        # Style
        self.setBrush(QBrush(self.COLORS["idle"]))
        self.setPen(QPen(Qt.white, 2))

        # Label
        self._label = QGraphicsTextItem(self._short_name(), self)
        self._label.setDefaultTextColor(Qt.white)
        font = QFont("Arial", 8, QFont.Bold)
        self._label.setFont(font)
        self._center_label()

    def _short_name(self) -> str:
        """Truncate plugin name for display."""
        name = self.plugin_id.split(":")[-1] if ":" in self.plugin_id else self.plugin_id
        return name[:8] if len(name) > 8 else name

    def _center_label(self) -> None:
        rect = self._label.boundingRect()
        self._label.setPos(-rect.width() / 2, -rect.height() / 2)

    def set_state(self, state: str) -> None:
        """Update node color based on state."""
        color = self.COLORS.get(state, self.COLORS["idle"])
        self.setBrush(QBrush(color))
        self._current_state = state

    def update_size(self, age_seconds: float) -> None:
        """Grow circle based on connection age."""
        self._age = age_seconds
        new_radius = min(
            self.MAX_RADIUS,
            self.MIN_RADIUS + (age_seconds * self.GROWTH_RATE)
        )
        if abs(new_radius - self.radius) > 0.5:
            self.radius = new_radius
            self.setRect(-new_radius, -new_radius, new_radius * 2, new_radius * 2)
            self._center_label()

    def pulse(self) -> None:
        """Visual feedback for activity."""
        self.setScale(1.15)
        QTimer.singleShot(100, lambda: self.setScale(1.0))


class PoolMonitorPanel(QWidget):
    """
    Dock panel for monitoring qpooler connections.
    
    Usage:
        panel = PoolMonitorPanel()
        panel.show()
        # Or add to QGIS dock
    """

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle("qpooler Monitor")
        self.setMinimumSize(500, 450)

        self._nodes: Dict[str, ConnectionNode] = {}
        self._last_queries = 0
        self._last_errors = 0
        self._last_time = time.time()
        self._qps_history: List[float] = []
        self._last_active = 0
        self._setup_ui()
        self._setup_timer()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(8)

        # Header
        header = self._create_header()
        layout.addWidget(header)

        # Graphics view
        self._scene = QGraphicsScene()
        self._scene.setSceneRect(0, 0, 380, 180)
        self._scene.setBackgroundBrush(QBrush(QColor(45, 45, 48)))

        self._view = QGraphicsView(self._scene)
        self._view.setRenderHint(QPainter.Antialiasing)
        self._view.setMinimumHeight(180)
        layout.addWidget(self._view)

        # Stats panel
        stats = self._create_stats_panel()
        layout.addWidget(stats)

        # Activity log
        self._activity_log = QListWidget()
        self._activity_log.setMaximumHeight(100)
        self._activity_log.setStyleSheet("font-family: monospace; font-size: 10px;")
        layout.addWidget(QLabel("Activity Log:"))
        layout.addWidget(self._activity_log)

        # Legend
        legend = self._create_legend()
        layout.addWidget(legend)

    def _create_header(self) -> QWidget:
        frame = QFrame()
        frame.setFrameStyle(QFrame.StyledPanel)
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(8, 4, 8, 4)

        self._title = QLabel("QPOOLER MONITOR")
        self._title.setStyleSheet("font-weight: bold; font-size: 12px;")
        layout.addWidget(self._title)

        layout.addStretch()

        self._status_label = QLabel("● Inactive")
        self._status_label.setStyleSheet("color: gray;")
        layout.addWidget(self._status_label)

        return frame

    def _create_stats_panel(self) -> QWidget:
        frame = QFrame()
        frame.setFrameStyle(QFrame.StyledPanel)
        layout = QVBoxLayout(frame)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(4)

        # Pool usage bar
        pool_row = QHBoxLayout()
        pool_row.addWidget(QLabel("Pool:"))
        self._pool_bar = QProgressBar()
        self._pool_bar.setMaximum(10)
        self._pool_bar.setTextVisible(True)
        self._pool_bar.setFormat("%v/%m connections")
        pool_row.addWidget(self._pool_bar)
        layout.addLayout(pool_row)

        # Cache hit rate bar
        cache_row = QHBoxLayout()
        cache_row.addWidget(QLabel("Cache:"))
        self._cache_bar = QProgressBar()
        self._cache_bar.setMaximum(100)
        self._cache_bar.setTextVisible(True)
        self._cache_bar.setFormat("%v% hit rate")
        cache_row.addWidget(self._cache_bar)
        layout.addLayout(cache_row)

        # Query stats row
        query_row = QHBoxLayout()
        self._query_label = QLabel("Queries: 0")
        self._query_label.setStyleSheet("font-weight: bold;")
        query_row.addWidget(self._query_label)
        
        self._error_label = QLabel("Errors: 0")
        self._error_label.setStyleSheet("color: #F44336;")
        query_row.addWidget(self._error_label)
        
        self._qps_label = QLabel("QPS: 0")
        self._qps_label.setStyleSheet("color: #2196F3; font-weight: bold;")
        query_row.addWidget(self._qps_label)
        query_row.addStretch()
        layout.addLayout(query_row)

        return frame

    def _create_legend(self) -> QWidget:
        frame = QFrame()
        layout = QHBoxLayout(frame)
        layout.setContentsMargins(4, 2, 4, 2)
        layout.setSpacing(12)

        for state, color in ConnectionNode.COLORS.items():
            dot = QLabel("●")
            dot.setStyleSheet(f"color: {color.name()}; font-size: 14px;")
            layout.addWidget(dot)
            layout.addWidget(QLabel(state.capitalize()))

        layout.addStretch()
        return frame

    def _setup_timer(self) -> None:
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._refresh)
        self._timer.start(200)  # Update every 200ms for smoother animation

    def _refresh(self) -> None:
        """Update display from qpooler status."""
        try:
            status = db.status()
        except Exception:
            self._status_label.setText("● Disconnected")
            self._status_label.setStyleSheet("color: red;")
            return

        pool = status.get("pool", {})
        cache = status.get("cache", {})
        metrics = status.get("metrics", {})

        # Update status indicator
        if status.get("configured", False):
            self._status_label.setText("● Active")
            self._status_label.setStyleSheet("color: #4CAF50;")
        else:
            self._status_label.setText("● Not configured")
            self._status_label.setStyleSheet("color: orange;")
            return

        # Update pool bar
        active = pool.get("active_connections", 0)
        max_total = pool.get("max_total", 10)
        self._pool_bar.setMaximum(max_total)
        self._pool_bar.setValue(active)

        # Update cache bar
        hit_rate = cache.get("hit_rate_percent", 0)
        self._cache_bar.setValue(int(hit_rate))

        # Update query stats with QPS
        total_q = metrics.get("total_queries", 0)
        total_e = metrics.get("total_errors", 0)
        
        # Calculate QPS
        now = time.time()
        elapsed = now - self._last_time
        if elapsed > 0:
            qps = (total_q - self._last_queries) / elapsed
            self._qps_history.append(qps)
            if len(self._qps_history) > 10:
                self._qps_history.pop(0)
            avg_qps = sum(self._qps_history) / len(self._qps_history)
        else:
            avg_qps = 0
        
        self._last_queries = total_q
        self._last_time = now
        
        self._query_label.setText(f"Queries: {total_q}")
        self._error_label.setText(f"Errors: {total_e}")
        self._qps_label.setText(f"QPS: {avg_qps:.1f}")
        
        # Flash effect on new queries
        if qps > 0:
            self._query_label.setStyleSheet("font-weight: bold; color: #4CAF50;")
            QTimer.singleShot(100, lambda: self._query_label.setStyleSheet("font-weight: bold;"))

        # Log significant events
        active = pool.get("active_connections", 0)
        if active != self._last_active:
            if active > self._last_active:
                self._log_activity(f"Pool: +{active - self._last_active} conn ({active} total)")
            else:
                self._log_activity(f"Pool: -{self._last_active - active} conn ({active} total)")
            self._last_active = active

        # Log new errors
        if total_e > self._last_errors:
            self._log_activity(f"Error: +{total_e - self._last_errors} ({total_e} total)")
            self._last_errors = total_e

        # Update connection nodes
        self._update_nodes(pool.get("plugins", {}))

    def _update_nodes(self, plugins: Dict) -> None:
        """Update visual nodes for connections with circle packing."""
        current_pids = set(plugins.keys())
        existing_pids = set(self._nodes.keys())

        # Remove old nodes
        for pid in existing_pids - current_pids:
            node = self._nodes.pop(pid)
            self._scene.removeItem(node)
            self._log_activity(f"{pid}: disconnected")

        # Add new nodes in grid layout
        scene_rect = self._view.sceneRect()
        w, h = scene_rect.width(), scene_rect.height()
        
        for pid in current_pids - existing_pids:
            # Grid position based on node count
            idx = len(self._nodes)
            cols = max(1, int(w / 80))
            row, col = idx // cols, idx % cols
            x = 50 + col * 70
            y = 50 + row * 70
            node = ConnectionNode(pid, x, y)
            self._scene.addItem(node)
            self._nodes[pid] = node
            node.pulse()
            self._log_activity(f"{pid}: connected")

        # Update existing nodes (state + size)
        for pid, info in plugins.items():
            if pid in self._nodes:
                node = self._nodes[pid]
                old_state = node._current_state
                
                # Update size based on age
                age = info.get("query_count", 0) * 2  # Use query count as proxy for age
                node.update_size(age)
                
                # Determine state
                if info.get("in_transaction", False):
                    new_state = "transaction"
                elif info.get("idle_seconds", 0) < 0.5:
                    new_state = "executing"
                else:
                    new_state = "idle"
                
                if new_state != old_state:
                    node.set_state(new_state)
                    node.pulse()
                    self._log_activity(f"{pid}: {old_state} -> {new_state}")

        # Apply circle packing
        self._apply_circle_packing()

    def _apply_circle_packing(self) -> None:
        """Circle packing: cercles tangents (se touchent) comme des bulles."""
        if len(self._nodes) < 1:
            return
        
        import math
        scene_rect = self._view.sceneRect()
        cx, cy = scene_rect.width() / 2, scene_rect.height() / 2
        nodes = list(self._nodes.values())
        
        # Sort by radius (larger first for better packing)
        nodes.sort(key=lambda n: -n.radius)
        
        if len(nodes) == 1:
            nodes[0].setPos(cx, cy)
            return
        
        # Place first circle at center
        nodes[0].setPos(cx, cy)
        
        if len(nodes) >= 2:
            # Place second tangent to first
            r0, r1 = nodes[0].radius, nodes[1].radius
            nodes[1].setPos(cx + r0 + r1, cy)
        
        # Place remaining circles tangent to existing ones
        for i in range(2, len(nodes)):
            node = nodes[i]
            r = node.radius
            best_pos = None
            best_dist = float('inf')
            
            # Try to place tangent to each pair of existing circles
            for j in range(i):
                for k in range(j + 1, i):
                    n1, n2 = nodes[j], nodes[k]
                    x1, y1, r1 = n1.x(), n1.y(), n1.radius
                    x2, y2, r2 = n2.x(), n2.y(), n2.radius
                    
                    # Find position tangent to both circles
                    pos = self._tangent_position(x1, y1, r1, x2, y2, r2, r)
                    if pos:
                        px, py = pos
                        # Check no overlap with others
                        valid = True
                        for m in range(i):
                            nm = nodes[m]
                            dx, dy = px - nm.x(), py - nm.y()
                            dist = math.sqrt(dx*dx + dy*dy)
                            if dist < r + nm.radius - 1:  # Allow 1px tolerance
                                valid = False
                                break
                        
                        if valid:
                            # Prefer positions closer to center
                            dist_center = math.sqrt((px-cx)**2 + (py-cy)**2)
                            if dist_center < best_dist:
                                best_dist = dist_center
                                best_pos = (px, py)
            
            if best_pos:
                node.setPos(best_pos[0], best_pos[1])
            else:
                # Fallback: place in spiral
                angle = i * 2.4  # Golden angle
                dist = 50 + i * 15
                node.setPos(cx + dist * math.cos(angle), cy + dist * math.sin(angle))

    def _tangent_position(self, x1, y1, r1, x2, y2, r2, r):
        """Find position for circle of radius r tangent to two circles."""
        import math
        
        d = math.sqrt((x2-x1)**2 + (y2-y1)**2)
        if d == 0 or d > r1 + r2 + 2*r:
            return None
        
        # Distance from circle 1 center to new circle center
        d1 = r1 + r
        d2 = r2 + r
        
        # Use trilateration
        a = (d1*d1 - d2*d2 + d*d) / (2*d)
        h_sq = d1*d1 - a*a
        if h_sq < 0:
            return None
        h = math.sqrt(h_sq)
        
        # Direction vector
        dx, dy = (x2-x1)/d, (y2-y1)/d
        
        # Two possible positions, return the one closer to midpoint
        px1 = x1 + a*dx - h*dy
        py1 = y1 + a*dy + h*dx
        px2 = x1 + a*dx + h*dy
        py2 = y1 + a*dy - h*dx
        
        mx, my = (x1+x2)/2, (y1+y2)/2
        if (px1-mx)**2 + (py1-my)**2 < (px2-mx)**2 + (py2-my)**2:
            return (px1, py1)
        return (px2, py2)

    def _log_activity(self, message: str) -> None:
        """Add entry to activity log."""
        timestamp = time.strftime("%H:%M:%S")
        item = QListWidgetItem(f"[{timestamp}] {message}")
        self._activity_log.insertItem(0, item)
        
        # Keep only last 50 entries
        while self._activity_log.count() > 50:
            self._activity_log.takeItem(self._activity_log.count() - 1)

    def start(self) -> None:
        """Start monitoring."""
        self._timer.start(500)

    def stop(self) -> None:
        """Stop monitoring."""
        self._timer.stop()

    def closeEvent(self, event) -> None:
        self._timer.stop()
        super().closeEvent(event)


def show_monitor() -> PoolMonitorPanel:
    """
    Convenience function to show the monitor panel.
    
    Usage in QGIS console:
        from qpooler.ui import show_monitor
        panel = show_monitor()
    """
    panel = PoolMonitorPanel()
    panel.show()
    return panel
