"""Replace the face in structural images before the AIS dcm2bids image uploads them.

Runs under the converter's Python 2.7 and under Python 3 (unit tests).

A project turns this on with one BIDS map element, {"reface_structural": true}.
Every converted image that is not an EPI-type series must then be refaced; if
that is impossible the caller must not upload it. AFNI's afni_refacer2 finds
the face on the T1w and makes the artificial one. The same region is replaced
in the other structural images of the session, which needs no second alignment
as long as the participant was not repositioned (FrameOfReferenceUID).

Only voxels inside the face region change. The new values are written into the
converter's own file, so header, data type and all other voxels stay identical.
"""
import glob
import gzip
import os
import re
import shutil
import subprocess
import tempfile

import nibabel as nib
import numpy as np
from scipy.ndimage import gaussian_filter

METHOD = 'AFNI afni_refacer2: face and ears replaced'
SHARE = '/opt/afni/share'
TEMPLATE = 'MNI152_2009_template_SSW.nii.gz'
SHELL = 'afni_refacer_shell_sym_2.1.nii.gz'
# Smoothed correlation with the template inside its brain mask. Three 7T MP2RAGE
# participants scored 0.57-0.60; the same scans turned by 10 degrees or shifted
# by 10 mm scored 0.23-0.44.
MIN_ALIGNMENT = 0.45
# EPI-type series: distorted, fat-suppressed and by convention not defaced.
# Every other suffix, including unknown ones, counts as structural.
NOT_STRUCTURAL = frozenset(['bold', 'cbv', 'sbref', 'epi', 'dwi', 'asl', 'm0scan'])
PHASE = frozenset(['phase', 'phase1', 'phase2', 'phasediff', 'fieldmap'])


def refacing_required(entries):
    return any(entry.get('reface_structural') for entry in entries)


def suffix(name):
    return name.rsplit('_', 1)[-1]


def is_structural(name):
    return suffix(name) not in NOT_STRUCTURAL


def is_reference(name):
    """The T1w on which the face is located. It must be processed first."""
    return suffix(name) == 'T1w'


def is_refaced(sidecar):
    methods = sidecar.get('DeidentificationMethod') or []
    return METHOD in ([methods] if not isinstance(methods, list) else methods)


def mark_refaced(sidecar):
    methods = sidecar.get('DeidentificationMethod') or []
    sidecar['DeidentificationMethod'] = (methods if isinstance(methods, list) else [methods]) + [METHOD]


def positioning(frame):
    """FrameOfReferenceUID without Siemens' distortion-correction digit.

    One positioning of the participant has two frames there: ...2.<time>.0.0.0
    for distortion-corrected images (MP2RAGE) and ...1.<time>.0.0.0 for others.
    """
    return re.sub(r'\A(1\.3\.12\.2\.1107\.5\..+)\.[12]\.(\d{17}\.0\.0\.0)\Z', r'\1.\2', frame)


def seconds(sidecar):
    match = re.match(r'(\d+):(\d+):(\d+(?:\.\d+)?)\Z', str(sidecar.get('AcquisitionTime', '')))
    return int(match.group(1)) * 3600 + int(match.group(2)) * 60 + float(match.group(3)) if match else 0.0


