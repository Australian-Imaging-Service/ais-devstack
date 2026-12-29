# XNAT's dcm2bids session converter with a current dcm2niix and AIS name mapping.
#
# The upstream image ships dcm2niix v1.0.20180622, which converts Siemens XA/XB
# enhanced DICOM but omits SliceTiming, PhaseEncodingDirection, TotalReadoutTime
# and InversionTime from the sidecars. The official release needs a newer glibc
# than the image's Debian 8, so it runs with its own loader and libraries.
ARG BASE_IMAGE=xnat/dcm2bids-session:1.5.1
FROM python:3.12-slim-bookworm AS dcm2niix
ARG DCM2NIIX_VERSION=v1.0.20260724
ARG DCM2NIIX_SHA256=2916a7bc64511eb20fb976a994799183cc1bfdd03395bf5d8edef54a58dee06f
RUN python - <<PY
import hashlib, io, urllib.request, zipfile
url = "https://github.com/rordenlab/dcm2niix/releases/download/${DCM2NIIX_VERSION}/dcm2niix_lnx.zip"
data = urllib.request.urlopen(url, timeout=60).read()
digest = hashlib.sha256(data).hexdigest()
if digest != "${DCM2NIIX_SHA256}":
    raise SystemExit("dcm2niix checksum mismatch: " + digest)
zipfile.ZipFile(io.BytesIO(data)).extract("dcm2niix", "/opt/dcm2niix")
PY
RUN chmod 0755 /opt/dcm2niix/dcm2niix \
    && mkdir /opt/dcm2niix/lib \
    && cp -L /lib64/ld-linux-x86-64.so.2 /opt/dcm2niix/lib/ \
    && for lib in $(ldd /opt/dcm2niix/dcm2niix | awk '$3 ~ /^\// {print $3}'); do \
         cp -L "$lib" /opt/dcm2niix/lib/; done \
    && printf '%s\n' '#!/bin/sh' \
         'exec /opt/dcm2niix/lib/ld-linux-x86-64.so.2 --library-path /opt/dcm2niix/lib /opt/dcm2niix/dcm2niix "$@"' \
         > /opt/dcm2niix/run \
    && chmod 0755 /opt/dcm2niix/run

# AFNI's refacer (ais_reface.py): only the programs afni_refacer2 calls, again with
# their own loader and libraries. AFNI's build image lacks the two templates.
FROM python:3.12-slim-bookworm AS templates
RUN python - <<PY
import hashlib, pathlib, urllib.request
out = pathlib.Path("/opt/afni/share")
out.mkdir(parents=True)
for name, sha256 in {
    "afni_refacer_shell_sym_2.1.nii.gz": "33e3b04b059c0aea5676325d0befa8ca7a5ad10d93b2f7e327005f7c7acc9c1f",
    "MNI152_2009_template_SSW.nii.gz": "1c85bc836d0ce2ce41abab5c54cae6ceb9e3c6d87ba651c5c01fab99448350cf",
}.items():
    data = urllib.request.urlopen("https://afni.nimh.nih.gov/pub/dist/atlases/afni_atlases_dist/" + name, timeout=60).read()
    digest = hashlib.sha256(data).hexdigest()
    if digest != sha256:
        raise SystemExit(name + " checksum mismatch: " + digest)
    (out / name).write_bytes(data)
PY

# afni/afni_make_build:AFNI_26.2.05
FROM afni/afni_make_build@sha256:c8365868751116f1ef2d0811e8a4dd2df58a689da457c74ea07fedb0e11dc0d6 AS afni
USER root
RUN set -eu; src=/opt/afni/install; dst=/opt/refacer; \
    mkdir -p $dst/bin $dst/libexec $dst/lib; \
    for script in afni_refacer2 @global_parse @FindAfniDsetPath @CheckForAfniDset @parse_afni_name @GetAfniPrefix @GetAfniView; do \
      cp -L $src/$script $dst/bin/; done; \
    for program in 3dAllineate 3dBlurInMask 3dBrickStat 3dUnifize 3dcalc 3dcopy 3dinfo 3dnewid 3drefit \
                   ParseName afni cat_matvec ccalc whereami_afni tcsh; do \
      binary=$src/$program; [ -e $binary ] || binary=$(command -v $program); \
      cp -L $binary $dst/libexec/; \
      ldd $binary | awk '$3 ~ /^\// {print $3} $1 ~ /^\// {print $1}' >> /tmp/libraries; \
      printf '%s\n' '#!/bin/sh' "exec /opt/afni/lib/ld-linux-x86-64.so.2 --library-path /opt/afni/lib /opt/afni/libexec/$program \"\$@\"" > $dst/bin/$program; \
      chmod 0755 $dst/bin/$program; \
    done; \
    sort -u /tmp/libraries | xargs -I{} cp -L {} $dst/lib/

FROM ${BASE_IMAGE}
COPY --from=dcm2niix /opt/dcm2niix /opt/dcm2niix
COPY --from=afni /opt/refacer /opt/afni
COPY --from=templates /opt/afni/share /opt/afni/share
# XNAT shares its host with these jobs; refacing must not take every core.
ENV OMP_NUM_THREADS=6
COPY ais_bidsmap.py ais_reface.py /src/
COPY dcm2bids_wholeSession.patch /tmp/
RUN ln -sf /opt/dcm2niix/run /usr/local/bin/dcm2niix \
    && echo "564bb79fa28856c6cb8a453ee28f0ff7  /src/dcm2bids_wholeSession.py" | md5sum -c - \
    && patch -d /src -p1 < /tmp/dcm2bids_wholeSession.patch \
    && rm /tmp/dcm2bids_wholeSession.patch \
    && python -m py_compile /src/dcm2bids_wholeSession.py /src/ais_reface.py \
    && dcm2niix -v | grep -q 'v1\.0\.2026' \
    && python -c "import ais_reface; print(ais_reface.check_installation())"

LABEL org.opencontainers.image.title="AIS dcm2bids session converter" \
      org.opencontainers.image.base.name="xnat/dcm2bids-session:1.5.1"
