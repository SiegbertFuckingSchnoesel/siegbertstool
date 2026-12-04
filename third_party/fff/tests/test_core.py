"""Unit + integration tests: `python3 -m unittest discover tests`."""

import struct
import sys
import time
import unittest

sys.path.insert(0, ".")

from openvci.proto.isotp import (RxAssembler, decode_fc, encode_cf, encode_fc,
                                 encode_ff, encode_sf, expected_cf_count,
                                 split_send, stmin_seconds)
from openvci.proto.uds import dtc_text
from openvci.proto.obd2 import format_dtc


class TestIsoTp(unittest.TestCase):
    def test_sf(self):
        sf = encode_sf(bytes.fromhex("2EF199"))
        self.assertEqual(sf.hex().upper(), "032EF199")
        asm = RxAssembler(0x7E8)
        self.assertEqual(asm.feed(sf), bytes.fromhex("2EF199"))

    def test_ff_cf_roundtrip(self):
        payload = bytes(range(20))
        ff = encode_ff(payload)
        self.assertEqual(expected_cf_count(len(payload)), 2)
        cfs = [p for p in encode_cf(payload, 0)
               if not isinstance(p, str)]
        asm = RxAssembler(0x7E8)
        self.assertIsNone(asm.feed(ff))
        self.assertTrue(asm.needs_flow_control)
        self.assertIsNone(asm.feed(cfs[0]))
        self.assertEqual(asm.feed(cfs[1]), payload)

    def test_split_send_matches_assembler(self):
        payload = bytes(range(30))
        frames = split_send(payload)
        asm = RxAssembler(0x7E0)
        out = None
        for f in frames:
            r = asm.feed(f)
            if r is not None:
                out = r
        self.assertEqual(out, payload)

    def test_fc(self):
        fc = encode_fc(bs=8, stmin=0x05)
        self.assertEqual(fc.hex().upper(), "300805")
        self.assertEqual(decode_fc(fc), (8, 0x05))
        self.assertAlmostEqual(stmin_seconds(0x05), 0.005)
        self.assertAlmostEqual(stmin_seconds(0xF2), 0.0002)

    def test_sequence_rollover(self):
        payload = bytes(6 + 7 * 16)  # forces seq rollover 0..15
        cfs = list(encode_cf(payload, 0))
        seqs = [c[0] & 0x0F for c in cfs if isinstance(c, bytes)]
        self.assertEqual(seqs, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12,
                                13, 14, 15, 0])

    def test_cf_without_ff_raises(self):
        with self.assertRaises(ValueError):
            RxAssembler(0x7E8).feed(bytes.fromhex("21AABB"))


class TestTextFormatters(unittest.TestCase):
    def test_dtc_text_uds(self):
        # P0A80-123 layout: 2-byte DTC number + failure type byte
        self.assertEqual(dtc_text(0x0A8013), "P0A80-13")
        self.assertEqual(dtc_text(0x030100), "P0301")
        self.assertEqual(dtc_text(0x044200), "P0442")
        self.assertEqual(dtc_text(0xC40000), "U0400")  # 0xC4>>6 = 3 -> U

    def test_format_dtc_obd(self):
        self.assertEqual(format_dtc(0x03, 0x01), "P0301")
        self.assertEqual(format_dtc(0x04, 0x42), "P0442")
        self.assertEqual(format_dtc(0x01, 0x05), "P0105")
        self.assertEqual(format_dtc(0x41, 0x05), "C0105")
        self.assertEqual(format_dtc(0xC1, 0x23), "U0123")  # 0xC1>>6 = 3 -> U
        self.assertEqual(format_dtc(0x41, 0x23), "C0123")
        self.assertEqual(format_dtc(0xB2, 0x34), "B3234")
        self.assertEqual(format_dtc(0x82, 0x34), "B0234")
        self.assertEqual(format_dtc(0x40, 0x12), "C0012")  # 0x40>>6 = 1 -> C

    def test_dtc_kind_letters(self):
        self.assertEqual(dtc_text(0xC40000), "U0400")


class TestElmParsing(unittest.TestCase):
    def test_split_can_line(self):
        self.assertEqual(Elm._split_can_line("7E8 62 F1 90"),
                         (0x7E8, bytes.fromhex("62F190")))
        self.assertEqual(Elm._split_can_line("18DAF110 62 F1 90"),
                         (0x18DAF110, bytes.fromhex("62F190")))
        self.assertIsNone(Elm._split_can_line("NO DATA"))
        self.assertIsNone(Elm._split_can_line("SEARCHING..."))

    def test_clean(self):
        out = Elm._clean("ATZ\rELM327 v1.5\r>", "ATZ")
        self.assertEqual(out, "ELM327 v1.5")


# ELM reference for parser tests (no transport needed)
from openvci.backend.elm327 import Elm327 as Elm  # noqa: E402


