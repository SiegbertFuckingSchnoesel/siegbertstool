"""Kennfeld-Frisierer-Tests: Codec, Advisor, Detector, UDS-Loop über Sim."""

import sys
import unittest

sys.path.insert(0, ".")

from openvci.kennfeld.advisor import Advisor, Analyzer
from openvci.kennfeld.detect import find_axes, find_maps, scan_dump
from openvci.kennfeld.manager import DID_CHECKSUM, KennfeldManager, security_key
from openvci.kennfeld.maps import PLAUSIBILITY, Kennfeld, clamp_z


def make_zundwinkel():
    x = [800, 1200, 1600, 2000, 2400, 2800, 3200, 3600, 4000, 4400,
         4800, 6400]
    y = [10, 20, 30, 40, 50, 60, 70, 80]
    # ganzzahlig: u16-Codec verlustfrei
    z = [[max(6, 42 - 2 * i - 3 * j) for i in range(len(x))]
         for j in range(len(y))]
    return Kennfeld(name="Zündwinkel", did=0xF201, type="ignition_advance",
                    unit="°KW", x_label="Drehzahl", x_unit="rpm",
                    y_label="Last", y_unit="%", x_axis=x, y_axis=y, z=z)


class TestKennfeldCodec(unittest.TestCase):
    def test_roundtrip_2d(self):
        kf = make_zundwinkel()
        data = kf.to_bytes()
        self.assertEqual(data[0], 0x01)
        kf2 = Kennfeld.from_bytes(0xF201, "Zündwinkel", data)
        self.assertEqual(kf2.x_axis, kf.x_axis)
        self.assertEqual(kf2.y_axis, kf.y_axis)
        self.assertEqual(kf2.z, kf.z)
        self.assertTrue(kf2.is_2d)

    def test_roundtrip_1d(self):
        kf = Kennfeld(name="IQ", did=0xF203, x_axis=[800, 2000, 3000],
                      z=[[5, 42, 60]])
        data = kf.to_bytes()
        kf2 = Kennfeld.from_bytes(0xF203, "IQ", data)
        self.assertEqual(kf2.y_axis, [])
        self.assertEqual(kf2.z, kf.z)

    def test_clamp(self):
        self.assertEqual(clamp_z("ignition_advance", 999), 60)
        self.assertEqual(clamp_z("boost_target", -5), 0)


class TestAdvisor(unittest.TestCase):
    def test_metrics_plausible(self):
        m = Analyzer().metrics(make_zundwinkel())
        self.assertTrue(m["plausibel"])
        self.assertGreater(m["glattheit"], 0.5)
        self.assertGreater(m["punkte"], 50)

    def test_smooth_reduces_noise(self):
        kf = make_zundwinkel()
        kf.z[0][3] += 15  # Störspike
        frisur = Advisor().suggest(kf, "smooth")
        self.assertGreater(frisur.changed_cells, 0)
        # Spike muss deutlich geglättet worden sein
        self.assertLess(frisur.kf.z[0][3], kf.z[0][3])
        self.assertGreater(frisur.kf.z[0][3], kf.z[0][3] - 15)

    def test_power_respects_cap(self):
        kf = make_zundwinkel()
        frisur = Advisor().suggest(kf, "power", strength=1.0)
        lo, hi = PLAUSIBILITY["ignition_advance"]
        self.assertTrue(all(lo <= v <= hi for row in frisur.kf.z for v in row))
        # untere Lastzeilen unangetastet
        self.assertEqual(frisur.kf.z[0], kf.z[0])
        # obere angehoben
        self.assertGreater(frisur.kf.z[-1][0], kf.z[-1][0])

    def test_risk_rating(self):
        frisur = Advisor().suggest(make_zundwinkel(), "power", 1.0)
        self.assertGreaterEqual(frisur.risiko_pct, 40)


