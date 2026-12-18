import pytest

from ddt4all.core.mitsubishi import colt
from ddt4all.core.mitsubishi.transport import Link, session, unpack
from ddt4all.core.elm.elm import ELM


def test_standard_example():
    # DCX/MMC 2.2, table 3.6.6-1
    rows = colt.decode(colt.DTC, bytes.fromhex("58 03 0130 20 0120 E0 C101 60"))
    assert [name for name, value in rows] == ["P0130", "P0120", "U0101"]
    assert "[0x20]" in rows[0][1]
    assert "[0xE0]" in rows[1][1]
    assert rows[2][1].endswith("[0x60]")
    assert colt.decode(colt.DTC, b"\x58\x00")[0][0] == "DTC"
    assert colt.decode(colt.HEX_DTC, bytes.fromhex("5801270020"))[0][0] == "0x2700"


def test_identification():
    part = b"51873302AB"
    data = bytes.fromhex("5A8704640102FF0405020300") + part
    assert [v for k, v in colt.decode("1A87", data)] == [
        part.decode(),
        "04.05",
        "02.03.00",
        "04 64",
        "01 02",
    ]
    assert colt.decode("1A89", bytes.fromhex("5A89001234FF"))[0][1] == "001234FF"
    vin = b"TESTZ300000000001"
    for req in ("1A88", "1A90"):
        assert (
            colt.decode(req, bytes([0x5A, int(req[2:], 16)]) + vin)[0][1]
            == vin.decode()
        )


@pytest.mark.parametrize(
    "name,raw",
    [("U1109", "D109"), ("P1710", "1710"), ("B1709", "9709"), ("C1522", "5522")],
)
def test_detail(name, raw):
    query = colt.dtc_request(name)
    assert query == "17" + raw
    rows = colt.decode(query, bytes.fromhex("5701" + raw + "50010203"))
    assert rows[0][0] == name
    assert rows[1][1] == "01 02 03"


@pytest.mark.parametrize(
    "req,raw",
    [
        (colt.DTC, "58"),
        (colt.DTC, "58012010"),
        (colt.DTC, "580000"),
        (colt.DTC, "7F1878"),
        ("171710", "5701170060"),
        ("171710", "5702"),
        ("1A87", "5A8701"),
        ("1A90", "5A900000"),
        ("1A89", "5A87001234FF"),
        ("2102", "6101FF"),
        ("2101", "6101"),
        ("2101", "7F2131"),
        ("010C", "410CFF"),
        ("0105", "41050001"),
        ("2101", "7F1A31"),
        ("2101", ""),
        ("2101", "4101FF"),
    ],
)
def test_not_a_positive_reply(req, raw):
    with pytest.raises(colt.DiagnosticError):
        colt.decode(req, bytes.fromhex(raw))


def test_measurements():
    assert colt.decode("010C", bytes.fromhex("410C0FA0"))[0][1] == "1000 rpm"
    assert colt.decode("0105", bytes.fromhex("410500"))[0][1] == "-40 °C"
    assert colt.decode("2101", bytes.fromhex("610101FF")) == [("LID 01", "01 FF")]


@pytest.mark.parametrize(
    "req",
    [
        "1101",
        "14FF00",
        "1003",
        "2E0000",
        "2101\r14FF00",
        "210",
        "21AF00",
        "ATZ",
        "170000",
        "17FF00",
        "174000",
        "178000",
        "17C000",
        "1801FF00",
    ],
)
def test_only_read_services(req):
    with pytest.raises(colt.DiagnosticError):
        colt.validate(req)


def test_can_multiframe_pending_echo_and_padding():
    raw = """18 00 FF 00
7E8 03 7F 18 78 AA AA AA AA
7E8 10 0B 58 03 01 30 20 01
7E8 21 20 E0 C1 01 60 FF FF
>"""
    assert unpack(Link(), colt.DTC, raw) == bytes.fromhex("58030130200120E0C10160")