class TestSimulatorEndToEnd(unittest.TestCase):
    """Full stack against the built-in simulator."""

    @classmethod
    def setUpClass(cls):
        from openvci.backend.simulator import start_simulator
        cls.port = 35180
        cls.srv = start_simulator("127.0.0.1", cls.port)
        from openvci.backend.elm327 import connect
        cls.elm = connect(f"sim://127.0.0.1:{cls.port}")

    def test_auto_isotp_vin(self):
        from openvci.proto.uds import UdsClient, EXTENDED_SESSION
        uds = UdsClient(self.elm, 0x7E0, 0x7E8)
        uds.session(EXTENDED_SESSION)
        vin = uds.read_vin()
        self.assertEqual(len(vin), 17)
        self.assertTrue(vin.startswith("WVW"))

    def test_manual_isotp_long_request(self):
        payload = bytes.fromhex("2EF199" + "112233445566778899AABBCCDDEE")
        resp = self.elm.request(0x7E0, [0x7E8], payload, timeout=3.0)
        self.assertEqual(resp[0x7E8], bytes.fromhex("6EF199"))

    def test_obd2_functional(self):
        from openvci.proto import obd2
        vin = obd2.read_vin(self.elm)
        self.assertTrue(vin.startswith("WVW"))
        dtcs = obd2.read_dtcs(self.elm)
        codes = [c for c, _ in dtcs]
        self.assertIn("P0301", codes)
        self.assertIn("P0442", codes)
        self.assertEqual(obd2.read_pid(self.elm, 0x0C), 1500)
        self.assertEqual(obd2.read_pid(self.elm, 0x0D), 42)

    def test_uds_dtc_roundtrip(self):
        # eigener Simulator, damit das Löschen andere Tests nicht stört
        from openvci.backend.simulator import start_simulator
        from openvci.backend.elm327 import connect
        from openvci.proto.uds import UdsClient, dtc_status_bits
        port = 35181
        start_simulator("127.0.0.1", port)
        elm = connect(f"sim://127.0.0.1:{port}")
        uds = UdsClient(elm, 0x7E0, 0x7E8)
        recs = uds.read_dtc_info()
        self.assertEqual([dtc_text(d) for d, _ in recs], ["P0301", "P0442"])
        self.assertTrue(all(dtc_status_bits(s) for _, s in recs))
        uds.clear_dtc()
        self.assertEqual(uds.read_dtc_info(), [])

    def test_security_access(self):
        from openvci.proto.uds import UdsClient, UdsNegativeResponse
        from openvci.kennfeld.manager import security_key
        uds = UdsClient(self.elm, 0x7E0, 0x7E8)
        # richtiger Demo-Schlüssel
        self.assertTrue(uds.security_access(0x01, security_key))
        # falscher Schlüssel muss abgelehnt werden (NRC 0x35 invalid key)
        with self.assertRaises(UdsNegativeResponse) as cm:
            uds.security_access(0x01, lambda seed: b"\x00\x00\x00\x00")
        self.assertEqual(cm.exception.nrc, 0x35)


class TestJ2534Server(unittest.TestCase):
    def test_full_j2534_flow(self):
        from openvci.backend.simulator import start_simulator
        from openvci.backend.elm327 import connect
        from openvci.front.j2534 import (FLOW_CONTROL_FILTER, ISO15765,
                                         J2534Client, J2534Server,
                                         ERR_SUCCESS, ERR_BUFFER_EMPTY)
        port = 35190
        start_simulator("127.0.0.1", port)
        elm = connect(f"sim://127.0.0.1:{port}")
        srv = J2534Server(elm, port=0)
        srv.start_background()

        c = J2534Client("127.0.0.1", srv.port)
        r = c.call("Open", name="test")
        self.assertEqual(r["err"], ERR_SUCCESS)
        r = c.call("Connect", protocolId=ISO15765, flags=0, baud=500000)
        chan = r["channelId"]
        r = c.call("StartMsgFilter", channelId=chan,
                   filterType=FLOW_CONTROL_FILTER,
                   maskMsg={"data": "000007FF"},
                   patternMsg={"data": "000007E8"},
                   flowControlMsg={"data": "000007E0300000"})
        self.assertEqual(r["err"], ERR_SUCCESS)
        r = c.call("WriteMsgs", channelId=chan,
                   msgs=[{"data": "000007E022F190"}])
        self.assertEqual(r["err"], ERR_SUCCESS)
        r = c.call("ReadMsgs", channelId=chan, timeoutMs=3000, numMsgs=4)
        msg = r["msgs"][0]
        data = bytes.fromhex(msg["data"])
        self.assertEqual(data[4:7], bytes.fromhex("62F190"))
        self.assertTrue(data[7:].decode("ascii", "replace").startswith("WVW"))
        # empty queue -> BUFFER_EMPTY
        r = c.call("ReadMsgs", channelId=chan, timeoutMs=1, numMsgs=1)
        self.assertEqual(r["err"], ERR_BUFFER_EMPTY)


class TestDoip(unittest.TestCase):
    def test_header_roundtrip(self):
        from openvci.front.doip import _header
        pdu = _header(0x8001, b"\x01\x02")
        self.assertEqual(pdu[:4], bytes([2, 0xFD, 0x80, 0x01]))
        self.assertEqual(struct.unpack(">I", pdu[4:8])[0], 2)
        self.assertEqual(pdu[8:], b"\x01\x02")


if __name__ == "__main__":
    unittest.main(verbosity=2)
