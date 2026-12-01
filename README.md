# LinuxRec

Gravador de tela nativo para **Linux (Wayland/PipeWire e X11)** construído com **Python 3 + GTK4 / Libadwaita + GStreamer**.

## Recursos
- **Bandeja do sistema (StatusNotifierItem)** com fallback automático para **mini janela de controle** em ambientes sem AppIndicator.
- **Captura fiel do compositor** (`xdg-desktop-portal` + PipeWire): grava o **cursor padrão do sistema** e efeitos visuais de tela (como o *desklens*).
- **MP4 por padrão** (com opção de **MKV, WebM e MOV** nas Configurações) + gravação fragmentada `.part` resistente a crashes e remux `faststart`.
- **Pausa / Retomada** em um único arquivo, contagem regressiva (fora do vídeo) e seleção de **Monitor, Janela ou Área/Região** com ajuste HiDPI.
- **Áudio do sistema + Microfone** com **VU Meter** sob demanda e **"Me ouvir"** protegido contra microfonia.
- **Webcam Picture-in-Picture (PiP)** configurável por canto, tamanho e formato, além de **Preview + Corte (Trim)** pós-gravação.

## Dependências por Distro

### Ubuntu / Debian
```bash
sudo apt install python3-gi python3-gi-cairo gir1.2-gtk-4.0 gir1.2-adw-1 \
  gir1.2-gstreamer-1.0 gstreamer1.0-plugins-base gstreamer1.0-plugins-good \
  gstreamer1.0-plugins-ugly gstreamer1.0-libav gstreamer1.0-pipewire
```

### Fedora
```bash
sudo dnf install python3-gobject gtk4 libadwaita gstreamer1 \
  gstreamer1-plugins-base gstreamer1-plugins-good gstreamer1-plugin-openh264
```

### Arch Linux
```bash
sudo pacman -S python-gobject gtk4 libadwaita gstreamer \
  gst-plugins-base gst-plugins-good gst-plugins-ugly gst-libav gst-plugin-pipewire
```

## Instalação Local e Uso

```bash
chmod +x scripts/install-local.sh
./scripts/install-local.sh
linuxrec --doctor   # Verifica codecs e ambiente
linuxrec            # Inicia na bandeja (ou mini janela)
linuxrec --toggle   # Inicia/para gravação (ideal para atalhos do sistema)
linuxrec --settings # Abre as configurações
```

## Testes
```bash
dbus-run-session -- env PYTHONPATH=src python3 -m unittest discover -s tests -v
```
