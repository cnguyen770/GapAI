FROM mcr.microsoft.com/dotnet/sdk:8.0 AS build
WORKDIR /src
COPY Ingest.Api/Ingest.Api.csproj Ingest.Api/
RUN dotnet restore Ingest.Api/Ingest.Api.csproj
COPY Ingest.Api/ Ingest.Api/
RUN dotnet publish Ingest.Api/Ingest.Api.csproj -c Release -o /app --no-restore

FROM mcr.microsoft.com/dotnet/aspnet:8.0
WORKDIR /app
COPY --from=build /app .
ENV ASPNETCORE_URLS=http://+:8080
EXPOSE 8080
USER app
ENTRYPOINT ["dotnet", "Ingest.Api.dll"]
