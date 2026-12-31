# Minimal non-root image for xnat-upload/CronJob/xnat-project-provisioner.
# Replaces the heavyweight xnat-ingest image (provision-projects.py only uses
# Python stdlib + boto3 + PyYAML).
FROM python:3.13-alpine@sha256:2dafa4c95926379dcc636436837cce19e084c7c42cf65f141e011529febca06e

RUN apk upgrade --no-cache \
  && apk add --no-cache ca-certificates \
  && pip install --no-cache-dir \
    boto3==1.42.91 \
    PyYAML==6.0.3 \
  && adduser -D -u 1000 -h /tmp provisioner

USER 1000:1000
WORKDIR /tmp
