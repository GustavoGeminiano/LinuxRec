"""Adw.PreferencesWindow-based Settings UI for LinuxRec."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gio", "2.0")
from gi.repository import Adw, Gio, Gtk

from linuxrec.config import AppConfig
from linuxrec.constants import (
    VALID_CAPTURE_MODES,
    VALID_HW_ACCEL,
    VALID_OUTPUT_FORMATS,
    VALID_PIP_CORNERS,
    VALID_PIP_SHAPES,
    VALID_PIP_SIZES,
    VALID_QUALITIES,
)
from linuxrec.media.audio_monitor import AudioMonitor, record_and_playback_sample
from linuxrec.media.devices import is_default_sink_headphones, list_devices

_CAPTURE_LABELS = ("Monitor / Tela Inteira", "Janela Específica", "Área / Região")
_FORMAT_LABELS = ("MP4 (Padrão universal)", "MKV (Resiliente a quedas)", "WebM (Leve / Web)", "MOV (Editores)")
_QUALITY_LABELS = ("Alta", "Média", "Compacta")
_HW_LABELS = ("Automático (GPU com fallback CPU)", "Apenas CPU (x264)")
_CORNER_LABELS = ("Inferior Direito", "Inferior Esquerdo", "Superior Direito", "Superior Esquerdo")
_SIZE_LABELS = ("Pequeno", "Médio", "Grande")
_SHAPE_LABELS = ("Redondo", "Quadrado")


def _combo_row(title: str, subtitle: str, labels: tuple[str, ...], selected_idx: int) -> Adw.ComboRow:
    row = Adw.ComboRow(title=title, subtitle=subtitle)
    row.set_model(Gtk.StringList.new(list(labels)))
    row.set_selected(max(0, selected_idx))
    return row


class SettingsWindow(Adw.PreferencesWindow):
    """Full settings window opened from the tray menu or control window."""

    def __init__(self, app: Adw.Application, config: AppConfig) -> None:
        super().__init__(application=app, title="Configurações — LinuxRec")
        self._config = config
        self._vu_bar: Gtk.ProgressBar | None = None
        self._loopback_btn: Gtk.ToggleButton | None = None
        self._audio_page: Adw.PreferencesPage | None = None
        self._audio_monitor = AudioMonitor(
            on_level=self._on_vu_level,
            on_feedback=self._on_feedback_detected,
            on_loopback_stopped=self._on_loopback_stopped,
        )
        self.set_default_size(680, 560)
        self.connect("close-request", self._on_close_request)
        self.connect("notify::visible-page", self._on_page_changed)

        self.add(self._build_capture_page())
        self.add(self._build_video_page())
        self._audio_page = self._build_audio_page()
        self.add(self._audio_page)
        self.add(self._build_webcam_page())
        self.add(self._build_shortcuts_page())

    def _on_close_request(self, *_args) -> bool:
        self._audio_monitor.stop()
        self._config.save()
        self.set_visible(False)
        return True

    def _on_page_changed(self, *_args) -> None:
        if self.get_visible_page() is self._audio_page and self.is_visible():
            if self._config.record_mic:
                self._audio_monitor.start(mic_device=self._config.mic_device, loopback=False)
        else:
            self._audio_monitor.stop()
            if self._vu_bar:
                self._vu_bar.set_fraction(0.0)

    def _build_capture_page(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage(title="Captura", icon_name="video-display-symbolic")
        group = Adw.PreferencesGroup(title="Fonte e Comportamento")

        mode_row = _combo_row(
            "Modo de captura padrão",
            "Escolha o que gravar ao iniciar pela bandeja",
            _CAPTURE_LABELS,
            VALID_CAPTURE_MODES.index(self._config.capture_mode),
        )
        mode_row.connect(
            "notify::selected",
            lambda r, *_: self._update("capture_mode", VALID_CAPTURE_MODES[r.get_selected()]),
        )
        group.add(mode_row)

        cursor_row = Adw.SwitchRow(
            title="Mostrar cursor do mouse",
            subtitle="Inclui o cursor padrão do sistema na gravação",
        )
        cursor_row.set_active(self._config.show_cursor)
        cursor_row.connect("notify::active", lambda r, *_: self._update("show_cursor", r.get_active()))
        group.add(cursor_row)

        countdown_opts = (0, 3, 5)
        cd_row = _combo_row(
            "Contagem regressiva",
            "Tempo antes de iniciar a gravação",
            ("Desativada", "3 segundos", "5 segundos"),
            countdown_opts.index(self._config.countdown_seconds),
        )
        cd_row.connect(
            "notify::selected",
            lambda r, *_: self._update("countdown_seconds", countdown_opts[r.get_selected()]),
        )
        group.add(cd_row)

        page.add(group)
        return page

    def _build_video_page(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage(title="Vídeo", icon_name="applications-multimedia-symbolic")
        group = Adw.PreferencesGroup(title="Formato de Saída e Codificação")

        fmt_row = _combo_row(
            "Formato de saída",
            "MP4 é o padrão recomendado para compatibilidade",
            _FORMAT_LABELS,
            VALID_OUTPUT_FORMATS.index(self._config.output_format),
        )
        fmt_row.connect(
            "notify::selected",
            lambda r, *_: self._update("output_format", VALID_OUTPUT_FORMATS[r.get_selected()]),
        )
        group.add(fmt_row)

        fps_opts = (30, 60)
        fps_row = _combo_row(
            "Taxa de quadros (FPS)",
            "60 FPS oferece movimentos mais fluidos",
            ("30 FPS", "60 FPS"),
            fps_opts.index(self._config.fps),
        )
        fps_row.connect("notify::selected", lambda r, *_: self._update("fps", fps_opts[r.get_selected()]))
        group.add(fps_row)

        qual_row = _combo_row(
            "Qualidade de vídeo",
            "Equilíbrio entre nitidez e tamanho do arquivo",
            _QUALITY_LABELS,
            VALID_QUALITIES.index(self._config.quality),
        )
        qual_row.connect(
            "notify::selected",
            lambda r, *_: self._update("quality", VALID_QUALITIES[r.get_selected()]),
        )
        group.add(qual_row)

        hw_row = _combo_row(
            "Aceleração de hardware",
            "Usa GPU (VAAPI/NVENC) quando disponível",
            _HW_LABELS,
            VALID_HW_ACCEL.index(self._config.hardware_accel),
        )
        hw_row.connect(
            "notify::selected",
            lambda r, *_: self._update("hardware_accel", VALID_HW_ACCEL[r.get_selected()]),
        )
        group.add(hw_row)

        self._dir_row = Adw.ActionRow(title="Pasta de destino", subtitle=self._config.output_dir)
        choose_btn = Gtk.Button(label="Escolher pasta...")
        choose_btn.set_valign(Gtk.Align.CENTER)
        choose_btn.connect("clicked", lambda *_: self._choose_output_folder())
        open_btn = Gtk.Button(icon_name="folder-open-symbolic", tooltip_text="Abrir pasta")
        open_btn.set_valign(Gtk.Align.CENTER)
        open_btn.connect("clicked", lambda *_: self._open_output_folder())
        self._dir_row.add_suffix(choose_btn)
        self._dir_row.add_suffix(open_btn)
        group.add(self._dir_row)

        page.add(group)
        return page

    def _choose_output_folder(self) -> None:
        dialog = Gtk.FileDialog(title="Escolher pasta para salvar vídeos")
        dialog.select_folder(self, None, self._on_folder_selected)

    def _on_folder_selected(self, dialog: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
        try:
            folder = dialog.select_folder_finish(result)
            if folder and folder.get_path():
                path = folder.get_path()
                self._update("output_dir", path)
                self._dir_row.set_subtitle(path)
        except Exception:
            pass

    def _open_output_folder(self) -> None:
        from pathlib import Path
        out = Path(self._config.output_dir)
        out.mkdir(parents=True, exist_ok=True)
        Gio.AppInfo.launch_default_for_uri(out.as_uri(), None)

    def _build_audio_page(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage(title="Áudio", icon_name="audio-input-microphone-symbolic")
        group = Adw.PreferencesGroup(title="Fontes de Áudio e Monitoramento")

        sys_row = Adw.SwitchRow(
            title="Gravar áudio do sistema",
            subtitle="Captura o som reproduzido no PC (@DEFAULT_MONITOR@)",
        )
        sys_row.set_active(self._config.record_system_audio)
        sys_row.connect(
            "notify::active",
            lambda r, *_: self._update("record_system_audio", r.get_active()),
        )
        group.add(sys_row)

        mic_row = Adw.SwitchRow(
            title="Gravar microfone",
            subtitle="Inclui a entrada do microfone na gravação",
        )
        mic_row.set_active(self._config.record_mic)
        mic_row.connect("notify::active", lambda r, *_: self._update("record_mic", r.get_active()))
        group.add(mic_row)

        # Device selector
        mics = [d for d in list_devices("Audio/Source") if not d.is_monitor]
        mic_ids = ["default"] + [d.device_id for d in mics]
        mic_names = ["Padrão do sistema"] + [d.display_name for d in mics]
        sel_idx = mic_ids.index(self._config.mic_device) if self._config.mic_device in mic_ids else 0
        mic_dev_row = _combo_row("Dispositivo de microfone", "Microfone ativo", tuple(mic_names), sel_idx)
        mic_dev_row.connect(
            "notify::selected",
            lambda r, *_: self._update("mic_device", mic_ids[r.get_selected()]),
        )
        group.add(mic_dev_row)
        page.add(group)

        test_group = Adw.PreferencesGroup(
            title="Testar Microfone (VU Meter e Me Ouvir)",
            description="O microfone só fica ativo enquanto esta aba estiver aberta.",
        )
        self._vu_bar = Gtk.ProgressBar()
        self._vu_bar.set_valign(Gtk.Align.CENTER)
        self._vu_bar.set_size_request(180, -1)
        vu_row = Adw.ActionRow(title="Nível de entrada (VU Meter)")
        vu_row.add_suffix(self._vu_bar)
        test_group.add(vu_row)

        self._loopback_btn = Gtk.ToggleButton(label="Testar / Me ouvir")
        self._loopback_btn.set_valign(Gtk.Align.CENTER)
        self._loopback_btn.connect("toggled", self._on_loopback_toggled)

        sample_btn = Gtk.Button(label="Gravar 5s e ouvir")
        sample_btn.set_valign(Gtk.Align.CENTER)
        sample_btn.connect("clicked", lambda *_: record_and_playback_sample(self._config.mic_device))

        listen_row = Adw.ActionRow(
            title="Retorno de áudio (use fones de ouvido)",
            subtitle="Desliga automaticamente após 60s ou se detectar microfonia",
        )
        listen_row.add_suffix(sample_btn)
        listen_row.add_suffix(self._loopback_btn)
        test_group.add(listen_row)
        page.add(test_group)
        return page

    def _on_vu_level(self, level: float) -> bool:
        if self._vu_bar:
            self._vu_bar.set_fraction(level)
        return False

    def _on_loopback_toggled(self, btn: Gtk.ToggleButton) -> None:
        if btn.get_active():
            if not is_default_sink_headphones():
                self.add_toast(Adw.Toast.new("Atenção: use fones de ouvido para evitar microfonia!"))
            self._audio_monitor.start(mic_device=self._config.mic_device, loopback=True)
        else:
            self._audio_monitor.start(mic_device=self._config.mic_device, loopback=False)

    def _on_feedback_detected(self) -> None:
        if self._loopback_btn:
            self._loopback_btn.set_active(False)
        self.add_toast(Adw.Toast.new("Microfonia detectada — retorno desligado automaticamente."))

    def _on_loopback_stopped(self) -> None:
        if self._loopback_btn and self._loopback_btn.get_active():
            self._loopback_btn.set_active(False)

    def _build_webcam_page(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage(title="Webcam", icon_name="camera-web-symbolic")
        group = Adw.PreferencesGroup(title="Sobreposição Picture-in-Picture (PiP)")

        enable_row = Adw.SwitchRow(title="Ativar webcam na gravação")
        enable_row.set_active(self._config.webcam_enabled)
        enable_row.connect("notify::active", lambda r, *_: self._update("webcam_enabled", r.get_active()))
        group.add(enable_row)

        corner_row = _combo_row(
            "Posição na tela",
            "Canto onde a câmera será exibida",
            _CORNER_LABELS,
            VALID_PIP_CORNERS.index(self._config.webcam_corner),
        )
        corner_row.connect(
            "notify::selected",
            lambda r, *_: self._update("webcam_corner", VALID_PIP_CORNERS[r.get_selected()]),
        )
        group.add(corner_row)

        size_row = _combo_row(
            "Tamanho",
            "Proporção em relação à largura da tela",
            _SIZE_LABELS,
            VALID_PIP_SIZES.index(self._config.webcam_size),
        )
        size_row.connect(
            "notify::selected",
            lambda r, *_: self._update("webcam_size", VALID_PIP_SIZES[r.get_selected()]),
        )
        group.add(size_row)

        shape_row = _combo_row(
            "Formato da moldura",
            "Aplicado via GPU quando suportado",
            _SHAPE_LABELS,
            VALID_PIP_SHAPES.index(self._config.webcam_shape),
        )
        shape_row.connect(
            "notify::selected",
            lambda r, *_: self._update("webcam_shape", VALID_PIP_SHAPES[r.get_selected()]),
        )
        group.add(shape_row)

        mirror_row = Adw.SwitchRow(title="Espelhar câmera horizontalmente")
        mirror_row.set_active(self._config.webcam_mirror)
        mirror_row.connect("notify::active", lambda r, *_: self._update("webcam_mirror", r.get_active()))
        group.add(mirror_row)

        page.add(group)
        return page

    def _build_shortcuts_page(self) -> Adw.PreferencesPage:
        page = Adw.PreferencesPage(title="Atalhos", icon_name="preferences-desktop-keyboard-shortcuts-symbolic")
        group = Adw.PreferencesGroup(
            title="Atalhos Globais",
            description="Em Wayland, atalhos globais são gerenciados pelo portal do sistema ou via comando CLI.",
        )
        cli_row = Adw.ActionRow(
            title="Comando para atalho personalizado",
            subtitle="linuxrec --toggle",
        )
        group.add(cli_row)
        page.add(group)
        return page

    def _update(self, field_name: str, value: object) -> None:
        setattr(self._config, field_name, value)
        self._config.save()
