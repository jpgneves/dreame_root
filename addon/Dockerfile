ARG BUILD_FROM
FROM ${BUILD_FROM}

# Stdlib only, no pip. ffmpeg remuxes camera clips.
# assumption: the Alpine release under the HA base image ships Python 3.12 or newer; the check below fails the build if not.
RUN apk add --no-cache python3 ffmpeg \
 && python3 -c 'import sys; assert sys.version_info >= (3, 12), sys.version'

WORKDIR /app
# mova_local/ is copied next to this Dockerfile before the build (see README): the build context is this folder only.
COPY mova_local/ /app/mova_local/

# with-contenv: the base image clears the environment before CMD; say/assistant need SUPERVISOR_TOKEN from it
CMD ["/usr/bin/with-contenv", "python3", "-m", "mova_local", "/data/options.json", "/data"]
