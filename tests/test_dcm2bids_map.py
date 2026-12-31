import json
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'container-service/images/dcm2bids'))
from ais_bidsmap import assign_names, complete_sidecar, output_names, subject_label, upload_address  # noqa: E402

BIDSMAP = ROOT / 'container-service/bidsmap'
SITE = json.loads((BIDSMAP / 'site-bidsmap.json').read_text())
PILOT = SITE + json.loads((BIDSMAP / 'projects/DigitalBrainsPilot.json').read_text())


class MapTests(unittest.TestCase):
    def names(self, descriptions, entries=PILOT, image_types=None):
        return assign_names(descriptions, entries, image_types)[0]

    def test_site_map_alone_matches_nothing_in_pilot(self):
        self.assertEqual(self.names(['nsdmini_run01_bold_1p4mm_R3x3_esp570_TR1510', 't1_mp2rage_sag_0p7_wip_CS_UNI-DEN'], SITE), [None, None])

    def test_pilot_naming_variants(self):
        for description, expected in {
            'nsdmini_run10_bold_1p4mm_R3x3_esp570_TR1510': 'task-nsdmini_run-10_bold',
            'fLoc_run01_ep2d_bold_1p8mm_TE21_TR1000': 'task-fLoc_run-01_bold',
            'langLoc_run03_ep2d_bold_1p0mm_TE19_TR2000': 'task-langLoc_run-03_bold',
            'ep2d_bold_1p4mm_TE19_TR1000_dynaLoc_run2': 'task-dynaLoc_run-2_bold',
            'ep2d_se_1p4mm_esp570': 'dir-AP_epi',
            'ep2d_se_1p4mm_esp570_revPE': 'dir-PA_epi',
            'ep2d_se_1p0mm_matched_invPE': 'dir-PA_epi',
            't1_mp2rage_sag_0p7_wip_CS_UNI-DEN': 'T1w',
            't1_mp2rage_sag_0p7_R4_INV2': 'inv-2_MP2RAGE',
            'bold_1p4mm_R3x3_esp570_TR1510_revPE': 'task-REVPE_bold',
            'ep2d_bold_1p0mm_TE19_TR2000_invPE': 'task-REVPE_bold',
        }.items():
            self.assertEqual(self.names([description]), [expected], description)

    def test_pilot_requires_refacing(self):
        self.assertIn({'reface_structural': True}, PILOT)
        self.assertFalse(any('reface_structural' in entry for entry in SITE))

    def test_ambiguous_series_stay_unmapped(self):
        for description in ['AAhead_scout', 'ep2d_bold_1p0mm_TE19_TR2000',
                            'ep2d_bold_1p0mm_TE19_TR2000_RR', 'fLoc_run01R_ep2d_bold_1p8mm_TE21_TR1000']:
            self.assertEqual(self.names([description]), [None], description)

    def test_repeats_are_numbered_in_scan_order(self):
        self.assertEqual(self.names(['ep2d_se_1p0mm_matched', 'AAhead_scout', 'ep2d_se_1p0mm_matched', 'ep2d_se_1p0mm_matched_invPE']),
                         ['dir-AP_run-01_epi', None, 'dir-AP_run-02_epi', 'dir-PA_epi'])

    def test_image_type_separates_series_with_one_description(self):
        flash, t1 = 'BOLD_FLASH_1p0mm_matched', 't1_mp2rage_sag_0p7_wip_CS_T1_Images'
        # XNAT doubles the backslashes; the colour presentation state has no image type.
        magnitude, phase = r'ORIGINAL\\PRIMARY\\M\\NONE', r'ORIGINAL\PRIMARY\P\NONE'
        self.assertEqual(self.names([flash, flash, t1, t1], image_types=[magnitude, phase, r'DERIVED\\PRIMARY\\T1\\T1_MAP', '']),
                         ['acq-BOLDFLASH_part-mag_MEGRE', 'acq-BOLDFLASH_part-phase_MEGRE', 'T1map', None])
        self.assertEqual(self.names([flash] * 4, image_types=[magnitude, phase] * 2),
                         ['acq-BOLDFLASH_run-01_part-mag_MEGRE', 'acq-BOLDFLASH_run-01_part-phase_MEGRE',
                          'acq-BOLDFLASH_run-02_part-mag_MEGRE', 'acq-BOLDFLASH_run-02_part-phase_MEGRE'])
        self.assertEqual(self.names([flash]), [None])

    def test_repeat_number_precedes_later_entities(self):
        self.assertEqual(self.names(['t1_mp2rage_sag_0p7_R4_INV1'] * 2), ['run-01_inv-1_MP2RAGE', 'run-02_inv-1_MP2RAGE'])

    def test_echoes_are_numbered_from_the_sidecar(self):
        base = 'sub-1_acq-BOLDFLASH_run-01_part-phase_MEGRE'
        sidecars = {'%s_e%d_ph' % (base, n): {'EchoNumber': n} for n in range(1, 13)}
        names = output_names(base, list(sidecars), sidecars)
        self.assertEqual(names[base + '_e2_ph'], 'sub-1_acq-BOLDFLASH_run-01_echo-02_part-phase_MEGRE')
        self.assertEqual(names[base + '_e10_ph'], 'sub-1_acq-BOLDFLASH_run-01_echo-10_part-phase_MEGRE')
        self.assertEqual(len(set(names.values())), 12)

    def test_single_output_loses_converter_suffix(self):
        self.assertEqual(output_names('sub-1_T1w', ['sub-1_T1w_e2'], {'sub-1_T1w_e2': {'EchoNumber': 2}}), {'sub-1_T1w_e2': 'sub-1_T1w'})

    def test_unexplained_outputs_are_rejected(self):
        for images, sidecars in [([], {}), (['a', 'a_Eq'], {'a': {}}), (['a', 'aa'], {'a': {}, 'aa': {}}),
                                 (['a', 'aa'], {'a': {'EchoNumber': 1}, 'aa': {'EchoNumber': 1}})]:
            with self.assertRaises(ValueError):
                output_names('sub-1_T1w', images, sidecars)

    def test_required_sidecar_fields(self):
        sidecar = {'EchoTime': 0.02}
        self.assertTrue(complete_sidecar('sub-1_task-REVPE_run-01_bold', sidecar))
        self.assertEqual(sidecar, {'EchoTime': 0.02, 'TaskName': 'REVPE'})
        self.assertFalse(complete_sidecar('sub-1_task-REVPE_run-01_bold', sidecar))
        self.assertFalse(complete_sidecar('sub-1_T1w', {}))
        phase = {}
        complete_sidecar('sub-1_echo-01_part-phase_MEGRE', phase)
        self.assertEqual(phase, {'Units': 'arbitrary'})

    def test_later_exact_entry_overrides_earlier(self):
        entries = [{'series_description': 'x', 'bidsname': 'T1w'}, {'series_description': 'X', 'bidsname': 'T2w'}]
        self.assertEqual(self.names(['x'], entries), ['T2w'])

    def test_repeat_of_explicit_run_is_not_mislabelled(self):
        names, problems = assign_names(['fLoc_run01_ep2d_bold_1p0mm_TE19_TR2000'] * 2, PILOT)
        self.assertEqual(names, [None, None])
        self.assertIn('2 scans map to task-fLoc_run-01_bold', problems[0])

    def test_repeat_replaces_the_interrupted_run(self):
        run, repeat = 'dynaLoc_run01_ep2d_bold_1p8mm_TE21_TR1000', 'dynaLoc_run01R_ep2d_bold_1p8mm_TE21_TR1000'
        other = 'dynaLoc_run02_ep2d_bold_1p8mm_TE21_TR1000'
        for order in ([run, repeat, other], [repeat, other, run]):
            names, problems = assign_names(order, PILOT)
            self.assertEqual(dict(zip(order, names)), {run: None, repeat: 'task-dynaLoc_run-01_bold', other: 'task-dynaLoc_run-02_bold'})
            self.assertEqual(problems[order.index(run)], 'replaced by its repeat ' + repeat)
        self.assertEqual(self.names([repeat]), ['task-dynaLoc_run-01_bold'])
        self.assertEqual(self.names([run, repeat, repeat]), [None] * 3)

    def test_entry_for_one_scan(self):
        series = 'ep2d_bold_1p4mm_TE19_TR1000'
        self.assertEqual(assign_names([series] * 2, PILOT, None, 'XNAT_E00414', ['7', '10'])[0], [None, 'task-langLoc_run-1_bold'])
        self.assertEqual(assign_names([series] * 2, PILOT, None, 'XNAT_E00999', ['7', '10'])[0], [None, None])
        self.assertEqual(assign_names(['AAhead_scout'], PILOT, None, 'XNAT_E00414', ['10'])[0], [None])
        entries = [{'series_description': 'x', 'bidsname': 'T1w'}, {'series_description': 'x', 'bidsname': 'T2w', 'session': 'E', 'scan': '2'}]
        self.assertEqual(assign_names(['x', 'x'], entries, None, 'E', ['1', '2'])[0], ['T1w', 'T2w'])

    def test_exact_entries_are_literal_case_insensitive_and_win(self):
        entries = [{'series_description': 'a.c', 'bidsname': 'T2w'},
                   {'series_description': 'A.+', 'bidsname': 'T1w', 'match': 'regex'}]
        self.assertEqual(self.names(['A.C', 'abc'], entries), ['T2w', 'T1w'])

    def test_subject_label(self):
        self.assertEqual(subject_label('sub_01-a'), 'sub01a')
        with self.assertRaises(ValueError):
            subject_label('__')

    def test_upload_address_follows_only_a_redirect_to_https(self):
        class Answer:
            def __init__(self, location):
                self.headers = {'Location': location} if location else {}

        asked = []

        def address(host, location):
            return upload_address(host, lambda url: asked.append(url) or Answer(location))

        self.assertEqual(address('http://x.org', 'https://x.org/'), 'https://x.org')
        self.assertEqual(asked, ['http://x.org/'])
        for location in (None, 'http://x.org/app/template/Login.vm', 'https://other.org/', 'https://x.org.other.net/'):
            self.assertEqual(address('http://x.org', location), 'http://x.org', location)
        del asked[:]
        self.assertEqual(address('https://x.org', None), 'https://x.org')
        self.assertEqual(asked, [])

        def unreachable(url):
            raise IOError('refused')
        self.assertEqual(upload_address('http://x.org', unreachable), 'http://x.org')


if __name__ == '__main__':
    unittest.main()
