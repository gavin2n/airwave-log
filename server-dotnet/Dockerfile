# Native AOT single-binary container build for Airwave Log Web Hub (.NET 10)
FROM mcr.microsoft.com/dotnet/sdk:11.0 AS build
ARG TARGETARCH
RUN apt-get update && apt-get install -y --no-install-recommends clang zlib1g-dev libsqlite3-dev && rm -rf /var/lib/apt/lists/*
WORKDIR /src
COPY server-dotnet/ ./server-dotnet/
RUN RID=$([ "$TARGETARCH" = "arm64" ] && echo "linux-arm64" || echo "linux-x64") \
    && dotnet publish server-dotnet/AirwaveLog.Server.csproj -c Release -r "$RID" -p:PublishAot=true -o /out

FROM mcr.microsoft.com/dotnet/runtime-deps:10.0
RUN apt-get update && apt-get install -y --no-install-recommends libsqlite3-0 && rm -rf /var/lib/apt/lists/* \
    && groupadd -g 10001 airwave \
    && useradd -u 10001 -g 10001 -M -s /usr/sbin/nologin airwave
WORKDIR /app
COPY --from=build /out/airwave-server-dotnet ./airwave-server-dotnet
COPY server/web ./server/web
COPY shared/presets ./shared/presets
RUN mkdir -p /data && chown -R 10001:10001 /app /data
USER 10001:10001
ENV ASPNETCORE_URLS=http://0.0.0.0:8765 \
    AIRWAVE_DATA_DIR=/data \
    AIRWAVE_WEB_DIR=/app/server/web \
    AIRWAVE_PRESETS_PATH=/app/shared/presets/uk_eu_nafrica.json
VOLUME ["/data"]
EXPOSE 8765
ENTRYPOINT ["./airwave-server-dotnet"]
