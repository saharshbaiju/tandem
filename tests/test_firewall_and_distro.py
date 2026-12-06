"""Tests for the firewall check and distro detection in core.py.

The firewalld check must never make polkit ask for a password (issue #14:
openSUSE asks for the admin password on every firewalld query, and the TUI
checks at start and every few seconds in the live view). It queries
firewalld only when pkcheck says that needs no password, and otherwise
reads the saved zone files.
"""

import support  # noqa: F401  (must come first: sys.path + scratch HOME)

import os
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import core

PORT = 5000


def completed(stdout="", returncode=0):
    return subprocess.CompletedProcess([], returncode, stdout=stdout, stderr="")


class FirewalldTest(unittest.TestCase):
    def check(self, *, allowed, list_ports=None, zone_allows=False):
        """Run _firewalld_check with polkit answering `allowed` and
        firewall-cmd printing `list_ports`; returns (result, argv run)."""
        calls = []

        def run(argv, **kwargs):
            calls.append(argv)
            return completed(list_ports or "")

        with mock.patch.object(core, "polkit_allows_silently",
                               return_value=allowed), \
                mock.patch.object(core.subprocess, "run", side_effect=run), \
                mock.patch.object(core, "_firewalld_zone_allows",
                                  return_value=zone_allows):
            return core._firewalld_check(PORT), calls

    def test_never_runs_firewall_cmd_when_polkit_would_ask_for_a_password(self):
        result, calls = self.check(allowed=False)
        self.assertEqual(calls, [])
        self.assertEqual(result["name"], "firewalld")
        self.assertIsNone(result["blocked"])          # "may block"
        self.assertEqual(result["fix"][:2], ["sudo", "sh"])

    def test_saved_zone_with_the_port_counts_as_open(self):
        result, calls = self.check(allowed=False, zone_allows=True)
        self.assertEqual(calls, [])
        self.assertIsNone(result)

    def test_asks_firewalld_when_polkit_allows_it_silently(self):
        result, calls = self.check(allowed=True, list_ports="22/tcp 5353/udp")
        self.assertEqual(calls, [["firewall-cmd", "--list-ports"]])
        self.assertTrue(result["blocked"])

    def test_port_range_opened_by_fedora_workstation(self):
        result, _ = self.check(allowed=True, list_ports="1025-65535/tcp")
        self.assertIsNone(result)

    def test_firewall_check_skips_firewalld_when_it_is_not_running(self):
        with mock.patch.object(core.shutil, "which", return_value="/usr/bin/x"), \
                mock.patch.object(core, "_active", return_value=False), \
                mock.patch.object(core, "_read", return_value=None), \
                mock.patch.object(core, "_firewalld_check") as firewalld:
            self.assertIsNone(core.firewall_check(PORT))
        firewalld.assert_not_called()


class PolkitTest(unittest.TestCase):
    def test_pkcheck_runs_without_user_interaction(self):
        with mock.patch.object(core.shutil, "which", return_value="/usr/bin/pkcheck"), \
                mock.patch.object(core.subprocess, "run",
                                  return_value=completed()) as run:
            self.assertTrue(core.polkit_allows_silently("a.b.c"))
        argv = run.call_args.args[0]
        self.assertEqual(argv[:3], ["pkcheck", "--action-id", "a.b.c"])
        self.assertNotIn("--allow-user-interaction", argv)
        self.assertNotIn("-u", argv)

    def test_needing_a_password_means_no(self):
        with mock.patch.object(core.shutil, "which", return_value="/usr/bin/pkcheck"), \
                mock.patch.object(core.subprocess, "run",
                                  return_value=completed(returncode=2)):
            self.assertFalse(core.polkit_allows_silently("a.b.c"))

    def test_without_pkcheck_means_no(self):
        with mock.patch.object(core.shutil, "which", return_value=None):
            self.assertFalse(core.polkit_allows_silently("a.b.c"))


class FirewalldZoneFilesTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="tandem-firewalld-")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.etc = os.path.join(self.root, "etc")
        self.usr = os.path.join(self.root, "usr")
        for d in (self.etc, self.usr):
            os.makedirs(os.path.join(d, "zones"))

    def write(self, base, name, text):
        with open(os.path.join(base, name), "w") as f:
            f.write(text)

    def allows(self):
        return core._firewalld_zone_allows(PORT, (self.etc, self.usr))

    def test_vendor_public_zone_without_the_port(self):
        self.write(self.usr, "zones/public.xml",
                   '<zone><service name="ssh"/></zone>')
        self.assertFalse(self.allows())

    def test_port_saved_in_the_default_zone(self):
        self.write(self.etc, "firewalld.conf", "DefaultZone=home\n")
        self.write(self.etc, "zones/home.xml",
                   '<zone><port protocol="tcp" port="5000"/></zone>')
        self.assertTrue(self.allows())

    def test_port_range_with_attributes_the_other_way_round(self):
        self.write(self.usr, "zones/public.xml",
                   '<zone><port port="1025-65535" protocol="tcp"/></zone>')
        self.assertTrue(self.allows())

    def test_udp_port_does_not_count(self):
        self.write(self.usr, "zones/public.xml",
                   '<zone><port protocol="udp" port="5000"/></zone>')
        self.assertFalse(self.allows())

    def test_trusted_zone_accepts_everything(self):
        self.write(self.etc, "firewalld.conf", "DefaultZone=trusted\n")
        self.write(self.usr, "zones/trusted.xml", '<zone target="ACCEPT"/>')
        self.assertTrue(self.allows())

    def test_etc_zone_overrides_the_vendor_one(self):
        self.write(self.usr, "zones/public.xml",
                   '<zone><port protocol="tcp" port="5000"/></zone>')
        self.write(self.etc, "zones/public.xml", "<zone/>")
        self.assertFalse(self.allows())


class DistroTest(unittest.TestCase):
    def distro(self, os_release):
        with mock.patch("builtins.open", mock.mock_open(read_data=os_release)):
            return core.distro()

    def test_opensuse_variants(self):
        for text in ('ID="opensuse-tumbleweed"\nID_LIKE="opensuse suse"\n',
                     'ID="opensuse-leap"\nID_LIKE="suse opensuse"\n',
                     'ID="opensuse-slowroll"\nID_LIKE="opensuse suse"\n',
                     'ID="sles"\nID_LIKE="suse"\n'):
            with self.subTest(text=text):
                self.assertEqual(self.distro(text), "opensuse")

    def test_others_unchanged(self):
        self.assertEqual(self.distro('ID=arch\n'), "arch")
        self.assertEqual(self.distro('ID=fedora\n'), "fedora")
        self.assertEqual(self.distro('ID=ubuntu\nID_LIKE=debian\n'), "debian")
        self.assertEqual(self.distro('ID=void\n'), "unknown")

    def test_opensuse_installs_with_zypper(self):
        with mock.patch.object(core, "distro", return_value="opensuse"):
            self.assertEqual(core.install_command(["gstreamer-utils"]),
                             ["sudo", "zypper", "install", "-y",
                              "gstreamer-utils"])

    def test_every_row_has_an_opensuse_package_where_fedora_has_one(self):
        rows = [row for rows in core.DEPS.values() for row in rows]
        rows += list(core._NVIDIA_ZERO_COPY) + [core._GST_SOFTWARE_ENCODER_ROW]
        for label, _check, packages, _req, _purpose in rows:
            if "fedora" in packages:
                with self.subTest(label=label):
                    self.assertIn("opensuse", packages)

    def test_opensuse_kde_names(self):
        with mock.patch.object(core, "distro", return_value="opensuse"):
            names = {row[0]: row[1] for row in core.check_dependencies("kde")}
        self.assertEqual(names["kscreen-doctor"], "libkscreen6-plugin")
        self.assertEqual(names["gst-launch-1.0"], "gstreamer-utils")
        self.assertEqual(names["H.264 encoder"], "gstreamer-plugins-bad")
        self.assertEqual(names["CPU encoder (fallback)"], "gstreamer-plugins-bad")


if __name__ == "__main__":
    unittest.main()
