# syntax=docker/dockerfile:1.7
# The Windows programs the PCs get, built from this checkout: the agent (ADR 0006), which goes on
# the USB stick with join-pc.ps1, and the teacher program (ADR 0014), which the PC server hands to
# teacher PCs. bootstrap.sh copies them out (docker build --output); nothing here runs on the server.
FROM mcr.microsoft.com/dotnet/sdk:10.0 AS build
WORKDIR /src
COPY apps/lab-pcs/agent/ agent/
COPY apps/lab-pcs/teacher-app/ teacher-app/
RUN dotnet publish agent/src/MLab.Agent -c Release -o /out/agent \
 && dotnet publish teacher-app/src/MLab.Teacher -c Release -o /out/teacher

FROM scratch
COPY --from=build /out/agent/mlab-agent.exe /
COPY --from=build /out/teacher/mlab-teacher-*.exe /