class TestDetector(unittest.TestCase):
    def test_finds_rpm_axis(self):
        dump = bytes()
        dump += b"\x00" * 12
        for v in [800, 1200, 1600, 2000, 2400, 2800, 3200]:
            dump += v.to_bytes(2, "big")
        dump += b"\x00" * 8
        axes = find_axes(dump)
        kinds = [a.kind for a in axes]
        self.assertIn("rpm", kinds)
        text = scan_dump(dump)
        self.assertIn("Achs", text)

    def test_finds_map_block(self):
        axis = b"".join(v.to_bytes(2, "big")
                        for v in [1000, 1500, 2000, 2500, 3000, 3500])
        block = b"".join(int(100 + 10 * i).to_bytes(2, "big")
                         for i in range(36))  # 6x6 sanft steigend
        dump = b"\xff" * 4 + axis + b"\x00" * 4 + block
        maps = find_maps(dump)
        self.assertTrue(maps, "kein Kartenkandidat gefunden")
        self.assertEqual(maps[0].nx, 6)


class TestKennfeldUdsLoop(unittest.TestCase):
    """Vollständiger Frisier-Loop gegen die Simulator-ECU."""

    @classmethod
    def setUpClass(cls):
        from openvci.backend.simulator import start_simulator
        from openvci.backend.elm327 import connect
        from openvci.proto.uds import UdsClient
        cls.port = 35195
        start_simulator("127.0.0.1", cls.port)
        elm = connect(f"sim://127.0.0.1:{cls.port}")
        cls.uds = UdsClient(elm, 0x7E0, 0x7E8)
        cls.mgr = KennfeldManager(cls.uds)

    def test_index_and_read(self):
        maps = self.mgr.list_maps()
        self.assertIn(0xF201, maps)
        self.assertIn(0xF204, maps)
        kf = self.mgr.read(0xF201)
        self.assertEqual(kf.name, "Zündwinkel")
        self.assertEqual(len(kf.x_axis), 12)
        self.assertEqual(len(kf.y_axis), 8)
        lo, hi = PLAUSIBILITY["ignition_advance"]
        self.assertTrue(all(lo <= v <= hi for row in kf.z for v in row))

    def test_write_requires_security(self):
        from openvci.proto.uds import UdsClient, UdsNegativeResponse
        from openvci.backend.simulator import start_simulator
        from openvci.backend.elm327 import connect as _connect
        # eigener Simulator: frisches, verriegeltes Steuergerät
        port = 35196
        start_simulator("127.0.0.1", port)
        uds = UdsClient(_connect(f"sim://127.0.0.1:{port}"), 0x7E0, 0x7E8)
        mgr = KennfeldManager(uds)
        kf = mgr.read(0xF203)
        kf.z[0][0] += 1
        # ohne unlock: NRC 0x33 (Security) oder 0x7F (Session)
        with self.assertRaises(UdsNegativeResponse) as cm:
            uds.write_did(kf.did, kf.to_bytes())
        self.assertIn(cm.exception.nrc, (0x33, 0x7F))

    def test_full_loop_with_checksum(self):
        from openvci.proto.uds import EXTENDED_SESSION
        kf = self.mgr.read(0xF202)
        crc_before = self.mgr.checksum()
        # UDS-Konvention: Extended Session vor SecurityAccess vor 0x2E
        self.uds.session(EXTENDED_SESSION)
        self.assertTrue(self.uds.security_access(0x01, security_key))
        tuned = kf.copy().scale(1.03, only_where=lambda x, y, v: y >= 60)
        self.uds.write_did(tuned.did, tuned.to_bytes())
        verify = self.mgr.read(0xF202)
        # byteweise: u16-Rundung wäre als Float-Diff scheinbar "falsch"
        self.assertEqual(verify.to_bytes(), tuned.to_bytes())
        self.assertNotEqual(self.mgr.checksum(), crc_before)

    def test_security_key_algorithm(self):
        self.assertEqual(security_key(b"\xAA\xBB\xCC"),
                         bytes([((0xAA ^ 0x5A) + 3) & 0xFF,
                                ((0xBB ^ 0x5A) + 3) & 0xFF,
                                ((0xCC ^ 0x5A) + 3) & 0xFF]))