class Face(object):
    """Face region of one T1w: positive = replace, negative = empty, 0 = keep."""

    def __init__(self, shell, values, original, affine, frame, time):
        self.shell = np.sign(shell).astype(np.int8)
        self.affine, self.position, self.time = affine, positioning(frame), time
        # Artificial face relative to the mean it replaces, so that it can be
        # scaled to the contrast of any other image.
        tissue = original[(self.shell > 0) & (original > 0)]
        if not tissue.size:
            raise ValueError('the face region of the T1w is empty')
        self.values = (values / float(tissue.mean())).astype(np.float32)

    def on_grid(self, shape, affine):
        """Shell and relative values on another image grid (nearest neighbour)."""
        if tuple(shape) == self.shell.shape and np.allclose(affine, self.affine, atol=1e-3):
            return self.shell, self.values
        to_face = np.linalg.inv(self.affine).dot(affine)
        shell = np.empty(shape, np.int8)
        values = np.empty(shape, np.float32)
        i, j = np.meshgrid(np.arange(shape[0]), np.arange(shape[1]), indexing='ij')
        for k in range(shape[2]):
            index, beyond = [], np.zeros(shape[:2], bool)
            for axis in range(3):
                position = np.rint(to_face[axis, 0] * i + to_face[axis, 1] * j + to_face[axis, 2] * k + to_face[axis, 3])
                index.append(np.clip(position, 0, self.shell.shape[axis] - 1).astype(int))
                beyond |= position != index[-1]
            nearest = self.shell[tuple(index)]
            # Beyond the T1w's field of view there is no artificial face to
            # insert, so whatever borders the face region is emptied.
            shell[:, :, k] = np.where(beyond & (nearest != 0), -1, nearest)
            values[:, :, k] = self.values[tuple(index)]
        return shell, values


def replace_face(path, face, phase=False):
    """Rewrite one .nii.gz in place. Returns the number of voxels replaced or emptied."""
    image = nib.load(path)
    header = image.header
    if len(image.shape) != 3:
        raise ValueError('%s has %d dimensions, not 3' % (os.path.basename(path), len(image.shape)))
    dtype = header.get_data_dtype()
    if dtype.kind not in 'iuf':
        raise ValueError('%s has unsupported data type %s' % (os.path.basename(path), dtype))
    # Not from the header object: nibabel blanks the scaling there on loading.
    slope, intercept = float(image.dataobj.slope), float(image.dataobj.inter)

    shell, values = face.on_grid(image.shape, image.affine)
    handle = gzip.open(path, 'rb')
    try:
        content = bytearray(handle.read())
    finally:
        handle.close()
    voxels = np.frombuffer(content, dtype=dtype, count=int(np.prod(image.shape)),
                           offset=int(image.dataobj.offset)).reshape(image.shape, order='F')

    inside, empty = shell > 0, shell < 0
    if phase:  # an artificial phase would be meaningless
        inside, empty = np.zeros_like(inside), inside | empty
    new = np.zeros(image.shape, np.float32)
    if inside.any():
        old = voxels[inside] * slope + intercept
        new[inside] = values[inside] * (old[old > 0].mean() if (old > 0).any() else 0.0)
    changed = inside | empty
    stored = (new[changed] - intercept) / slope
    if dtype.kind != 'f':
        limits = np.iinfo(dtype)
        stored = np.clip(np.rint(stored), limits.min, limits.max)
    voxels[changed] = stored.astype(dtype)

    temporary = path + '.refaced'
    handle = gzip.open(temporary, 'wb', 6)
    try:
        handle.write(bytes(content))
    finally:
        handle.close()
    os.rename(temporary, path)
    return int(changed.sum())


def run(command, cwd):
    """AFNI's script exits 0 even after a failed step, so callers check its outputs."""
    process = subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                               env=dict(os.environ, PATH='/opt/afni/bin:' + os.environ.get('PATH', ''),
                                        AFNI_PLUGINPATH=SHARE))
    output = process.communicate()[0].decode('utf-8', 'replace')
    if process.returncode or 'Command not found' in output:
        print(output)
        reasons = [line for line in output.splitlines() if 'ERROR' in line or 'Command not found' in line]
        raise ValueError('%s failed: %s' % (command[0], reasons[-1] if reasons else 'exit code %d' % process.returncode))
    return output


def check_installation():
    """Used by the image build: the refacer finds its programs and templates."""
    found = [run(['@FindAfniDsetPath', '-full_path', '-append_file', name], '/').strip()
             for name in (TEMPLATE, SHELL)]
    if found != [os.path.join(SHARE, name) for name in (TEMPLATE, SHELL)]:
        raise ValueError('AFNI templates not found: %s' % found)
    return found


def only(pattern, output=''):
    found = glob.glob(pattern)
    if len(found) != 1:
        print(output)
        raise ValueError('AFNI did not write %s' % os.path.basename(pattern))
    return found[0]


