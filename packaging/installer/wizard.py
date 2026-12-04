#!/usr/bin/env python3
"""Qt 6 setup UI; only the backend is elevated."""
import argparse
import os
import codecs
import json
from pathlib import Path
import pwd
import sys
import network
import nixos_setup
from PySide6.QtCore import QElapsedTimer, QLockFile, QProcess, QTimer, Qt
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QHBoxLayout,
                              QInputDialog, QLabel, QLineEdit, QPushButton,
                              QMessageBox, QPlainTextEdit, QProgressBar, QVBoxLayout, QWizard, QWizardPage)

ROOT = Path(__file__).resolve().parents[2]

class Setup(QWizard):
    def __init__(self, initial_network=None, initial_flake=''):
        super().__init__()
        self.setWindowTitle('Umbra MicroModem Setup')
        self.setWindowIcon(QIcon(str(ROOT / 'icons/icon.png')))
        self.setWindowFlags(Qt.Dialog | Qt.CustomizeWindowHint | Qt.WindowTitleHint | Qt.WindowCloseButtonHint)
        self.setFixedSize(640, 500)
        self.setWizardStyle(QWizard.ModernStyle)
        self.setStyleSheet('''QWidget { background:#100e13; color:#eeeaf7; font-size:13px; }
            QLabel { background:transparent; } QLineEdit,QPlainTextEdit { background:#070707;
            border:1px solid #292330; border-radius:6px; padding:9px; }
            QPushButton { background:#7f4eec; color:white; border:1px solid #9862f7;
            border-radius:7px; padding:9px 18px; } QPushButton:disabled { background:#292330; color:#968ca4; }
            QCheckBox { padding:8px; }''')
        self.setStyleSheet(self.styleSheet() + '''QProgressBar { border:1px solid #292330;
            background:#070707; text-align:center; border-radius:4px; min-height:18px; }
            QProgressBar::chunk { background:#8b5cf6; border-radius:3px; }''')
        welcome = QWizardPage()
        welcome.setTitle('Your cellular gateway')
        welcome.setSubTitle('UMBRA MICROMODEM / SETUP')
        layout = QVBoxLayout(welcome)
        logo = QLabel()
        logo.setPixmap(QPixmap(str(ROOT / 'icons/icon.png')).scaled(72, 72, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        layout.addWidget(logo)
        text = QLabel('Install the desktop and a scoped system gateway service.\n\n'
                      'Wi-Fi keys stay in root-only configuration. The desktop connects through a local Unix socket.\n\n'
                      'Administrator authentication is required during installation. The desktop and this wizard run as your user.')
        text.setWordWrap(True)
        layout.addWidget(text)
        self.addPage(welcome)
        options = QWizardPage()
        options.setTitle('Installation settings')
        form = QFormLayout(options)
        self.user = QLineEdit(pwd.getpwuid(os.getuid()).pw_name)
        self.flake = QLineEdit(initial_flake)
        self.flake.setPlaceholderText('Detect local flake or enter a path')
        form.addRow('Authorized desktop user', self.user)
        nixos = Path('/etc/NIXOS').exists()
        form.addRow('Platform', QLabel('NixOS' if nixos else 'FHS Linux / systemd'))
        self.nixos = nixos
        if nixos:
            flake_row = QHBoxLayout()
            flake_row.addWidget(self.flake)
            browse = QPushButton('Browse')
            browse.clicked.connect(self.browse_flake)
            flake_row.addWidget(browse)
            form.addRow('Local flake', flake_row)
            self.discover = QPushButton('Discover hosts')
            self.discover.clicked.connect(self.discover_hosts)
            form.addRow(self.discover)
            self.host_proc = QProcess(self)
            self.host_proc.finished.connect(self.hosts_discovered)
            self.host_proc.errorOccurred.connect(self.host_discovery_error)
        detail = QLabel(
            'Setup adds MicroModem through a generated flake. Use micromodem-rebuild for future system rebuilds.'
            if nixos else
            'Installs the launcher under /usr/local/bin and a scoped system service. Requires Docker/Compose and networking tools.'
        )
        detail.setWordWrap(True)
        form.addRow(detail)
        self.remove = QCheckBox("Uninstall Umbra MicroModem (preserve settings and secrets)")
        form.addRow(self.remove)
        self.live = QCheckBox('Keep the running gateway online (NixOS)')
        self.live.setEnabled(nixos)
        self.live.setChecked(nixos and Path('/sys/class/net/mm-tun0').exists())
        self.live.setToolTip('Check the system activation plan before upgrading in place. Setup also does this automatically if it detects a running gateway.')
        self.remove.toggled.connect(lambda removing: self.live.setEnabled(nixos and not removing))
        form.addRow(self.live)
        self.consent = QCheckBox('Authorize the selected system changes for this user')
        form.addRow(self.consent)
        self.addPage(options)
        connectivity = QWizardPage()
        connectivity.setTitle('Download connection')
        connectivity.setSubTitle('Proxy settings apply only to this installation.')
        connection_form = QFormLayout(connectivity)
        initial_network = initial_network or {'mode': 'auto', 'settings': network.resolve()}
        self.auto_proxy = network.validate_environment(initial_network['settings'])
        self.proxy_mode = QComboBox()
        for label, value in [('Automatic (environment or gateway)', 'auto'), ('Manual proxy', 'manual'), ('Direct connection', 'direct')]:
            self.proxy_mode.addItem(label, value)
        self.proxy_url = QLineEdit(self.auto_proxy.get('https_proxy') or self.auto_proxy.get('all_proxy') or self.auto_proxy.get('http_proxy', ''))
        self.proxy_url.setPlaceholderText('http://192.168.49.1:8228 or socks5h://host:port')
        self.proxy_url.textChanged.connect(self.proxy_echo_changed)
        self.proxy_echo_changed()
        self.proxy_bypass = QLineEdit(self.auto_proxy.get('no_proxy', 'localhost,127.0.0.1,::1'))
        connection_form.addRow('Connection', self.proxy_mode)
        connection_form.addRow('Proxy URL', self.proxy_url)
        connection_form.addRow('Bypass hosts', self.proxy_bypass)
        self.proxy_status = QLabel()
        self.proxy_status.setWordWrap(True)
        connection_form.addRow(self.proxy_status)
        self.proxy_mode.currentIndexChanged.connect(self.proxy_mode_changed)
        self.proxy_mode.setCurrentIndex(max(0, self.proxy_mode.findData(initial_network['mode'])))
        self.proxy_mode_changed()
        self.connection_id = self.addPage(connectivity)
        self.progress = QWizardPage()
        self.progress.setTitle('Install Umbra MicroModem')
        progress = QVBoxLayout(self.progress)
        self.stage = QLabel('Ready to install')
        self.stage.setWordWrap(True)
        progress.addWidget(self.stage)
        self.overall = QProgressBar()
        self.overall.setRange(0, 6)
        self.overall.setValue(0)
        self.overall.setFormat('%v / %m steps completed')
        progress.addWidget(self.overall)
        self.activity = QProgressBar()
        self.activity.setFixedHeight(5)
        self.activity.setTextVisible(False)
        self.activity.setRange(0, 1)
        progress.addWidget(self.activity)
        self.elapsed = QLabel('Elapsed: 00:00')
        progress.addWidget(self.elapsed)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.document().setMaximumBlockCount(2000)
        progress.addWidget(self.log)
        self.progress_id = self.addPage(self.progress)
        self.currentIdChanged.connect(self.changed)
        self.proc = QProcess(self)
        self.proc.setProcessChannelMode(QProcess.MergedChannels)
        self.proc.readyReadStandardOutput.connect(self.read_output)
        self.proc.finished.connect(self.finished)
        self.proc.started.connect(self.send_proxy)
        self.proc.errorOccurred.connect(self.process_error)
        self.decoder = codecs.getincrementaldecoder('utf-8')(errors='replace')
        self.output_buffer = ''
        self.clock = QElapsedTimer()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.update_elapsed)
        self.completion_handled = False
        self.started = False
        self.success = False
        self.selected_proxy = {}

    def browse_flake(self):
        path, _ = QFileDialog.getOpenFileName(self, 'Select a NixOS flake', '', 'Nix flake (flake.nix)')
        if path:
            self.flake.setText(path)

    def discover_hosts(self):
        try:
            self.discovery_target, self.discovery_host = nixos_setup.local_flake(self.flake.text(), exclude=ROOT)
        except (OSError, ValueError) as error:
            QMessageBox.information(self, 'Select a flake', str(error))
            return
        command = nixos_setup.host_command(self.discovery_target)
        self.discovery_input = self.flake.text()
        self.discover.setEnabled(False)
        self.discover.setText('Discovering hosts…')
        self.host_proc.start(command[0], command[1:])

    def reset_discover_button(self):
        self.discover.setText('Discover hosts')
        self.discover.setEnabled(True)

    def host_discovery_error(self, error):
        if error == QProcess.FailedToStart:
            self.reset_discover_button()
            QMessageBox.information(self, 'Host discovery failed', self.host_proc.errorString())

    def hosts_discovered(self, code, *_):
        self.reset_discover_button()
        if self.discovery_input != self.flake.text() or self.currentId() != 1:
            return
        output = bytes(self.host_proc.readAllStandardOutput()).decode(errors='replace')
        errors = bytes(self.host_proc.readAllStandardError()).decode(errors='replace')
        try:
            if code:
                raise ValueError(network.redact(errors.strip(), self.auto_proxy) or 'Nix could not evaluate the flake')
            hosts = nixos_setup.host_names(output)
        except ValueError as error:
            QMessageBox.information(self, 'Host discovery failed', str(error))
            return
        selected, accepted = QInputDialog.getItem(
            self, 'Choose a NixOS host', 'Host', hosts,
            hosts.index(self.discovery_host) if self.discovery_host in hosts else 0, False,
        )
        if accepted:
            self.flake.setText(str(self.discovery_target) + '#' + selected)

    def proxy_mode_changed(self):
        mode = self.proxy_mode.currentData()
        self.proxy_url.setEnabled(mode == 'manual')
        self.proxy_bypass.setEnabled(mode != 'direct')
        detected = any(key in self.auto_proxy for key in network.PROXY_KEYS)
        self.proxy_status.setText('Proxy detected automatically.' if mode == 'auto' and detected else
                                 'No proxy detected; downloads use a direct connection.' if mode == 'auto' else
                                 'Enter a proxy URL including its scheme and port.' if mode == 'manual' else
                                 'Downloads use a direct connection.')

    def proxy_echo_changed(self):
        authority = self.proxy_url.text().partition('://')[2].split('/', 1)[0]
        self.proxy_url.setEchoMode(QLineEdit.PasswordEchoOnEdit if '@' in authority else QLineEdit.Normal)

    def proxy_settings(self):
        mode = self.proxy_mode.currentData()
        if mode == 'auto':
            values = dict(self.auto_proxy)
            if self.proxy_bypass.text():
                values['no_proxy'] = values['NO_PROXY'] = self.proxy_bypass.text()
            return network.validate_environment(values)
        return network.resolve(mode, self.proxy_url.text().strip(), self.proxy_bypass.text())

    def send_proxy(self):
        self.proc.write((json.dumps(self.selected_proxy) + '\n').encode())
        self.proc.closeWriteChannel()

    def validateCurrentPage(self):
        if self.currentId() == 1 and not self.consent.isChecked():
            QMessageBox.information(self, 'Review settings', 'Select the authorization checkbox to install.')
            return False
        if self.currentId() == 1 and self.nixos:
            try:
                target, host = nixos_setup.local_flake(self.flake.text(), exclude=ROOT)
            except (OSError, ValueError) as error:
                QMessageBox.information(self, 'Select a flake', str(error))
                return False
            self.flake.setText(str(target) + ('#' + host if host else ''))
        if self.currentId() == self.connection_id:
            try:
                self.proxy_settings()
            except ValueError as error:
                QMessageBox.information(self, 'Proxy settings', str(error))
                return False
        return True

    def changed(self, page):
        if page != self.progress_id or self.started:
            return
        self.selected_proxy = self.proxy_settings()
        self.started = True
        self.stage.setText('Waiting for administrator authorization…')
        self.activity.setRange(0, 0)
        self.clock.start()
        self.timer.start(1000)
        self.button(QWizard.FinishButton).setEnabled(False)
        self.button(QWizard.BackButton).setEnabled(False)
        self.button(QWizard.CancelButton).setEnabled(False)
        # Nix Python is absolute and includes required runtime closure references.
        self.proc.start('pkexec', [sys.executable, '-I', str(ROOT / 'packaging/installer/backend.py'),
                                 '--user', self.user.text(), '--flake', self.flake.text(), '--progress-json', '--proxy-stdin']
                        + (['--uninstall'] if self.remove.isChecked() else [])
                        + (['--live'] if self.live.isChecked() and not self.remove.isChecked() else []))

    def update_elapsed(self):
        seconds = max(0, self.clock.elapsed() // 1000)
        self.elapsed.setText(f'Elapsed: {seconds // 60:02d}:{seconds % 60:02d}')

    def read_output(self):
        self.output_buffer += self.decoder.decode(bytes(self.proc.readAllStandardOutput()))
        while '\n' in self.output_buffer:
            line, self.output_buffer = self.output_buffer.split('\n', 1)
            self.handle_line(line)

    def handle_line(self, line):
        line = network.redact(line, self.selected_proxy)
        if line.startswith('MICROMODEM_PROGRESS '):
            try:
                event = json.loads(line.removeprefix('MICROMODEM_PROGRESS '))
                step, total, label = event['step'], event['total'], event['label']
                if type(step) is not int or type(total) is not int or not 1 <= step <= total <= 100 or not isinstance(label, str):
                    raise ValueError('Invalid progress event')
                self.overall.setRange(0, total)
                self.overall.setValue(step - 1)
                self.stage.setText(f'Step {step} of {total} — {label}')
                self.log.appendPlainText(f'[{step}/{total}] {label}')
                return
            except (ValueError, TypeError, KeyError):
                pass
        self.log.appendPlainText(line)

    def process_error(self, error):
        if error == QProcess.FailedToStart:
            self.log.appendPlainText(self.proc.errorString())
            self.finished(1)

    def finished(self, code, *_):
        if self.completion_handled:
            return
        self.read_output()
        if self.output_buffer:
            self.handle_line(self.output_buffer)
            self.output_buffer = ''
        self.completion_handled = True
        self.success = code == 0
        self.timer.stop()
        if self.clock.isValid():
            self.update_elapsed()
        self.activity.setRange(0, 1)
        self.activity.setValue(1 if self.success else 0)
        if self.success:
            self.overall.setValue(self.overall.maximum())
            self.stage.setText('Complete')
            if self.remove.isChecked():
                self.log.appendPlainText('\nUninstalled. Configuration and secrets were preserved.')
            else:
                self.log.appendPlainText('\nInstalled. Sign out and back in if needed, then launch Umbra MicroModem from your app menu.')
        else:
            self.stage.setText('Installation failed — see details below')
            self.log.appendPlainText('\nInstallation failed. Review the output above.')
        self.button(QWizard.FinishButton).setEnabled(True)

    def reject(self):
        if self.proc.state() != QProcess.NotRunning:
            return
        super().reject()

if __name__ == '__main__':
    if os.geteuid() == 0:
        raise SystemExit('Run the wizard as your desktop user, not root.')
    app = QApplication(sys.argv)
    initial_network = None
    if '--network-stdin' in sys.argv:
        initial_network = json.loads(sys.stdin.buffer.readline(32769))
        network.validate_environment(initial_network['settings'])
    lock = QLockFile(str(Path(os.environ.get('XDG_RUNTIME_DIR', '/tmp')) / f'micromodem-setup-{os.getuid()}.lock'))
    lock.setStaleLockTime(0)
    if not lock.tryLock(0):
        QMessageBox.information(None, 'Umbra MicroModem Setup', 'Umbra MicroModem Setup is already open.')
        sys.exit(0)
    parser = argparse.ArgumentParser()
    parser.add_argument('--network-stdin', action='store_true')
    parser.add_argument('--flake', default='')
    args, _ = parser.parse_known_args()
    wizard = Setup(initial_network, args.flake)
    wizard.show()
    sys.exit(app.exec())
