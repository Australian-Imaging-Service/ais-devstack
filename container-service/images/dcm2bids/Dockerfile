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

FROM ${BASE_IMAGE}
COPY --from=dcm2niix /opt/dcm2niix /opt/dcm2niix
COPY ais_bidsmap.py /src/
COPY dcm2bids_wholeSession.patch /tmp/
RUN ln -sf /opt/dcm2niix/run /usr/local/bin/dcm2niix \
    && echo "564bb79fa28856c6cb8a453ee28f0ff7  /src/dcm2bids_wholeSession.py" | md5sum -c - \
    && patch -d /src -p1 < /tmp/dcm2bids_wholeSession.patch \
    && rm /tmp/dcm2bids_wholeSession.patch \
    && python -m py_compile /src/dcm2bids_wholeSession.py \
    && dcm2niix -v | grep -q 'v1\.0\.2026'

LABEL org.opencontainers.image.title="AIS dcm2bids session converter" \
      org.opencontainers.image.base.name="xnat/dcm2bids-session:1.5.1"
