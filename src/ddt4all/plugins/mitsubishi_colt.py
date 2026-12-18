"""Experimental, read-only Mitsubishi Colt Z30 diagnostics."""

from contextlib import nullcontext
from datetime import datetime
from pathlib import Path
from threading import Event

from PyQt5 import QtCore, QtWidgets as Qt

from ddt4all import options
from ddt4all.core.mitsubishi import colt
from ddt4all.core.mitsubishi.transport import Link, session

_ = options._dynamic_gettext
category = "Mitsubishi"
plugin_name = "Colt Z30 · MUT-III"
standalone = True

# Synthetic application PDUs. No vehicle captures or real VINs.
_DEMO = {
    "1A87": "5A8704640102FF0102030405" + b"DEMO000001".hex(),
    "1A89": "5A8900000001",
    "1A90": "5A90" + b"TESTZ300000000001".hex(),
    "1A88": "5A88" + b"TESTZ300000000001".hex(),
    colt.DTC: "5802171060D10920",
    colt.HEX_DTC: "5801270120",
    "171710": "57011710600102",
    "17D109": "5701D10920",
    "2101": "61010001020304050607",
    "010C": "410C0CE4",
    "010D": "410D00",
    "0105": "41057C",
    "010F": "410F40",
    "010B": "410B23",
    "0111": "411120",
    "0104": "41042A",
}


def _demo(request):
    return bytes.fromhex(_DEMO.get(request, "7F" + request[:2] + "31"))


class Reader(QtCore.QThread):
    trace = QtCore.pyqtSignal(str)
    result = QtCore.pyqtSignal(list)
    failed = QtCore.pyqtSignal(str)

    def __init__(self, adapter, link, requests, repeat):
        super().__init__()
        self.adapter = adapter
        self.link = link
        self.requests = requests
        self.repeat = repeat
        self.stop = Event()

    def run(self):
        channel = (
            nullcontext(_demo)
            if self.adapter is None
            else session(self.adapter, self.link, self.trace.emit)
        )
        try:
            with channel as read:
                while not self.stop.is_set():
                    if self.repeat:
                        prefix = "DEMO · " if self.adapter is None else ""
                        stamp = datetime.now().isoformat(timespec="milliseconds")
                        self.trace.emit(f"{prefix}{stamp} · {self.link}")
                    rows = []
                    received = False
                    for request in self.requests:
                        if self.stop.is_set():
                            return
                        try:
                            reply = read(request)
                            self.trace.emit(f"{request} → {colt.hex_bytes(reply)}")
                            rows.extend(colt.decode(request, reply))
                            received = True
                        except colt.DiagnosticError as error:
                            self.trace.emit(f"{request} · {error}")
                            rows.append((request, str(error)))
                    self.result.emit(rows)
                    if not received or not self.repeat or self.stop.wait(1):
                        return
        except Exception as error:
            # Port errors must be visible to the operator even during teardown.
            self.failed.emit(str(error))


def _hex_field(digits, value, minimum=0, maximum=None):
    field = Qt.QSpinBox()
    field.setDisplayIntegerBase(16)
    field.setPrefix("0x")
    field.setRange(minimum, maximum if maximum is not None else 16**digits - 1)
    field.setValue(value)
    return field


