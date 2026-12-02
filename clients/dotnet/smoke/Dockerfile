# Runs the self-contained single-file publish of Smoke in a plain Linux image (glibc, no .NET installed).
#   dotnet publish smoke -r linux-x64 --self-contained -p:PublishSingleFile=true -o smoke/publish
#   docker build -f smoke/Dockerfile -t sqlguard-smoke smoke/publish && docker run --rm sqlguard-smoke
FROM mcr.microsoft.com/dotnet/runtime-deps:10.0@sha256:79e0513834a4c614656507f698eb5f117918a87cbabb825f6b6421abd02f5259
WORKDIR /app
COPY . .
ENTRYPOINT ["/app/Smoke"]
