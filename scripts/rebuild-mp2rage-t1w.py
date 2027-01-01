#!/usr/bin/env python3
"""Rebuild an MP2RAGE T1w (UNI-DEN) from the scanner's T1 map and INV2 image.

Use this when the scanner saved the UNI-DEN with too strong a denoising term
(DICOM comment "lambda = 2"), which shades the brain so much that tissue
segmentation fails, and no raw data or UNI image is left.

The T1 map gives the noise-free UNI value through the signal equation of the
sequence. INV2 gives the local signal level for the usual denoising formula,
(S1*S2 - b) / (S1^2 + S2^2 + 2b), which keeps the background dark.

The defaults are the DigitalBrainsPilot 0.7 mm protocol. The echo spacing is the
value that best reproduces the scanner's T1w of two good sessions (correlation
in the brain 0.89 and 0.94). Needs numpy, scipy and nibabel.

  rebuild-mp2rage-t1w.py T1map.nii.gz inv-2_MP2RAGE.nii.gz T1w.nii.gz
"""
import argparse

import nibabel as nib
import numpy as np
from scipy.ndimage import binary_erosion, binary_opening, label


def signals(t1, tr, ti, flip, echo_spacing, partitions, inversion_efficiency=0.96):
    """Steady-state signal at the k-space centre of both readouts (T1 in s)."""
    half = partitions // 2
    cos, sin = np.cos(np.deg2rad(flip)), np.sin(np.deg2rad(flip))
    e1 = np.exp(-echo_spacing / t1)

    def recover(m, seconds):
        e = np.exp(-seconds / t1)
        return m * e + 1 - e

    def pulses(m, count, readout):
        decay = (cos[readout] * e1) ** count
        return m * decay + (1 - e1) * (1 - decay) / (1 - cos[readout] * e1)

    m = np.ones_like(t1)
    for _ in range(30):
        m = recover(-inversion_efficiency * m, ti[0] - half * echo_spacing)
        centre1 = pulses(m, half, 0)
        m = recover(pulses(centre1, partitions - half, 0), ti[1] - ti[0] - partitions * echo_spacing)
        centre2 = pulses(m, half, 1)
        m = recover(pulses(centre2, partitions - half, 1), tr - ti[1] - half * echo_spacing)
    return sin[0] * centre1, sin[1] * centre2


def brain_core(t1_ms, inv2):
    """Largest block of bright grey or white matter, for scaling INV2."""
    mask = (inv2 > 0.35 * np.percentile(inv2, 99)) & (t1_ms > 900) & (t1_ms < 2400)
    parts, _ = label(binary_opening(mask, iterations=3))
    return binary_erosion(parts == np.argmax(np.bincount(parts.ravel())[1:]) + 1)


def rebuild(t1_ms, inv2, noise, **protocol):
    grid = np.arange(50, 5001, 10.0) / 1000
    s1, s2 = signals(grid, **protocol)
    energy = s1**2 + s2**2
    uni = np.interp(t1_ms / 1000, grid, s1 * s2 / energy)
    share = np.interp(t1_ms / 1000, grid, s2**2 / energy)
    level = (inv2 / np.median(inv2[brain_core(t1_ms, inv2)])) ** 2 / np.clip(share, 0.05, 1)
    t1w = np.clip((uni * level - noise) / (level + 2 * noise) + 0.5, 0, 1)
    t1w[inv2 <= 0] = 0
    return np.round(t1w * 4095).astype(np.int16)


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("t1map", help="T1 map in ms")
    p.add_argument("inv2")
    p.add_argument("output")
    p.add_argument("--noise", type=float, default=0.1, help="denoising term, relative to brain signal (default 0.1)")
    p.add_argument("--tr", type=float, default=6.0)
    p.add_argument("--ti", type=float, nargs=2, default=(0.87, 2.7))
    p.add_argument("--flip", type=float, nargs=2, default=(4.0, 5.0))
    p.add_argument("--echo-spacing", type=float, default=0.0055)
    p.add_argument("--partitions", type=int, default=208)
    a = p.parse_args()

    t1map, inv2 = nib.load(a.t1map), nib.load(a.inv2)
    if t1map.shape != inv2.shape or not np.allclose(t1map.affine, inv2.affine, atol=1e-3):
        p.error("the T1 map and INV2 are not on the same grid")
    data = rebuild(
        np.asarray(t1map.dataobj).astype(np.float32),
        np.asarray(inv2.dataobj).astype(np.float32),
        a.noise,
        tr=a.tr, ti=a.ti, flip=a.flip, echo_spacing=a.echo_spacing, partitions=a.partitions,
    )
    header = t1map.header.copy()
    header.set_data_dtype(np.int16)
    header["scl_slope"], header["scl_inter"], header["cal_max"] = 1, 0, 0
    nib.save(nib.Nifti1Image(data, t1map.affine, header), a.output)


if __name__ == "__main__":
    main()
