# LinuxRec

Native screen recorder for **Linux (Wayland/PipeWire and X11)** built with **Python 3 + GTK4 / Libadwaita + GStreamer**.

## Features
- **System tray (StatusNotifierItem)** with automatic fallback to a **mini control window** in environments without AppIndicator.
- **Accurate compositor capture** (`xdg-desktop-portal` + PipeWire): records the **default system cursor** and on-screen visual effects (such as *desklens*).
- **MP4 by default** (with **MKV, WebM, and MOV** options in Settings) + crash-resilient fragmented `.part` recording and `faststart` remuxing.
- **Pause / Resume** into a single file, off-video countdown, and **Monitor, Window, or Area/Region** selection with HiDPI scaling.
- **System audio + Microphone** with on-demand **VU Meter** and feedback-protected **"Hear myself"** monitoring.
- **Webcam Picture-in-Picture (PiP)** configurable by corner, size, and shape, plus post-recording **Preview + Trim**.

## Dependencies by Distro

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

## Local Installation and Usage

```bash
chmod +x scripts/install-local.sh
./scripts/install-local.sh
linuxrec --doctor   # Check codecs and environment
linuxrec            # Start in tray (or mini control window)
linuxrec --toggle   # Start/stop recording (ideal for system shortcuts)
linuxrec --settings # Open settings
```

## Tests
```bash
dbus-run-session -- env PYTHONPATH=src python3 -m unittest discover -s tests -v
```