class TestAutoTune(unittest.TestCase):
    """AutoTune: ausgewogenes Profil über alle Kennfelder."""

    @classmethod
    def setUpClass(cls):
        from openvci.backend.simulator import start_simulator
        from openvci.backend.elm327 import connect
        from openvci.proto.uds import UdsClient
        cls.port = 35197
        start_simulator("127.0.0.1", cls.port)
        cls.uds = UdsClient(connect(f"sim://127.0.0.1:{cls.port}"), 0x7E0, 0x7E8)
        cls.mgr = KennfeldManager(cls.uds)

    def _autotune(self, profile="balanced"):
        from openvci.kennfeld.autotune import autotune
        return autotune(self.mgr.all_maps(), profile=profile)

    def test_protection_map_untouched(self):
        r = self._autotune()
        torque = [m for m in r.maps if m.typ == "torque_limit"]
        self.assertTrue(torque)
        self.assertEqual(torque[0].changed_cells, 0)
        self.assertEqual(torque[0].tuned.to_bytes(),
                         torque[0].original.to_bytes())

    def test_partload_advance_highload_untouched(self):
        r = self._autotune()
        ign = [m for m in r.maps if m.typ == "ignition_advance"][0]
        ymax = max(ign.original.y_axis)
        part = [i for i, y in enumerate(ign.original.y_axis) if y <= ymax * 0.6]
        full = [i for i, y in enumerate(ign.original.y_axis) if y > ymax * 0.6]
        for iy in part:
            self.assertGreaterEqual(ign.tuned.z[iy][0], ign.original.z[iy][0])
        for iy in full:
            self.assertEqual(ign.tuned.z[iy], ign.original.z[iy])

    def test_boost_cap_and_band(self):
        from openvci.kennfeld.autotune import CAPS
        r = self._autotune()
        boost = [m for m in r.maps if m.typ == "boost_target"][0]
        worst = 0.0
        x_lo = boost.original.x_axis[0] + 0.35 * (boost.original.x_axis[-1]
                                                  - boost.original.x_axis[0])
        ymax = max(boost.original.y_axis)
        for iy, y in enumerate(boost.original.y_axis):
            for ix, x in enumerate(boost.original.x_axis):
                o = boost.original.z[iy][ix]
                t = boost.tuned.z[iy][ix]
                if x >= x_lo and y >= ymax * 0.5 and o > 0:
                    worst = max(worst, (t - o) / o * 100)
                elif abs(t - o) > 1e-9:
                    self.fail("Ladedruck außerhalb des Bands verändert: "
                              f"x={x} y={y}")
        self.assertLessEqual(worst, CAPS["boost_target"] + 1e-6)
        self.assertGreater(worst, 0)

    def test_risk_budget_respected(self):
        from openvci.kennfeld.autotune import RISK_BUDGET
        r = self._autotune()
        self.assertLessEqual(r.risk_pct, RISK_BUDGET)

    def test_profiles_shift_priorities(self):
        eco = self._autotune("eco")
        power = self._autotune("power")
        # Risiko-Aversion: Öko geht nie (deutlich) größeres Risiko ein
        self.assertLessEqual(eco.risk_pct, power.risk_pct + 0.5)
        # und das Power-Profil liefert mindestens den Leistung-Index von Öko
        self.assertGreaterEqual(power.power_pct, eco.power_pct - 0.3)

    def test_write_all_verified(self):
        r = self._autotune()
        tuned = [m.tuned for m in r.maps if m.changed_cells > 0]
        oks = self.mgr.write_all(tuned)
        self.assertTrue(all(oks))
        for m in r.maps:
            verify = self.mgr.read(m.did)
            self.assertEqual(verify.to_bytes(), m.tuned.to_bytes())


if __name__ == "__main__":
    unittest.main(verbosity=2)
