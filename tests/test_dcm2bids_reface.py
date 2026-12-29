"""Needs nibabel and numpy, so it also runs inside the converter image (Python 2.7):

docker run --rm -v "$PWD:/repo:ro" -w /repo -e PYTHONDONTWRITEBYTECODE=1 --entrypoint python \
    xnat/dcm2bids-session:<tag> tests/test_dcm2bids_reface.py
"""
import gzip
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, 'container-service', 'images', 'dcm2bids'))
try:
    import nibabel as nib
    import numpy as np
    import ais_reface
except ImportError:
    nib = None

SHAPE = (12, 14, 10)


@unittest.skipIf(nib is None, 'nibabel and numpy are not installed')
class RefaceTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.dir)
        self.affine = np.array([[0.7, 0.05, 0, -4], [-0.05, 0.7, 0, -5], [0, 0, 0.7, -3], [0, 0, 0, 1.0]])
        # Front of the head: face to replace, air in front of it to empty.
        self.shell = np.zeros(SHAPE, np.float32)
        self.shell[:, 8:11, :5] = 120.0
        self.shell[:, 11:, :] = -1.0
        self.t1 = np.random.RandomState(1).randint(100, 900, SHAPE).astype(np.int16)
        self.face = self.make_face()

    def make_face(self, frame='1.2', time=100.0):
        return ais_reface.Face(self.shell, np.full(SHAPE, 250.0), self.t1, self.affine, frame, time)

    def save(self, name, data, affine=None, slope=None, intercept=0):
        image = nib.Nifti1Image(data, self.affine if affine is None else affine)
        path = os.path.join(self.dir, name + '.nii.gz')
        nib.save(image, path)
        if slope:
            content = bytearray(gzip.open(path).read())
            content[112:120] = np.array([slope, intercept], '<f4').tobytes()
            with gzip.open(path, 'wb') as handle:
                handle.write(bytes(content))
        return path

    @staticmethod
    def content(path):
        with gzip.open(path) as handle:
            raw = handle.read()
        return raw[:352], np.frombuffer(raw[352:], '<i2').reshape(SHAPE, order='F')

    def test_only_the_face_region_changes(self):
        for slope in (None, 0.5):
            path = self.save('t1', self.t1, slope=slope)
            header, before = self.content(path)
            count = ais_reface.replace_face(path, self.face)
            new_header, after = self.content(path)
            self.assertEqual(header, new_header)
            self.assertTrue((after[self.shell == 0] == before[self.shell == 0]).all())
            self.assertTrue((after[self.shell < 0] == 0).all())
            self.assertEqual(len(np.unique(after[self.shell > 0])), 1)
            # Scaled to this image's own intensity, whatever its storage scale.
            self.assertAlmostEqual(after[self.shell > 0][0], before[self.shell > 0].mean() * 250.0 / self.t1[self.shell > 0].mean(), delta=1)
            self.assertEqual(count, int((self.shell != 0).sum()))

    def test_other_grid_is_mapped_through_scanner_coordinates(self):
        coarse = self.affine.dot(np.diag([2, 2, 2, 1.0]))
        path = self.save('flash', np.full((9, 7, 5), 300, np.int16), coarse)
        ais_reface.replace_face(path, self.face)
        data = np.asarray(nib.load(path).dataobj)
        self.assertTrue((data[:6, 6] == 0).all())        # j=6 is T1w j=12: air
        self.assertTrue((data[:6, 5, :3] != 300).all())  # T1w j=10, k<5: face
        self.assertTrue((data[:6, :4] == 300).all())     # head
        self.assertTrue((data[6:, 5:7, :3] == 0).all())  # beyond the T1w, next to face or air
        self.assertTrue((data[6:, :4] == 300).all())     # beyond the T1w, next to the head

    def test_phase_is_emptied(self):
        # Siemens phase is stored as 0..4095 with slope 2 and intercept -4096.
        path = self.save('phase', np.full(SHAPE, 100, np.int16), slope=2, intercept=-4096)
        ais_reface.replace_face(path, self.face, phase=True)
        data = np.asarray(nib.load(path).dataobj)
        self.assertTrue((data[self.shell != 0] == 0).all())
        self.assertTrue((data[self.shell == 0] == -3896).all())

    def test_artificial_face_respects_the_intercept(self):
        path = self.save('t2', self.t1, slope=0.5, intercept=-20)
        before = np.asarray(nib.load(path).dataobj)[self.shell > 0]
        ais_reface.replace_face(path, self.face)
        data = np.asarray(nib.load(path).dataobj)
        self.assertAlmostEqual(data[self.shell > 0].mean(), before.mean() * 250.0 / self.t1[self.shell > 0].mean(), delta=0.5)
        self.assertTrue((data[self.shell < 0] == 0).all())

    def test_time_series_is_refused(self):
        with self.assertRaises(ValueError):
            ais_reface.replace_face(self.save('4d', np.zeros(SHAPE + (2,), np.int16)), self.face)

    def test_policy(self):
        self.assertFalse(ais_reface.refacing_required([{'series_description': 'x', 'bidsname': 'T1w'}]))
        self.assertTrue(ais_reface.refacing_required([{'series_description': 'x', 'bidsname': 'T1w'}, {'reface_structural': True}]))
        for name in ('T1w', 'inv-1_MP2RAGE', 'T1map', 'acq-BOLDFLASH_part-mag_MEGRE', 'T2w', 'magnitude1', 'somethingNew'):
            self.assertTrue(ais_reface.is_structural(name), name)
        for name in ('task-REVPE_run-01_bold', 'dir-AP_epi', 'task-x_sbref', 'dwi'):
            self.assertFalse(ais_reface.is_structural(name), name)

    def test_scan_without_matching_t1w_is_refused_untouched(self):
        path = self.save('sub-1_T1map', self.t1)
        with open(path, 'rb') as handle:
            before = handle.read()
        for frame, faces in (('1.2', []), ('9.9', [self.face]), ('', [self.face])):
            sidecar = {}
            with self.assertRaises(ValueError):
                ais_reface.reface_scan('sub-1_T1map', {'a': path}, {'a': sidecar}, frame, faces)
            self.assertFalse(ais_reface.is_refaced(sidecar))
        with open(path, 'rb') as handle:
            self.assertEqual(handle.read(), before)

    def test_all_echoes_are_refaced_with_the_nearest_t1w(self):
        self.shell[:] = -1.0
        self.shell[0, 0, 0] = 1.0
        wrong = self.make_face(time=9000.0)
        images = {'sub-1_part-phase_MEGRE_e%d_ph' % n: self.save('e%d' % n, np.full(SHAPE, 7, np.int16)) for n in (1, 2)}
        sidecars = {stem: {'AcquisitionTime': '00:02:00.5', 'DeidentificationMethod': ['edge']} for stem in images}
        ais_reface.reface_scan('sub-1_part-phase_MEGRE', images, sidecars, '1.2', [wrong, self.face])
        for stem, path in images.items():
            self.assertTrue((np.asarray(nib.load(path).dataobj)[:, :8] == 7).all())
            self.assertEqual(sidecars[stem]['DeidentificationMethod'], ['edge', ais_reface.METHOD])
            self.assertTrue(ais_reface.is_refaced(sidecars[stem]))

    def test_positioning_of_siemens_images(self):
        def frame(kind, time):
            return '1.3.12.2.1107.5.2.99.12345.%d.%s.0.0.0' % (kind, time)
        first, second = '20260102030405678', '20260102040506789'
        face = self.make_face(frame(2, first))
        for other, usable in ((frame(1, first), True), (frame(2, first), True), (frame(1, second), False), ('1.2.1.' + first, False)):
            path = self.save('t2', self.t1)
            if usable:
                ais_reface.reface_scan('sub-1_T2w', {'a': path}, {'a': {}}, other, [face])
            else:
                with self.assertRaises(ValueError):
                    ais_reface.reface_scan('sub-1_T2w', {'a': path}, {'a': {}}, other, [face])

    def test_failed_afni_run_yields_no_face(self):
        original, faces = ais_reface.run, []
        self.addCleanup(setattr, ais_reface, 'run', original)
        ais_reface.run = lambda command, cwd: 'a step failed but the script exited 0'
        path = self.save('sub-1_T1w', self.t1)
        with self.assertRaises(ValueError):
            ais_reface.reface_scan('sub-1_T1w', {'a': path}, {'a': {}}, '1.2', faces)
        self.assertEqual(faces, [])

    def test_grid_check_ignores_only_the_tilt(self):
        def image(affine, shape=SHAPE):
            return nib.Nifti1Image(np.zeros(shape, np.int16), affine)
        original = image(self.affine)
        size = float(np.sqrt(0.7 ** 2 + 0.05 ** 2))
        straight = np.diag([size, size, 0.7, 1.0])
        self.assertTrue(ais_reface.same_voxels(image(straight), original))
        self.assertFalse(ais_reface.same_voxels(image(straight.dot(np.diag([-1, 1, 1, 1]))), original))
        self.assertFalse(ais_reface.same_voxels(image(straight.dot(np.diag([1, 1, 1.1, 1]))), original))
        self.assertFalse(ais_reface.same_voxels(image(straight, (12, 14, 9)), original))

    def test_unrelated_image_fails_the_alignment_check(self):
        noise = np.random.RandomState(2)
        template = np.zeros((20, 20, 20, 1, 2), np.float32)  # layout of AFNI's file
        template[4:16, 4:16, 4:16, 0, 0] = 1
        template[..., 0, 1] = noise.rand(20, 20, 20)
        paths = [os.path.join(self.dir, name) for name in ('template.nii', 'good.nii', 'bad.nii')]
        for path, data in zip(paths, (template, template[..., 0, 1] * 5 + 3, noise.rand(20, 20, 20).astype(np.float32))):
            nib.save(nib.Nifti1Image(data, np.eye(4)), path)
        self.assertGreater(ais_reface.alignment(paths[1], paths[0]), 0.99)
        self.assertLess(ais_reface.alignment(paths[2], paths[0]), ais_reface.MIN_ALIGNMENT)


if __name__ == '__main__':
    unittest.main()