def test_can_sequence_wrap():
    pdu = b"\x61\x01" + bytes(range(150))
    lines = [f"7E810{len(pdu):02X}" + pdu[:6].hex()]
    for n, pos in enumerate(range(6, len(pdu), 7), 1):
        lines.append(f"7E82{n % 16:X}" + pdu[pos : pos + 7].hex())
    assert unpack(Link(), "2101", "\r".join(lines)) == pdu


@pytest.mark.parametrize(
    "reply",
    [
        "NO DATA",
        ">",
        "7E9025800",
        "7E8025800\nTIMEOUT",
        "7E8035800",
        "7E8025800\n7E8025800",
        "7E810085802171060D1",
        "7E810085802171060D1\n7E8220920",
        "7E810085802171060D1\n7E82109",
        "7E8037F2178\n7E8025800",
        "7E8025800\nBUFFER FULL",
        "7E8215800",
    ],
)
def test_corrupt_or_unrelated_can(reply):
    with pytest.raises((colt.DiagnosticError, OSError)):
        unpack(Link(), colt.DTC, reply)


@pytest.mark.parametrize("frame", ["82F1105800DB", "80F110025800DB"])
def test_k_line(frame):
    assert unpack(Link(4), colt.DTC, frame) == bytes.fromhex("5800")


@pytest.mark.parametrize(
    "frame",
    [
        "82F110580000",
        "82F1115800DC",
        "83F1105800DC",
        "82F2105800DC",
        "5800",
        "82F1105800DB\n?",
    ],
)
def test_k_line_reject(frame):
    with pytest.raises((colt.DiagnosticError, OSError)):
        unpack(Link(5), colt.DTC, frame)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"tx": 0x7DF},
        {"tx": 0x800},
        {"rx": 0x7E0},
        {"protocol": 3},
        {"protocol": 5, "target": 0xF1},
        {"protocol": 4, "target": 0x101},
    ],
)
def test_invalid_link(kwargs):
    with pytest.raises(colt.DiagnosticError):
        Link(**kwargs)


class Adapter(ELM):
    """Run DDT4All's actual cmd/send_cmd dispatch without opening a port."""

    def __init__(self, replies):
        self.port = None
        self.commands = []
        self.replies = replies
        self.currentprotocol = "can"
        self.startSession = "10C0"
        self.rsp_cache = {colt.DTC: "5800"}

    def send_raw(self, command):
        self.commands.append(command)
        return command + "\r" + self.replies.get(command, "OK") + "\r>"

    def __del__(self):
        pass


@pytest.mark.parametrize("protocol", [4, 5, 6])
def test_real_elm_dispatch(protocol):
    adapter = Adapter(
        {
            "ATFI": "BUS INIT: OK",
            "ATSI": "BUS INIT: ...OK",
            colt.DTC: "7E8025800" if protocol == 6 else "82F1105800DB",
        }
    )
    with session(adapter, Link(protocol), lambda line: None) as read:
        assert read(colt.DTC) == b"\x58\x00"
        with pytest.raises(colt.DiagnosticError):
            read("14FF00")
    commands = adapter.commands
    assert [c for c in commands if not c.startswith("AT")] == [colt.DTC]
    assert commands[-2:] == ["ATPC", "ATD"]
    assert not adapter.rsp_cache and not adapter.currentprotocol
    if protocol == 6:
        assert {"ATSH7E0", "ATCRA7E8", "ATCAF1", "ATFCSH7E0", "ATTP6"} <= set(commands)
    else:
        assert "ATSH8110F1" in commands
        assert ("ATFI" in commands) == (protocol == 5)
        assert ("ATIIA10" in commands) == (protocol == 4)


@pytest.mark.parametrize("command,link", [("ATCRA7E8", Link()), ("ATFI", Link(5))])
def test_failed_setup_never_transmits_request(command, link):
    adapter = Adapter({command: "?"})
    with pytest.raises(colt.DiagnosticError):
        with session(adapter, link, lambda line: None):
            pytest.fail("unconfigured")
    assert all(c.startswith("AT") for c in adapter.commands)
    assert adapter.commands[-2:] == ["ATPC", "ATD"]
