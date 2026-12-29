FROM debian:trixie-slim

RUN apt-get update \
  && apt-get upgrade -y \
  && apt-get install -y --no-install-recommends \
    ca-certificates \
    curl \
    fuse3 \
    gnupg \
    util-linux \
  && curl -fsSL https://packages.cloud.google.com/apt/doc/apt-key.gpg \
    | gpg --dearmor -o /usr/share/keyrings/cloud.google.gpg \
  && echo "deb [signed-by=/usr/share/keyrings/cloud.google.gpg] https://packages.cloud.google.com/apt gcsfuse-trixie main" \
    > /etc/apt/sources.list.d/gcsfuse.list \
  && apt-get update \
  && apt-get install -y --no-install-recommends gcsfuse \
  && sed -i 's/^#user_allow_other/user_allow_other/' /etc/fuse.conf \
  && apt-get purge -y --auto-remove curl gnupg \
  && rm -rf /var/lib/apt/lists/*

COPY mount-gcs.sh /usr/local/bin/mount-gcs.sh
RUN chmod +x /usr/local/bin/mount-gcs.sh

ENTRYPOINT ["/usr/local/bin/mount-gcs.sh"]
