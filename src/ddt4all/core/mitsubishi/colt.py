"""Read-only DCX/MMC KWP2000 services for Colt Z30.

Lengths and offsets include the service byte. See documentation/colt-z30.md
for the original message definitions and the limits of the vehicle profile.
"""

import re

from ddt4all.options import _dynamic_gettext as _

from .faults import FAULTS

IDENTIFICATION = ("1A87", "1A89", "1A90", "1A88")
DTC = "1800FF00"
HEX_DTC = "1802FF00"
# J1979 mode 01 is a separate, optional source of engine measurements.
SENSORS = ("010C", "010D", "0105", "010F", "010B", "0111", "0104")


class DiagnosticError(ValueError):
    """No usable response to this particular request."""


def validate(request):
    if request in IDENTIFICATION + (DTC, HEX_DTC) + SENSORS:
        return
    if re.fullmatch(r"21[0-9A-F]{2}", request):
        return
    if re.fullmatch(r"17[0-9A-F]{4}", request):
        code = int(request[2:], 16)
        if code < 0xFF00 and code & 0x3FFF:
            return
    raise DiagnosticError(_("Unsupported read request"))


def hex_bytes(data):
    return data.hex(" ").upper()


def dtc_name(high, low):
    return f"{'PCBU'[high >> 6]}{high & 0x3F:02X}{low:02X}"


def dtc_request(name):
    if not re.fullmatch(r"[PCBU][0-3][0-9A-F]{3}", name):
        raise DiagnosticError(_("Use a code such as P1710"))
    code = "PCBU".index(name[0]) << 14 | int(name[1:], 16)
    request = f"17{code:04X}"
    validate(request)
    return request


def _status(value):
    states = (_("Not detected"), _("Stored"), _("Pending"), _("Active"))
    parts = [states[(value >> 5) & 3]]
    if value & 0x80:
        parts.append(_("Warning requested"))
    if value & 0x10:
        parts.append(_("Test incomplete"))
    return ", ".join(parts) + f" [0x{value:02X}]"


def _faults(request, data):
    if not data:
        raise DiagnosticError(_("Missing DTC count"))
    count = data[0]
    detail = request.startswith("17")
    if detail and count == 1:
        if len(data) < 4 or data[1:3] != bytes.fromhex(request[2:]):
            raise DiagnosticError(_("DTC mismatch"))
    elif (detail and count) or len(data) != 1 + 3 * count:
        raise DiagnosticError(_("DTC count and length disagree"))
    if not count:
        return [("DTC", _("No codes returned"))]
    rows = []
    for i in range(1, count * 3, 3):
        high, low, status = data[i : i + 3]
        if request == HEX_DTC:
            name = f"0x{high:02X}{low:02X}"
        else:
            name = dtc_name(high, low)
        description = FAULTS.get(name)
        value = _status(status)
        if description:
            value += " · " + _(description)
        rows.append((name, value))
    if detail and len(data) > 4:
        rows.append((_("Supplier data"), hex_bytes(data[4:])))
    return rows


def _identification(data):
    part = data[10:]
    return [
        (
            _("Part number"),
            part.decode("ascii").strip()
            if part.isascii() and part.decode("ascii").isprintable()
            else hex_bytes(part),
        ),
        (_("Hardware version"), data[5:7].hex(".").upper()),
        (_("Software version"), data[7:10].hex(".").upper()),
        (_("Origin / supplier"), hex_bytes(data[:2])),
        (_("Diagnostic information"), hex_bytes(data[2:4])),
    ]


def _sensor(request, data):
    if len(data) != (2 if request == "010C" else 1):
        raise DiagnosticError(_("Invalid measurement length"))
    number = int.from_bytes(data, "big")
    return {
        "010C": (_("Engine speed"), f"{number / 4:g} rpm"),
        "010D": (_("Vehicle speed"), f"{number} km/h"),
        "0105": (_("Coolant temperature"), f"{number - 40} °C"),
        "010F": (_("Intake air temperature"), f"{number - 40} °C"),
        "010B": (_("Manifold pressure"), f"{number} kPa"),
        "0111": (_("Throttle position"), f"{number * 100 / 255:.1f} %"),
        "0104": (_("Calculated load"), f"{number * 100 / 255:.1f} %"),
    }[request]


def decode(request, reply):
    """Return display rows only for a complete, matching application PDU."""
    validate(request)
    query = bytes.fromhex(request)
    if len(reply) == 3 and reply[:2] == bytes((0x7F, query[0])):
        reason = {
            0x11: _("Service not supported"),
            0x12: _("Subfunction not supported"),
            0x21: _("ECU busy"),
            0x22: _("Conditions not met"),
            0x31: _("Request out of range"),
            0x78: _("Response pending without final reply"),
        }.get(reply[2], _("Negative response"))
        raise DiagnosticError(f"NRC {reply[2]:02X} · {reason}")
    if not reply or reply[0] != query[0] + 0x40:
        raise DiagnosticError(_("Unexpected response service"))
    if query[0] in (0x17, 0x18):
        return _faults(request, reply[1:])
    if len(reply) < 3 or reply[1] != query[1]:
        raise DiagnosticError(_("Missing data or identifier mismatch"))
    data = reply[2:]
    if query[0] == 0x21:
        return [(f"LID {request[2:]}", hex_bytes(data))]
    if query[0] == 0x01:
        return [_sensor(request, data)]
    if request == "1A87" and len(data) == 20:
        return _identification(data)
    if request == "1A89" and len(data) == 4:
        return [(_("MUT diagnostic variant"), data.hex().upper())]
    if request in ("1A88", "1A90") and re.fullmatch(rb"[A-HJ-NPR-Z0-9]{17}", data):
        label = _("Original VIN") if request == "1A88" else _("Current VIN")
        return [(label, data.decode("ascii"))]
    raise DiagnosticError(_("Unexpected identification format"))
