"""Validate device-log session isolation and IPA packaging without account data or device execution."""
from contextlib import redirect_stdout
import io
from pathlib import Path
import plistlib
import struct
import sys
from tempfile import TemporaryDirectory
import unittest
import uuid
import zipfile

sys.path.insert(0, str(Path(__file__).resolve().parent / 'device-probe'))
from make_unsigned_ipa import inject_load_command, create_ipa
from summarize_log import summarize
from verify_ipa import EXPECTED_UUID, inspect_ipa


def macho(commands, tail=b''):
    """Construct a small public arm64 Mach-O fixture with explicit load commands."""
    return struct.pack('<8I', 0xfeedfacf, 0x100000c, 0, 6, len(commands), sum(map(len, commands)), 0, 0) + b''.join(commands) + tail


def package(path, marker=b'CNTrace:9:sdk-metadata\0', sharing=True, with_log=False):
    """Write only synthetic executable bytes and a minimal public Info.plist."""
    main = macho([struct.pack('<II16s', 0x1b, 24, uuid.UUID(EXPECTED_UUID).bytes)], bytes(256))
    main = inject_load_command(main)
    probe = macho([struct.pack('<6I', 0x32, 24, 2, 0xd0000, 0, 0)], marker)
    prefix = 'Payload/Cainiao4iPhone.app/'
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr(prefix + 'Cainiao4iPhone', main)
        archive.writestr(prefix + 'Frameworks/CNTrace.dylib', probe)
        archive.writestr(prefix + 'Info.plist', plistlib.dumps({'CFBundleExecutable': 'Cainiao4iPhone', 'UIFileSharingEnabled': sharing}))
        if with_log:
            archive.writestr(prefix + 'CNTrace.log', b'public log')


class DeviceLogTests(unittest.TestCase):
    """Do not mix old sessions, partial snapshots or arbitrary raw lines into conclusions."""

    def test_latest_session_excludes_older_success_and_raw_contents(self):
        """An old match does not satisfy the new session, and malformed contents never appear in output."""
        log = '1 probe_revision 9\n1 unified_x_sign_length 102\n2 probe_revision 9\n2 target_uuid_match 1\nprivate raw fixture\n'
        result = summarize(log)
        self.assertEqual(result['unified_x_sign_lengths'], [])
        self.assertTrue(result['target_uuid_match'])
        self.assertNotIn('private raw fixture', str(result))
        self.assertEqual(result['ignored_non_numeric_lines'], 1)
        self.assertFalse(result['independent_signer_verified'])

    def test_partial_snapshot_cannot_publish_a_match(self):
        """A snapshot must close with the same sequence before its comparison is accepted."""
        log = '1 probe_revision 9\n1 snapshot_begin 1\n1 sdk_b8_matches_source 1\n'
        result = summarize(log)
        self.assertEqual(result['complete_snapshots'], 0)
        self.assertTrue(result['incomplete_snapshot_at_end'])
        self.assertEqual(result['metadata_fields']['sdk_b8']['comparison_samples'], 0)

    def test_complete_snapshot_tracks_mismatch_and_absent_comparison(self):
        """A valid mismatch stays distinct from a field that was never compared."""
        log = ('1 probe_revision 9\n1 snapshot_begin 1\n1 snapshot_stage 4\n1 sdk_b8_present 1\n'
               '1 sdk_b8_callback_matches 1\n1 sdk_b8_matches_source 0\n1 sdk_b8_length 6\n'
               '1 snapshot_end 1\n1 collection_window_complete 1\n')
        result = summarize(log)
        field = result['metadata_fields']['sdk_b8']
        self.assertTrue(field['present_seen'])
        self.assertTrue(field['source_mismatch_seen'])
        self.assertEqual(field['comparison_samples'], 1)
        self.assertEqual(result['metadata_fields']['sdk_c8']['comparison_samples'], 0)
        self.assertTrue(result['collection_window_complete'])

    def test_unknown_revision_is_rejected(self):
        """The parser requires the latest declared revision, not an earlier compatible session."""
        with self.assertRaisesRegex(ValueError, 'revision 9'):
            summarize('1 probe_revision 9\n2 probe_revision 10\n')


class DevicePackageTests(unittest.TestCase):
    """Verify load references, schema marker and file sharing using small synthetic archives."""

    def test_expected_probe_passes_structure_checks(self):
        """The current public fixture passes without claiming code signing or device startup."""
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'public.ipa'
            package(path)
            output = io.StringIO()
            with redirect_stdout(output):
                inspect_ipa(str(path))
            self.assertIn('Probe revision: 9', output.getvalue())
            self.assertIn('not verified by this tool', output.getvalue())

    def test_wrong_marker_disabled_export_and_bundled_log_are_rejected(self):
        """Old probes, unavailable export and accidental device-log inclusion cannot pass packaging."""
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'public.ipa'
            for options, reason in [({'marker': b'old public build'}, 'expected metadata'),
                                    ({'sharing': False}, 'file sharing'),
                                    ({'with_log': True}, 'device log')]:
                with self.subTest(options=options):
                    package(path, **options)
                    with self.assertRaisesRegex(ValueError, reason):
                        inspect_ipa(str(path))

    def test_reinjection_and_changed_source_are_rejected(self):
        """A pre-injected image cannot be injected again, and a changed source fails the digest guard."""
        main = macho([struct.pack('<II16s', 0x1b, 24, uuid.UUID(EXPECTED_UUID).bytes)], bytes(256))
        with self.assertRaisesRegex(ValueError, 'already injected'):
            inject_load_command(inject_load_command(main))
        with TemporaryDirectory() as directory:
            path, dylib, output = (Path(directory) / name for name in ('public.ipa', 'public.dylib', 'out.ipa'))
            dylib.write_bytes(b'public')
            prefix = 'Payload/Cainiao4iPhone.app/'
            with zipfile.ZipFile(path, 'w') as archive:
                archive.writestr(prefix + 'Info.plist', plistlib.dumps({'CFBundleExecutable': 'Cainiao4iPhone'}))
                archive.writestr(prefix + 'Cainiao4iPhone', main)
            with self.assertRaisesRegex(ValueError, 'verified fixed sample'):
                create_ipa(path, dylib, output)
            self.assertFalse(output.exists())


if __name__ == '__main__':
    unittest.main()
