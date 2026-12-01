project('linuxrec',
  version: '0.1.0',
  meson_version: '>= 0.62.0',
  license: 'MIT',
)

python = import('python')
py_inst = python.find_installation('python3', required: true)

install_subdir('src/linuxrec', install_dir: py_inst.get_install_dir())

install_data(
  'data/io.github.linuxrec.LinuxRec.desktop',
  install_dir: get_option('datadir') / 'applications',
)

install_data(
  'data/io.github.linuxrec.LinuxRec.metainfo.xml',
  install_dir: get_option('datadir') / 'metainfo',
)

install_data(
  'data/icons/hicolor/scalable/apps/io.github.linuxrec.LinuxRec.svg',
  'data/icons/hicolor/scalable/apps/io.github.linuxrec.LinuxRec-recording.svg',
  'data/icons/hicolor/scalable/apps/io.github.linuxrec.LinuxRec-paused.svg',
  install_dir: get_option('datadir') / 'icons/hicolor/scalable/apps',
)