class ColtDialog(Qt.QDialog):
    def __init__(self, adapter):
        super().__init__()
        self.adapter = adapter
        self.worker = None
        self.used = False
        self.setWindowTitle("Mitsubishi " + plugin_name)
        self.resize(790, 590)
        layout = Qt.QVBoxLayout(self)
        notice = Qt.QLabel(
            _("DEMO · Synthetic data only. No adapter access.")
            if adapter is None
            else _(
                "Experimental · Read only. Verify physical addresses for this ECU. "
                "Code descriptions refer to petrol MPI and Allshift."
            )
        )
        notice.setWordWrap(True)
        layout.addWidget(notice)
        self.controls = Qt.QWidget()
        layout.addWidget(self.controls)
        grid = Qt.QGridLayout(self.controls)
        grid.setContentsMargins(0, 0, 0, 0)
        self.bus = Qt.QComboBox()
        self.bus.addItem("CAN · 11 bit · 500 kbit/s · 6/14", 6)
        self.bus.addItem("K-Line · 10400 · Fast Init · 7", 5)
        self.bus.addItem("K-Line · 10400 · 5 baud init · 7", 4)
        self.tx = _hex_field(3, 0x7E0, 1, 0x7FF)
        self.rx = _hex_field(3, 0x7E8, 1, 0x7FF)
        self.target = _hex_field(2, 0x10, 1, 0xFE)
        grid.addWidget(self.bus, 0, 0)
        for i, (name, field) in enumerate(
            (("TX", self.tx), ("RX", self.rx), ("K-Line", self.target))
        ):
            grid.addWidget(Qt.QLabel(name), 0, 1 + 2 * i)
            grid.addWidget(field, 0, 2 + 2 * i)
        self.operation = Qt.QComboBox()
        self.operation.addItem(_("ECU identification and VIN"), colt.IDENTIFICATION)
        self.operation.addItem(_("Faults and status · SAE"), (colt.DTC,))
        self.operation.addItem(_("Faults and status · HEX"), (colt.HEX_DTC,))
        self.operation.addItem(_("Fault details · 17"), "17")
        self.operation.addItem(_("Local record · 21 (raw)"), "21")
        self.operation.addItem(_("Engine sensors · OBD-II 01"), colt.SENSORS)
        self.code = Qt.QLineEdit("P1710")
        self.code.setMaxLength(5)
        self.lid = _hex_field(2, 1)
        self.repeat = Qt.QCheckBox(_("Repeat every second"))
        grid.addWidget(self.operation, 1, 0)
        grid.addWidget(self.code, 1, 1, 1, 2)
        grid.addWidget(self.lid, 1, 1, 1, 2)
        grid.addWidget(self.repeat, 1, 3, 1, 4)
        self.table = Qt.QTableWidget(0, 2)
        self.table.setHorizontalHeaderLabels([_("Item"), _("Value / status")])
        self.table.horizontalHeader().setSectionResizeMode(
            0, Qt.QHeaderView.ResizeToContents
        )
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setEditTriggers(Qt.QAbstractItemView.NoEditTriggers)
        self.table.cellDoubleClicked.connect(self.select_fault)
        self.table.verticalHeader().hide()
        self.log = Qt.QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(3000)
        self.log.setPlaceholderText(_("ELM trace · May contain VIN"))
        split = Qt.QSplitter(QtCore.Qt.Vertical)
        split.addWidget(self.table)
        split.addWidget(self.log)
        split.setSizes([320, 130])
        layout.addWidget(split)
        actions = Qt.QHBoxLayout()
        layout.addLayout(actions)
        self.read = Qt.QPushButton(_("Read"))
        self.read.clicked.connect(self.start)
        self.stop = Qt.QPushButton(_("Stop"))
        self.stop.clicked.connect(self.cancel)
        self.stop.setEnabled(False)
        self.save = Qt.QPushButton(_("Save trace"))
        self.save.clicked.connect(self.export)
        self.save.setEnabled(False)
        self.close_button = Qt.QPushButton(_("Close"))
        self.close_button.clicked.connect(self.reject)
        actions.addWidget(self.read)
        actions.addWidget(self.stop)
        actions.addStretch()
        actions.addWidget(self.save)
        actions.addWidget(self.close_button)
        self.operation.currentIndexChanged.connect(self.configure)
        self.bus.currentIndexChanged.connect(self.configure)
        for field in (self.tx, self.rx, self.target, self.lid):
            field.valueChanged.connect(self.clear_result)
        self.code.textChanged.connect(self.clear_result)
        self.configure()

    def clear_result(self):
        self.table.setRowCount(0)

    def select_fault(self, row, column):
        if self.worker or self.operation.currentData() != (colt.DTC,):
            return
        code = self.table.item(row, 0).text()
        if len(code) == 5:
            self.operation.setCurrentIndex(self.operation.findData("17"))
            self.code.setText(code)

    def configure(self):
        can = self.bus.currentData() == 6
        self.tx.setEnabled(can)
        self.rx.setEnabled(can)
        self.target.setEnabled(not can)
        action = self.operation.currentData()
        self.code.setVisible(action == "17")
        self.lid.setVisible(action == "21")
        self.repeat.setVisible(action in ("21", colt.SENSORS))
        self.clear_result()

    def start(self):
        if self.worker:
            return
        self.clear_result()
        try:
            link = Link(
                self.bus.currentData(),
                self.tx.value(),
                self.rx.value(),
                self.target.value(),
            )
            requests = self.operation.currentData()
            if requests == "17":
                requests = (colt.dtc_request(self.code.text().strip().upper()),)
            elif requests == "21":
                requests = (f"21{self.lid.value():02X}",)
        except colt.DiagnosticError as error:
            self.show_error(str(error))
            return
        self.used = self.adapter is not None
        prefix = "" if self.used else "DEMO · "
        self.log.appendPlainText(
            f"{prefix}{datetime.now().isoformat(timespec='seconds')} · {link}"
        )
        self.set_busy(True)
        repeat = self.repeat.isVisible() and self.repeat.isChecked()
        self.worker = Reader(self.adapter, link, requests, repeat)
        self.worker.trace.connect(self.log.appendPlainText)
        self.worker.result.connect(self.display)
        self.worker.failed.connect(self.show_error)
        self.worker.finished.connect(self.finished_reading)
        self.worker.start()

    def show_error(self, message):
        self.log.appendPlainText(message)
        self.display([(_("Error"), message)])

    def display(self, rows):
        self.table.setRowCount(len(rows))
        for index, (name, value) in enumerate(rows):
            self.table.setItem(index, 0, Qt.QTableWidgetItem(name))
            self.table.setItem(index, 1, Qt.QTableWidgetItem(value))
        self.table.resizeRowsToContents()

    def set_busy(self, busy):
        for widget in (self.controls, self.read, self.save, self.close_button):
            widget.setEnabled(not busy)
        self.stop.setEnabled(busy)

    def finished_reading(self):
        self.worker = None
        self.set_busy(False)

    def cancel(self):
        if self.worker:
            self.worker.stop.set()
            self.stop.setEnabled(False)

    def reject(self):
        if self.worker:
            self.cancel()
        else:
            super().reject()

    def export(self):
        path, _filter = Qt.QFileDialog.getSaveFileName(
            self, _("Save trace (may include VIN)"), "colt-z30.txt", "*.txt"
        )
        if path:
            try:
                Path(path).write_text(self.log.toPlainText(), encoding="utf-8")
            except OSError as error:
                Qt.QMessageBox.warning(self, plugin_name, str(error))


def plugin_entry():
    adapter = None
    if not options.simulation_mode:
        adapter = options.elm
        if (
            options.opt_can2
            or getattr(adapter, "is_j2534_device", False)
            or not callable(getattr(adapter, "send_raw", None))
            or not adapter.connectionStat()
        ):
            Qt.QMessageBox.warning(
                None, plugin_name, _("Connect an ELM327 and disable CAN2.")
            )
            return False
    dialog = ColtDialog(adapter)
    dialog.exec_()
    return dialog.used
