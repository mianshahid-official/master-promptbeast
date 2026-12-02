"""
Settings dialog for configuring Groq Multi-Key Engine, models, Whisper transcription, and generation defaults.
"""
from pathlib import Path
from typing import List
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QVBoxLayout,
    QHBoxLayout,
    QTabWidget,
    QWidget,
    QLabel,
    QLineEdit,
    QPushButton,
    QDoubleSpinBox,
    QSpinBox,
    QComboBox,
    QFileDialog,
    QGroupBox,
    QMessageBox,
    QFrame,
    QPlainTextEdit,
    QScrollArea,
)
from app.config.settings import AppSettings, SettingsManager
from app.ai.api_client import ConnectionCheckWorker
from app.ai.groq_engine import get_groq_engine
from app.ai.gemini_engine import get_gemini_engine
from app.ui.widgets.custom_combo import PBComboBox


class SettingsDialog(QDialog):
    """Configuration dialog for Groq Multi-Key AI Engine, Whisper, and Storyboard defaults."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("PromptBeast Settings")
        self.setMinimumWidth(680)
        self.setMinimumHeight(560)

        self._worker = None
        self._gemini_worker = None
        self._keys_revealed = False
        self._gemini_keys_revealed = False
        self.settings = SettingsManager.load_settings()

        # Load Groq API keys
        self.raw_api_keys: List[str] = []
        groq = get_groq_engine()
        for k in groq.api_keys:
            if k and k.strip() and k.strip() not in self.raw_api_keys:
                self.raw_api_keys.append(k.strip())
        if self.settings.api_key and self.settings.api_key.strip():
            k = self.settings.api_key.strip()
            if k not in self.raw_api_keys:
                self.raw_api_keys.append(k)

        # Load Gemini API keys
        self.raw_gemini_keys: List[str] = []
        gemini = get_gemini_engine()
        for k in gemini.api_keys:
            if k and k.strip() and k.strip() not in self.raw_gemini_keys:
                self.raw_gemini_keys.append(k.strip())
        for k in (self.settings.gemini_api_keys or []):
            if k and k.strip() and k.strip() not in self.raw_gemini_keys:
                self.raw_gemini_keys.append(k.strip())
        if self.settings.gemini_api_key and self.settings.gemini_api_key.strip():
            k = self.settings.gemini_api_key.strip()
            if k not in self.raw_gemini_keys:
                self.raw_gemini_keys.append(k)

        self._setup_ui()

    def _setup_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(14)

        tabs = QTabWidget()

        # =====================================================================
        # Tab 1: AI Engines (Groq + Gemini Key Pools & Whisper)
        # =====================================================================
        groq_scroll = QScrollArea()
        groq_scroll.setWidgetResizable(True)
        groq_scroll.setFrameShape(QFrame.NoFrame)
        groq_tab = QWidget()
        g_tab_layout = QVBoxLayout(groq_tab)
        g_tab_layout.setSpacing(12)

        groq_group = QGroupBox("⚡ Groq Multi-Key Acceleration Engine")
        gg_layout = QVBoxLayout(groq_group)
        gg_layout.setSpacing(10)

        # Active Keys Info
        groq = get_groq_engine()
        key_count = len(self.raw_api_keys)
        info_lbl = QLabel(
            f"<b>Active Key Pool:</b> {key_count} Groq API keys loaded from "
            f"<code>d:/AntiGravity/groq api.txt</code>.<br>"
            "Keys are automatically rotated in round-robin fashion with instant failover on rate limits (429)."
        )
        info_lbl.setStyleSheet("color: #94a3b8; font-size: 11px; line-height: 1.4;")
        info_lbl.setWordWrap(True)
        gg_layout.addWidget(info_lbl)

        # Selected Model Banner
        self.selected_model_banner = QLabel()
        self.selected_model_banner.setStyleSheet("""
            QLabel {
                background-color: #161616;
                color: #FF4B4B;
                font-size: 12px;
                font-weight: 700;
                border: 1px solid #E53935;
                border-radius: 6px;
                padding: 8px 12px;
            }
        """)
        gg_layout.addWidget(self.selected_model_banner)

        # Primary Storyboard Model
        gg_layout.addWidget(QLabel("Primary Storyboard LLM Model:"))
        self.model_combo = PBComboBox()
        self.model_combo.addItems([
            "qwen/qwen3.8-27b",
            "openai/gpt-oss-120b",
            "openai/gpt-oss-20b",
        ])
        current_model = self.settings.default_model or "qwen/qwen3.8-27b"
        if current_model in ["qwen/qwen3.8-27b", "openai/gpt-oss-120b", "openai/gpt-oss-20b"]:
            self.model_combo.setCurrentText(current_model)
        else:
            self.model_combo.setCurrentText("qwen/qwen3.8-27b")
        self.model_combo.currentTextChanged.connect(self._update_model_display)
        self._update_model_display(self.model_combo.currentText())
        gg_layout.addWidget(self.model_combo)

        # Saved Groq API Keys Section
        keys_box = QGroupBox("🔑 Saved Groq API Keys")
        kb_layout = QVBoxLayout(keys_box)
        kb_layout.setSpacing(6)

        kb_hdr = QHBoxLayout()
        self.lbl_keys_count = QLabel(f"<b>Key Pool:</b> {len(self.raw_api_keys)} saved keys (Rotation & Failover Active)")
        self.lbl_keys_count.setStyleSheet("color: #A0A0A0; font-size: 11px;")
        kb_hdr.addWidget(self.lbl_keys_count)
        kb_hdr.addStretch()

        self.btn_toggle_keys = QPushButton("👁️ Show API Keys")
        self.btn_toggle_keys.setFixedHeight(26)
        self.btn_toggle_keys.setCursor(Qt.PointingHandCursor)
        self.btn_toggle_keys.setStyleSheet("""
            QPushButton {
                background-color: #222222;
                color: #CBD5E1;
                font-size: 11px;
                font-weight: 600;
                border: 1px solid #333333;
                border-radius: 4px;
                padding: 0 10px;
            }
            QPushButton:hover {
                background-color: #292929;
                color: #FFFFFF;
                border-color: #E53935;
            }
        """)
        self.btn_toggle_keys.clicked.connect(self._on_toggle_api_keys)
        kb_hdr.addWidget(self.btn_toggle_keys)
        kb_layout.addLayout(kb_hdr)

        self.keys_text_edit = QPlainTextEdit()
        self.keys_text_edit.setMinimumHeight(90)
        self.keys_text_edit.setMaximumHeight(130)
        self.keys_text_edit.setStyleSheet("""
            QPlainTextEdit {
                background-color: #0B0F17;
                color: #CBD5E1;
                font-family: 'Consolas', 'Courier New', monospace;
                font-size: 11px;
                border: 1px solid #1E293B;
                border-radius: 6px;
                padding: 6px 8px;
            }
        """)
        self._render_keys_display()
        kb_layout.addWidget(self.keys_text_edit)

        gg_layout.addWidget(keys_box)

        # Saved Gemini API Keys Pool (Directly below Groq API Key Pool)
        gem_keys_box = QGroupBox("💎 Saved Gemini API Keys Pool (Bibles & Storyboards for Large Scripts)")
        gkb_layout = QVBoxLayout(gem_keys_box)
        gkb_layout.setSpacing(6)

        gem_info = QLabel(
            "Large requests (Full-Script Bibles & Storyboards) route automatically to Gemini (1M+ context), "
            "while smaller Prompt Expansion batches use the Groq key pool above."
        )
        gem_info.setStyleSheet("color: #94a3b8; font-size: 11px;")
        gem_info.setWordWrap(True)
        gkb_layout.addWidget(gem_info)

        gem_model_row = QHBoxLayout()
        gem_model_row.addWidget(QLabel("Gemini Model:"))
        self.gemini_model_combo = PBComboBox()
        self.gemini_model_combo.addItems([
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
            "gemini-flash-lite-latest",
            "gemini-3-flash-preview",
            "gemini-3.8-flash",
        ])
        cur_gem_model = getattr(self.settings, "gemini_model", "gemini-3.5-flash-lite") or "gemini-3.5-flash-lite"
        if cur_gem_model in ["gemini-3.5-flash-lite", "gemini-3.1-flash-lite", "gemini-flash-lite-latest", "gemini-3-flash-preview", "gemini-3.8-flash"]:
            self.gemini_model_combo.setCurrentText(cur_gem_model)
        gem_model_row.addWidget(self.gemini_model_combo, 1)
        gkb_layout.addLayout(gem_model_row)

        gkb_hdr = QHBoxLayout()
        self.lbl_gemini_keys_count = QLabel(
            f"<b>Key Pool:</b> {len(self.raw_gemini_keys)} saved keys (Rotation & Failover Active)"
        )
        self.lbl_gemini_keys_count.setStyleSheet("color: #A0A0A0; font-size: 11px;")
        gkb_hdr.addWidget(self.lbl_gemini_keys_count)
        gkb_hdr.addStretch()

        self.btn_toggle_gemini_keys = QPushButton("👁️ Show API Keys")
        self.btn_toggle_gemini_keys.setFixedHeight(26)
        self.btn_toggle_gemini_keys.setCursor(Qt.PointingHandCursor)
        self.btn_toggle_gemini_keys.setStyleSheet("""
            QPushButton {
                background-color: #222222;
                color: #CBD5E1;
                font-size: 11px;
                font-weight: 600;
                border: 1px solid #333333;
                border-radius: 4px;
                padding: 0 10px;
            }
            QPushButton:hover {
                background-color: #292929;
                color: #FFFFFF;
                border-color: #38BDF8;
            }
        """)
        self.btn_toggle_gemini_keys.clicked.connect(self._on_toggle_gemini_keys)
        gkb_hdr.addWidget(self.btn_toggle_gemini_keys)
        gkb_layout.addLayout(gkb_hdr)

        self.gemini_keys_text_edit = QPlainTextEdit()
        self.gemini_keys_text_edit.setMinimumHeight(85)
        self.gemini_keys_text_edit.setMaximumHeight(125)
        self.gemini_keys_text_edit.setPlaceholderText("Paste one Gemini API key (AIza...) per line, then Save Settings.")
        self.gemini_keys_text_edit.setStyleSheet("""
            QPlainTextEdit {
                background-color: #0B0F17;
                color: #CBD5E1;
                font-family: 'Consolas', 'Courier New', monospace;
                font-size: 11px;
                border: 1px solid #1E293B;
                border-radius: 6px;
                padding: 6px 8px;
            }
        """)
        self._render_gemini_keys_display()
        gkb_layout.addWidget(self.gemini_keys_text_edit)

        gem_test_row = QHBoxLayout()
        self.gemini_test_btn = QPushButton("💎 Test Gemini Key Pool")
        self.gemini_test_btn.setFixedHeight(30)
        self.gemini_test_btn.setStyleSheet("""
            QPushButton {
                background-color: #0284c7;
                border: 1px solid #38BDF8;
                color: #FFFFFF;
                font-weight: bold;
                border-radius: 6px;
                padding: 0 14px;
            }
            QPushButton:hover {
                background-color: #0369a1;
            }
        """)
        self.gemini_test_btn.clicked.connect(self._on_test_gemini_connection)
        gem_test_row.addWidget(self.gemini_test_btn)

        self.gemini_test_result_lbl = QLabel("")
        self.gemini_test_result_lbl.setStyleSheet("font-size: 11px;")
        self.gemini_test_result_lbl.setWordWrap(True)
        gem_test_row.addWidget(self.gemini_test_result_lbl, 1)
        gkb_layout.addLayout(gem_test_row)

        gg_layout.addWidget(gem_keys_box)

        # Audio Transcription Engine
        gg_layout.addWidget(QLabel("Default Audio Transcription Engine:"))
        self.whisper_combo = PBComboBox()
        self.whisper_combo.addItem("Groq Whisper Cloud (whisper-large-v3-turbo - Ultra-Fast <2s)", "groq")
        self.whisper_combo.addItem("Local Faster-Whisper (100% Offline CPU/CUDA)", "local")
        gg_layout.addWidget(self.whisper_combo)

        # Test Connection Button
        test_btn_layout = QHBoxLayout()
        self.test_btn = QPushButton("⚡ Test Groq AI Engine Connection")
        self.test_btn.setFixedHeight(34)
        self.test_btn.setStyleSheet("""
            QPushButton {
                background-color: #E53935;
                border: 1px solid #FF4B4B;
                color: #FFFFFF;
                font-weight: bold;
                border-radius: 6px;
                padding: 0 16px;
            }
            QPushButton:hover {
                background-color: #FF4B4B;
            }
            QPushButton:pressed {
                background-color: #B71C1C;
            }
        """)
        self.test_btn.clicked.connect(self._on_test_connection)
        test_btn_layout.addWidget(self.test_btn)
        test_btn_layout.addStretch()
        gg_layout.addLayout(test_btn_layout)

        self.test_result_lbl = QLabel("")
        self.test_result_lbl.setStyleSheet("font-size: 11px;")
        self.test_result_lbl.setWordWrap(True)
        gg_layout.addWidget(self.test_result_lbl)

        g_tab_layout.addWidget(groq_group)
        g_tab_layout.addStretch()
        groq_scroll.setWidget(groq_tab)
        tabs.addTab(groq_scroll, "⚡ AI Engines & Whisper")

        # =====================================================================
        # Tab 2: Generation Defaults
        # =====================================================================
        gen_tab = QWidget()
        gen_layout = QVBoxLayout(gen_tab)
        gen_layout.setSpacing(12)

        timing_group = QGroupBox("Default Image Timing Constraints (Seconds)")
        tg_layout = QHBoxLayout(timing_group)

        # Min
        min_box = QVBoxLayout()
        min_box.addWidget(QLabel("Min Duration:"))
        self.min_spin = QDoubleSpinBox()
        self.min_spin.setRange(0.5, 30.0)
        self.min_spin.setValue(self.settings.default_min_duration)
        min_box.addWidget(self.min_spin)
        tg_layout.addLayout(min_box)

        # Preferred
        pref_box = QVBoxLayout()
        pref_box.addWidget(QLabel("Preferred:"))
        self.pref_spin = QDoubleSpinBox()
        self.pref_spin.setRange(1.0, 60.0)
        self.pref_spin.setValue(self.settings.default_preferred_duration)
        pref_box.addWidget(self.pref_spin)
        tg_layout.addLayout(pref_box)

        # Max
        max_box = QVBoxLayout()
        max_box.addWidget(QLabel("Max Duration:"))
        self.max_spin = QDoubleSpinBox()
        self.max_spin.setRange(2.0, 120.0)
        self.max_spin.setValue(self.settings.default_max_duration)
        max_box.addWidget(self.max_spin)
        tg_layout.addLayout(max_box)

        gen_layout.addWidget(timing_group)

        batch_group = QGroupBox("Prompt Generation Batching")
        bg_layout = QHBoxLayout(batch_group)
        bg_layout.addWidget(QLabel("Batch Size (Scenes per LLM request):"))
        self.batch_spin = QSpinBox()
        self.batch_spin.setRange(1, 30)
        self.batch_spin.setValue(self.settings.default_batch_size)
        bg_layout.addWidget(self.batch_spin)
        gen_layout.addWidget(batch_group)

        gen_layout.addStretch()
        tabs.addTab(gen_tab, "Generation Defaults")

        # =====================================================================
        # Tab 3: Workspace
        # =====================================================================
        ws_tab = QWidget()
        w_layout = QVBoxLayout(ws_tab)
        ws_group = QGroupBox("Local Project Storage")
        wsg_layout = QVBoxLayout(ws_group)

        wsg_layout.addWidget(QLabel("Default Workspace Folder:"))
        ws_path_layout = QHBoxLayout()
        self.ws_input = QLineEdit(self.settings.workspace_directory)
        ws_path_layout.addWidget(self.ws_input)
        self.browse_ws_btn = QPushButton("Browse...")
        self.browse_ws_btn.clicked.connect(self._on_browse_workspace)
        ws_path_layout.addWidget(self.browse_ws_btn)
        wsg_layout.addLayout(ws_path_layout)

        w_layout.addWidget(ws_group)
        w_layout.addStretch()
        tabs.addTab(ws_tab, "Workspace")

        layout.addWidget(tabs)

        # Bottom Buttons
        bottom_layout = QHBoxLayout()
        bottom_layout.addStretch()

        self.cancel_btn = QPushButton("Cancel")
        self.cancel_btn.clicked.connect(self.reject)
        bottom_layout.addWidget(self.cancel_btn)

        self.save_btn = QPushButton("Save Settings")
        self.save_btn.setStyleSheet("background-color: #0284c7; color: #ffffff; font-weight: 600; border-radius: 6px; padding: 6px 16px;")
        self.save_btn.clicked.connect(self._on_save)
        bottom_layout.addWidget(self.save_btn)

        layout.addLayout(bottom_layout)

    def _on_test_connection(self):
        self.test_result_lbl.setText("⏳ Testing Groq AI Engine latency...")
        self.test_result_lbl.setStyleSheet("color: #A0A0A0; font-size: 11px;")
        self.test_btn.setEnabled(False)

        if self._worker and self._worker.isRunning():
            self._worker.terminate()
            self._worker.wait()

        self._worker = ConnectionCheckWorker("groq", parent=self)
        self._worker.result_ready.connect(self._on_test_connection_finished)
        self._worker.start()

    def _on_test_connection_finished(self, resp):
        self.test_btn.setEnabled(True)
        if resp.connected:
            self.test_result_lbl.setText(f"✓ {resp.message} (Roundtrip Latency: {resp.latency_ms:.0f}ms)")
            self.test_result_lbl.setStyleSheet("color: #FF4B4B; font-weight: bold; font-size: 11px;")
        else:
            self.test_result_lbl.setText(f"✗ {resp.message}")
            self.test_result_lbl.setStyleSheet("color: #f87171; font-weight: bold; font-size: 11px;")

    def _cleanup_worker(self):
        if self._worker and self._worker.isRunning():
            self._worker.terminate()
            self._worker.wait()
        if self._gemini_worker and self._gemini_worker.isRunning():
            self._gemini_worker.terminate()
            self._gemini_worker.wait()

    def _on_test_gemini_connection(self):
        # Apply any newly pasted non-masked keys before testing
        self._capture_gemini_keys_from_editor()
        if self.raw_gemini_keys:
            get_gemini_engine().api_keys = list(self.raw_gemini_keys)
        self.gemini_test_result_lbl.setText("⏳ Testing Gemini Key Pool connection...")
        self.gemini_test_result_lbl.setStyleSheet("color: #A0A0A0; font-size: 11px;")
        self.gemini_test_btn.setEnabled(False)

        if self._gemini_worker and self._gemini_worker.isRunning():
            self._gemini_worker.terminate()
            self._gemini_worker.wait()

        self._gemini_worker = ConnectionCheckWorker("gemini", parent=self)
        self._gemini_worker.result_ready.connect(self._on_test_gemini_connection_finished)
        self._gemini_worker.start()

    def _on_test_gemini_connection_finished(self, resp):
        self.gemini_test_btn.setEnabled(True)
        if resp.connected:
            self.gemini_test_result_lbl.setText(f"✓ {resp.message} (Roundtrip Latency: {resp.latency_ms:.0f}ms)")
            self.gemini_test_result_lbl.setStyleSheet("color: #38BDF8; font-weight: bold; font-size: 11px;")
        else:
            self.gemini_test_result_lbl.setText(f"✗ {resp.message}")
            self.gemini_test_result_lbl.setStyleSheet("color: #f87171; font-weight: bold; font-size: 11px;")

    def reject(self):
        self._cleanup_worker()
        super().reject()

    def closeEvent(self, event):
        self._cleanup_worker()
        super().closeEvent(event)

    def _on_browse_workspace(self):
        dir_path = QFileDialog.getExistingDirectory(self, "Select Default Workspace Folder", self.ws_input.text())
        if dir_path:
            self.ws_input.setText(dir_path)

    def _update_model_display(self, model_name: str):
        self.selected_model_banner.setText(f"🎯 Currently Selected Model: {model_name}")

    def _mask_key(self, key: str) -> str:
        k = key.strip()
        if len(k) <= 10:
            return "••••••••"
        return f"{k[:4]}••••••••••••{k[-6:]}"

    def _render_keys_display(self):
        if self._keys_revealed:
            self.keys_text_edit.setPlainText("\n".join(self.raw_api_keys))
            self.btn_toggle_keys.setText("🔒 Hide API Keys")
        else:
            masked = [self._mask_key(k) for k in self.raw_api_keys]
            self.keys_text_edit.setPlainText("\n".join(masked))
            self.btn_toggle_keys.setText("👁️ Show API Keys")

    def _on_toggle_api_keys(self):
        if self._keys_revealed:
            edited = [line.strip() for line in self.keys_text_edit.toPlainText().splitlines() if line.strip()]
            self.raw_api_keys = edited
        self._keys_revealed = not self._keys_revealed
        self._render_keys_display()

    def _render_gemini_keys_display(self):
        if self._gemini_keys_revealed:
            self.gemini_keys_text_edit.setPlainText("\n".join(self.raw_gemini_keys))
            self.btn_toggle_gemini_keys.setText("🔒 Hide API Keys")
        else:
            masked = [self._mask_key(k) for k in self.raw_gemini_keys]
            self.gemini_keys_text_edit.setPlainText("\n".join(masked))
            self.btn_toggle_gemini_keys.setText("👁️ Show API Keys")

    def _capture_gemini_keys_from_editor(self):
        lines = [line.strip() for line in self.gemini_keys_text_edit.toPlainText().splitlines() if line.strip()]
        if self._gemini_keys_revealed:
            self.raw_gemini_keys = lines
        elif lines and all("•" not in l for l in lines):
            # User pasted raw keys directly even while hidden
            self.raw_gemini_keys = lines

    def _on_toggle_gemini_keys(self):
        if self._gemini_keys_revealed:
            self._capture_gemini_keys_from_editor()
        self._gemini_keys_revealed = not self._gemini_keys_revealed
        self._render_gemini_keys_display()

    def _on_save(self):
        self._cleanup_worker()

        # Capture edited Groq keys if user had them revealed or pasted unmasked keys
        groq_lines = [line.strip() for line in self.keys_text_edit.toPlainText().splitlines() if line.strip()]
        if self._keys_revealed:
            self.raw_api_keys = groq_lines
        elif groq_lines and all("•" not in l for l in groq_lines):
            self.raw_api_keys = groq_lines

        if self.raw_api_keys:
            self.settings.api_key = self.raw_api_keys[0]
            self.settings.api_keys = list(self.raw_api_keys)
            groq = get_groq_engine()
            groq.api_keys = list(self.raw_api_keys)
            groq_file = Path("d:/AntiGravity/groq api.txt")
            if groq_file.exists():
                try:
                    groq_file.write_text("\n".join(self.raw_api_keys), encoding="utf-8")
                except Exception:
                    pass

        # Capture and persist Gemini key pool
        self._capture_gemini_keys_from_editor()
        self.settings.gemini_api_keys = list(self.raw_gemini_keys)
        self.settings.gemini_api_key = self.raw_gemini_keys[0] if self.raw_gemini_keys else ""
        self.settings.gemini_model = self.gemini_model_combo.currentText()
        get_gemini_engine().api_keys = list(self.raw_gemini_keys)
        get_gemini_engine().default_model = self.settings.gemini_model

        self.settings.default_model = self.model_combo.currentText()
        self.settings.default_min_duration = self.min_spin.value()
        self.settings.default_preferred_duration = self.pref_spin.value()
        self.settings.default_max_duration = self.max_spin.value()
        self.settings.default_batch_size = self.batch_spin.value()
        self.settings.workspace_directory = self.ws_input.text().strip()

        SettingsManager.save_settings(self.settings)
        self.accept()
