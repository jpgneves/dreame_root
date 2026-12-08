ARG BUILD_FROM
FROM ${BUILD_FROM}

# Stdlib only, no pip. Python comes from the base image (build.yaml), never from apk: a second python3 could differ from the one CMD runs.
# ffmpeg remuxes camera clips; openssl decrypts the robot's album (album_export). The hub's TLS-PSK broker needs Python 3.13+ built with PSK support; the build fails here otherwise.
RUN apk add --no-cache ffmpeg openssl \
 && python3 -c 'import ssl, sys; assert sys.version_info >= (3, 13), sys.version; assert hasattr(ssl.SSLContext, "set_psk_server_callback"), "no TLS-PSK"'

WORKDIR /app
# mova_local/ is copied next to this Dockerfile by tools/release.sh: the Supervisor builds this folder only.
COPY mova_local/ /app/mova_local/

# with-contenv: the base image clears the environment before CMD; say/assistant need SUPERVISOR_TOKEN from it
CMD ["/usr/bin/with-contenv", "python3", "-m", "mova_local", "/data/options.json", "/data"]
