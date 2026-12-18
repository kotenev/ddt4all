"""ELM serial round trip through a local pseudo-terminal, no car required."""

import os
import select
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
import serial

from ddt4all import options
from ddt4all.core.elm.elm import ELM
from ddt4all.core.elm.port import Port
from ddt4all.core.mitsubishi import colt
from ddt4all.core.mitsubishi.transport import Link, session


def emulate(fd):
    protocol = None
    requests = []
    pending = b""
    while select.select([fd], [], [], 3)[0]:
        pending += os.read(fd, 256)
        if b"\r" not in pending:
            continue
        command, pending = pending.split(b"\r", 1)
        if command == b"END":
            break
        answer = b"OK"
        if command.startswith(b"ATTP"):
            protocol = int(command[-1:])
        if command in (b"ATFI", b"ATSI"):
            answer = b"BUS INIT: ...OK"
        if not command.startswith(b"AT"):
            requests.append((protocol, command))
            if protocol == 6:
                answer = b"7E8 10 08 58 02 17 10 60 D1\r7E8 21 09 20 FF FF FF FF FF"
            else:
                data = bytes.fromhex("88 F1 10 58 02 17 10 60 D1 09 20")
                answer = (data + bytes([sum(data) % 256])).hex(" ").encode()
        os.write(fd, command + b"\r" + answer + b"\r\r>")
    return requests


@pytest.mark.skipif(not hasattr(os, "openpty"), reason="POSIX pseudo-terminal")
def test_switch_transports(monkeypatch):
    monkeypatch.setattr(options, "simulation_mode", False)
    master, slave = os.openpty()
    try:
        with serial.Serial(os.ttyname(slave), 38400, timeout=0.1) as uart:
            # Skip hardware discovery and baud negotiation only.
            port = Port.__new__(Port)
            port.hdr = uart
            port._lock = threading.Lock()
            port.connectionStatus = True
            adapter = ELM.__new__(ELM)
            adapter.port = port
            adapter.portTimeout = 1
            adapter.startSession = "10C0"
            adapter.currentprotocol = "can"
            with ThreadPoolExecutor(max_workers=1) as pool:
                emulator = pool.submit(emulate, master)
                try:
                    for protocol in (6, 4, 5):
                        with session(
                            adapter, Link(protocol), lambda line: None
                        ) as read:
                            rows = colt.decode(colt.DTC, read(colt.DTC))
                            assert [name for name, value in rows] == ["P1710", "U1109"]
                finally:
                    adapter.port = None
                    uart.write(b"END\r")
                assert emulator.result(timeout=3) == [
                    (6, b"1800FF00"),
                    (4, b"1800FF00"),
                    (5, b"1800FF00"),
                ]
    finally:
        os.close(slave)
        os.close(master)
