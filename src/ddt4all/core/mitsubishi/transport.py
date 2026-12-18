"""Physical-address ELM327 transport for short Colt read requests."""

import re
from contextlib import contextmanager
from dataclasses import dataclass

from ddt4all.options import _dynamic_gettext as _

from .colt import DiagnosticError, validate


@dataclass(frozen=True)
class Link:
    protocol: int = 6  # ELM protocol 6 CAN, 5 KWP fast, 4 KWP 5-baud
    tx: int = 0x7E0
    rx: int = 0x7E8
    target: int = 0x10

    def __post_init__(self):
        if self.protocol == 6:
            if not (
                0 < self.tx < 0x800
                and 0 < self.rx < 0x800
                and self.tx != self.rx
                and 0x7DF not in (self.tx, self.rx)
            ):
                raise DiagnosticError(_("Use two distinct physical CAN IDs"))
        elif (
            self.protocol not in (4, 5)
            or not 0 < self.target < 0xFF
            or self.target == 0xF1
        ):
            raise DiagnosticError(_("Invalid K-Line configuration"))

    def commands(self):
        yield from (
            "ATPC",
            "ATD",
            f"ATTP{self.protocol}",
            "ATE1",
            "ATL0",
            "ATH1",
            "ATAL",
            "ATST80",
        )
        if self.protocol == 6:
            # CAF1 adds PCI and padding to requests. H1 preserves incoming
            # PCI, sequence numbers and arbitration IDs for verification.
            yield from (
                "ATD0",
                "ATCAF1",
                "ATCFC1",
                f"ATSH{self.tx:03X}",
                f"ATCRA{self.rx:03X}",
                f"ATFCSH{self.tx:03X}",
                "ATFCSD30000A",
                "ATFCSM1",
            )
        else:
            yield from ("ATIB10", f"ATSH81{self.target:02X}F1", "ATSRF1")
            if self.protocol == 4:
                yield from (f"ATIIA{self.target:02X}", "ATSI")
            else:
                yield "ATFI"
            yield "ATSW00"

    def __str__(self):
        if self.protocol == 6:
            return f"CAN 500 kbit/s · {self.tx:03X} → {self.rx:03X}"
        init = "fast" if self.protocol == 5 else "5 baud"
        return f"K-Line 10400 · {init} · F1 → {self.target:02X}"


def _lines(command, raw):
    lines = [
        "".join(line.upper().split()) for line in raw.replace(">", "\n").splitlines()
    ]
    lines = [line for line in lines if line and line != command]
    if not lines:
        raise DiagnosticError(_("Empty ELM reply"))
    return lines


def _can_packets(lines, rx):
    seq = total = 0
    data = bytearray()
    for line in lines:
        if not re.fullmatch(f"{rx:03X}" + r"(?:[0-9A-F]{2}){2,8}", line):
            raise DiagnosticError(_("Invalid CAN frame or RX ID"))
        frame = bytes.fromhex(line[3:])
        pci = frame[0]
        if total:
            remaining = total - len(data)
            if pci != (0x20 | seq) or len(frame) - 1 < min(remaining, 7):
                raise DiagnosticError(_("Invalid ISO-TP sequence or length"))
            data.extend(frame[1 : remaining + 1])
            seq = (seq + 1) % 16
            if len(data) == total:
                yield bytes(data)
                total = 0
        elif 1 <= pci <= 7 and len(frame) > pci:
            yield frame[1 : pci + 1]
        elif pci >> 4 == 1 and len(frame) == 8:
            total = ((pci & 15) << 8) | frame[1]
            if total < 8:
                raise DiagnosticError(_("Invalid ISO-TP length"))
            data = bytearray(frame[2:])
            seq = 1
        else:
            raise DiagnosticError(_("Invalid ISO-TP frame"))
    if total:
        raise DiagnosticError(_("Incomplete ISO-TP reply"))


def _kwp_packet(line, target):
    if not re.fullmatch(r"(?:[0-9A-F]{2}){5,260}", line):
        raise DiagnosticError(_("Invalid K-Line frame"))
    frame = bytes.fromhex(line)
    if frame[0] >> 6 != 2 or frame[1:3] != bytes((0xF1, target)):
        raise DiagnosticError(_("K-Line address mismatch"))
    length = frame[0] & 63
    offset = 3 if length else 4
    if not length:
        length = frame[3]
    if (
        not length
        or len(frame) != offset + length + 1
        or sum(frame[:-1]) % 256 != frame[-1]
    ):
        raise DiagnosticError(_("K-Line length or checksum error"))
    return frame[offset:-1]


def unpack(link, request, raw):
    lines = _lines(request, raw)
    for line in lines:
        if line == "NODATA":
            raise DiagnosticError("NO DATA")
        if re.search(r"TIMEOUT|ERROR|STOPPED|UNABLE|BUFFERFULL|\?", line):
            # Stop the whole poll on adapter/bus errors, even if a previous
            # measurement in this cycle succeeded.
            raise OSError(line)
    if link.protocol == 6:
        packets = list(_can_packets(lines, link.rx))
    else:
        packets = [_kwp_packet(line, link.target) for line in lines]
    pending = bytes.fromhex("7F" + request[:2] + "78")
    if not packets or any(packet != pending for packet in packets[:-1]):
        raise DiagnosticError(_("Ambiguous ECU reply"))
    return packets[-1]


@contextmanager
def session(elm, link, log):
    """Use DDT4All's open port, timing and log, without Renault sessions.

    elm.cmd sends raw ELM commands when currentprotocol is empty. The usual
    CAN path adds PCI itself and can turn negative replies into text.
    """

    def send(command):
        raw = elm.cmd(command)
        log(f"> {command}\n{raw.strip()}")
        return raw

    def setup(command):
        lines = _lines(command, send(command))
        if lines != ["OK"] and not (
            command in ("ATFI", "ATSI")
            and re.fullmatch(r"BUSINIT:\.*OK", "".join(lines))
        ):
            raise DiagnosticError(f"{command} · {' '.join(lines)}")

    def read(request):
        validate(request)
        return unpack(link, request, send(request))

    elm.startSession = elm.currentprotocol = elm.currentaddress = ""
    elm.currentsubprotocol = elm.lastinitrsp = ""
    elm.l1_cache = {}
    elm.clear_cache()
    try:
        for command in link.commands():
            setup(command)
        yield read
    finally:
        try:
            setup("ATPC")
        finally:
            setup("ATD")
