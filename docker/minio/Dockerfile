FROM golang:1.24.13-bookworm@sha256:1a6d4452c65dea36aac2e2d606b01b4a029ec90cc1ae53890540ce6173ea77ac AS build
WORKDIR /src
ADD --checksum=sha256:7eb30a913fea30f18069abf194e1e78e4983b558cc526911ae1c11396a9859a5 https://codeload.github.com/minio/minio/tar.gz/0d7408fc9969caf07de6a8c3a84f9fbb10a6739e /tmp/source.tar.gz
ENV CGO_ENABLED=0 GOMAXPROCS=3
RUN tar xzf /tmp/source.tar.gz --strip-components=1 && go mod download && go mod verify
RUN go build -mod=readonly -trimpath -ldflags="-s -w -X github.com/minio/minio/cmd.ReleaseTag=RELEASE.2025-04-22T22-12-26Z -X github.com/minio/minio/cmd.Version=2025-04-22T22:12:26Z -X github.com/minio/minio/cmd.CommitID=0d7408fc9969caf07de6a8c3a84f9fbb10a6739e" -o /bin/minio .
COPY setup.go /tmp/setup.go
RUN go build -mod=readonly -trimpath -o /bin/setup /tmp/setup.go
FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
COPY --from=build /bin/minio /bin/setup /usr/local/bin/
COPY --from=build /src/LICENSE /src/NOTICE /licenses/
RUN mkdir /data && chown 10001:10001 /data
ENV HOME=/tmp MINIO_BROWSER=off
USER 10001:10001
ENTRYPOINT ["minio","server","/data"]
