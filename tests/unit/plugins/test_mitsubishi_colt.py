from unittest.mock import Mock

import pytest

from ddt4all import options
from ddt4all.plugins import mitsubishi_colt as plugin
from ddt4all.ui.main_window.main_widget import MainWidget


@pytest.mark.parametrize(
    "operation,first",
    [
        (0, "DEMO000001"),
        (1, "P1710"),
        (2, "0x2701"),
        (3, "P1710"),
        (4, "LID 01"),
        (5, "825 rpm"),
    ],
)
def test_demo(qtbot, operation, first):
    dialog = plugin.ColtDialog(None)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.operation.setCurrentIndex(operation)
    dialog.read.click()
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert first in [dialog.table.item(0, i).text() for i in range(2)]
    assert "DEMO" in dialog.log.toPlainText()
    assert not dialog.used
    dialog.bus.setCurrentIndex(1)
    assert dialog.target.isEnabled()
    assert not dialog.tx.isEnabled()
    assert dialog.table.rowCount() == 0


def test_stop(qtbot):
    dialog = plugin.ColtDialog(None)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.operation.setCurrentIndex(4)
    dialog.repeat.setChecked(True)
    dialog.read.click()
    qtbot.waitUntil(lambda: dialog.table.rowCount() == 1)
    assert not dialog.controls.isEnabled()
    dialog.reject()
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert dialog.controls.isEnabled()


def test_shared_adapter(qtbot, tmp_path, mocker):
    adapter = Mock()
    adapter.cmd.side_effect = lambda cmd: (
        "7E8 05 58 01 17 10 60 00 00\r>" if cmd == "1800FF00" else "OK\r>"
    )
    dialog = plugin.ColtDialog(adapter)
    qtbot.addWidget(dialog)
    dialog.operation.setCurrentIndex(1)
    dialog.read.click()
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert dialog.table.item(0, 0).text() == "P1710"
    assert dialog.used
    dialog.table.cellDoubleClicked.emit(0, 0)
    assert dialog.operation.currentData() == "17"
    assert dialog.code.text() == "P1710"
    adapter.cmd.assert_called_with("ATD")
    target = tmp_path / "log.txt"
    mocker.patch.object(
        plugin.Qt.QFileDialog, "getSaveFileName", return_value=(str(target), "")
    )
    dialog.save.click()
    assert "7E8 05 58" in target.read_text(encoding="utf-8")


def test_no_j2534(mocker, monkeypatch):
    warning = mocker.patch.object(plugin.Qt.QMessageBox, "warning")
    monkeypatch.setattr(options, "simulation_mode", False)
    monkeypatch.setattr(options, "elm", Mock(is_j2534_device=True))
    assert not plugin.plugin_entry()
    warning.assert_called_once()
    options.elm.cmd.assert_not_called()


def test_pause_existing_ecu():
    window = Mock()
    view = window.paramview
    view.timer.isActive.return_value = True
    view.tester_timer.isActive.return_value = False

    def entry():
        view.timer.stop.assert_called_once()
        view.timer.start.assert_not_called()
        return True

    MainWidget.launchStandalone(window, entry)
    view.initELM.assert_called_once()
    view.timer.start.assert_called_once()
    view.tester_timer.start.assert_not_called()


def test_direct_edition_mode_without_database(qapp, mocker, monkeypatch, tmp_path):
    import io
    from types import SimpleNamespace
    import ddt4all.main as main

    monkeypatch.chdir(tmp_path)
    for name in (
        "simulation_mode",
        "opt_can2",
        "report_data",
        "socket_timeout",
        "promode",
    ):
        monkeypatch.setattr(options, name, getattr(options, name, None), raising=False)
    monkeypatch.setattr(
        main, "sys", SimpleNamespace(argv=["ddt4all"], stdout=io.BytesIO())
    )
    for name in ("get_config_dir", "get_json_dir", "get_logs_dir"):
        mocker.patch.object(main, name, return_value=tmp_path)
    mocker.patch.object(main, "load_this")
    mocker.patch.object(
        main, "build_parser"
    ).return_value.parse_args.return_value = SimpleNamespace()
    mocker.patch.object(main, "set_theme_style")
    mocker.patch.object(main, "set_socket_timeout")
    mocker.patch.object(main.elm, "detect_usb_device")
    mocker.patch.object(main.MainWindowOptions, "rescan_ports")
    mocker.patch.object(main.widgets, "QApplication", return_value=qapp)
    mocker.patch.object(main, "MainWidget", side_effect=AssertionError("database"))
    elm = mocker.patch.object(main.elm, "ELM")

    def choose(dialog):
        assert not dialog.colt_mode.isChecked()
        dialog.colt_mode.setChecked(True)
        dialog.demoMode()
        return dialog.result()

    monkeypatch.setattr(main.MainWindowOptions, "exec_", choose)
    opened = []
    monkeypatch.setattr(plugin.ColtDialog, "exec_", lambda d: opened.append(d.adapter))
    assert main.main() == 0
    assert opened == [None]
    elm.assert_not_called()


def test_bus_error_stops_cycle(qtbot):
    adapter = Mock()
    adapter.cmd.side_effect = lambda cmd: {
        "010C": "7E8 04 41 0C 0F A0",
        "010D": "CAN ERROR",
    }.get(cmd, "OK")
    dialog = plugin.ColtDialog(adapter)
    qtbot.addWidget(dialog)
    dialog.show()
    dialog.operation.setCurrentIndex(5)
    dialog.repeat.setChecked(True)
    dialog.read.click()
    qtbot.waitUntil(lambda: dialog.worker is None)
    assert "CANERROR" in dialog.table.item(0, 1).text()
    assert [c.args[0] for c in adapter.cmd.call_args_list][-3:] == [
        "010D",
        "ATPC",
        "ATD",
    ]
