# Copyright © Advanced Micro Devices, Inc., or its affiliates.
#
# SPDX-License-Identifier: MIT

# Carries the sample clips that the app indexes at startup. The chart cannot ship them
# (ConfigMaps stop at 1 MiB), so an init container copies them out of this image.
# The final image is FROM scratch: the clips plus a static copier, no shell or coreutils.
FROM golang:1.27.4-alpine@sha256:70bd7ddea8b6cbe5d6943cde279d6b67feb10cc924fb9100d1d8757c1575b280 AS build
WORKDIR /src
COPY copy-samples.go .
RUN CGO_ENABLED=0 go build -trimpath -ldflags="-s -w" -o /copy-samples copy-samples.go

FROM scratch
COPY --from=build /copy-samples /copy-samples
COPY intersection.mp4 conveyor_cups10.mp4 /samples/
ENTRYPOINT ["/copy-samples"]