def same_voxels(image, original):
    """Same voxel grid. AFNI drops an oblique scan's tilt from the header of
    the face region but keeps the voxel order, so the tilt is not compared."""
    return (image.shape == original.shape
            and nib.aff2axcodes(image.affine) == nib.aff2axcodes(original.affine)
            and np.allclose(nib.affines.voxel_sizes(image.affine), nib.affines.voxel_sizes(original.affine), atol=1e-3))


def alignment(aligned, template):
    """Correlation of the aligned T1w with the template inside the template's brain."""
    parts = np.squeeze(np.asarray(nib.load(template).dataobj))  # stored as x, y, z, 1, part
    brain = parts[..., 0] > 0
    images = (parts[..., 1], np.squeeze(np.asarray(nib.load(aligned).dataobj)))
    # 2 voxels (2 mm): less weight on individual folds, more on position.
    reference, values = [gaussian_filter(image.astype(np.float32), 2)[brain] for image in images]
    return float(np.corrcoef(reference, values)[0, 1]) if values.std() > 0 else 0.0


def find_face(t1_path, frame, time):
    """Locate the face on a T1w. Takes minutes. Raises when the result is doubtful."""
    # The working directory holds copies of the original face.
    work = tempfile.mkdtemp(prefix='reface.')
    try:
        output = run(['afni_refacer2', '-input', t1_path, '-mode_reface', '-no_images', '-no_clean', '-ref_shell', SHELL,
                      '-prefix', os.path.join(work, 't1')], work)
        shell = nib.load(only(os.path.join(work, 't1.face.nii.gz'), output))
        refaced = nib.load(only(os.path.join(work, 't1.reface.nii.gz'), output))
        steps = only(os.path.join(work, '__work_refacer.*'), output)
        original = nib.load(t1_path)
        for image in (shell, refaced):
            if not same_voxels(image, original):
                raise ValueError('AFNI returned the face on a different grid')

        template = os.path.join(SHARE, TEMPLATE)
        aligned = os.path.join(work, 'aligned.nii')
        run(['3dAllineate', '-1Dmatrix_apply', only(os.path.join(steps, 'tmp.02.mat_a2t.1D')),
             '-source', only(os.path.join(steps, 'tmp.01.uni.nii')), '-master', template, '-prefix', aligned], work)
        score = alignment(aligned, template)
        print('Alignment with the face template: %.2f (at least %.2f needed)' % (score, MIN_ALIGNMENT))
        if not score >= MIN_ALIGNMENT:
            raise ValueError('the T1w could not be aligned with the face template (%.2f)' % score)
        return Face(np.asarray(shell.dataobj), np.asarray(refaced.dataobj), np.asarray(original.dataobj),
                    original.affine, frame, time)
    finally:
        shutil.rmtree(work, ignore_errors=True)


def reface_scan(name, images, sidecars, frame, faces):
    """Reface all images of one scan in place and mark their sidecars.

    images: {file stem: path}; sidecars: {file stem: dict}; faces: faces found
    so far in this session, extended when this scan is a T1w. Raises ValueError
    when the images still show a face and must not be uploaded.
    """
    if not frame:
        raise ValueError('no FrameOfReferenceUID in the DICOM header')
    time = min(seconds(sidecar) for sidecar in sidecars.values())
    if is_reference(name):
        if len(images) != 1:
            raise ValueError('a T1w with %d images cannot be refaced' % len(images))
        face = find_face(list(images.values())[0], frame, time)
        faces.append(face)
    else:
        usable = [face for face in faces if face.position == positioning(frame)]
        if not usable:
            raise ValueError('no T1w from the same scanner position was refaced in this run')
        face = min(usable, key=lambda candidate: abs(candidate.time - time))
    phase = '_part-phase_' in name or suffix(name) in PHASE
    for stem in sorted(images):
        count = replace_face(images[stem], face, phase)
        mark_refaced(sidecars[stem])
        print('Refaced %s: %d voxels replaced' % (stem, count))
