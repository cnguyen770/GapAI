using System.Text.Json;
using Ingest.Api.Fetching;
using Ingest.Api.Health;
using Ingest.Api.Postings;
using Microsoft.AspNetCore.Diagnostics.HealthChecks;
using Npgsql;
using StackExchange.Redis;

var builder = WebApplication.CreateBuilder(args);

builder.Services.ConfigureHttpJsonOptions(options =>
{
    options.SerializerOptions.PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower;
});

builder.Services.AddSingleton(TimeProvider.System);

builder.Services.AddSingleton(sp => NpgsqlDataSource.Create(RequiredConnectionString(sp, "Postgres")));
builder.Services.AddSingleton<IConnectionMultiplexer>(sp =>
{
    var options = ConfigurationOptions.Parse(RequiredConnectionString(sp, "Redis"));
    options.AbortOnConnectFail = false;
    return ConnectionMultiplexer.Connect(options);
});
builder.Services.AddSingleton<IPostingRepository, PostgresPostingRepository>();
builder.Services.AddSingleton<IPostingPublisher, RedisPostingPublisher>();

builder.Services.AddSingleton<IHostResolver, DnsHostResolver>();
builder.Services.AddSingleton<UrlGuard>();
builder.Services
    .AddHttpClient<IUrlFetcher, HttpUrlFetcher>(client =>
    {
        client.Timeout = HttpUrlFetcher.Timeout;
        client.DefaultRequestHeaders.UserAgent.ParseAdd("GapAI-Ingest/1.0");
    })
    .ConfigurePrimaryHttpMessageHandler(sp => HttpUrlFetcher.CreateHandler(sp.GetRequiredService<UrlGuard>()));

builder.Services.AddHostedService<PendingRepublisher>();

builder.Services.AddHealthChecks()
    .AddCheck<PostgresHealthCheck>("postgres", timeout: TimeSpan.FromSeconds(5))
    .AddCheck<RedisHealthCheck>("redis", timeout: TimeSpan.FromSeconds(5));

var app = builder.Build();

app.MapPostingEndpoints();
app.MapHealthChecks("/health", new HealthCheckOptions { ResponseWriter = HealthResponseWriter.WriteAsync });

app.Run();

static string RequiredConnectionString(IServiceProvider sp, string name) =>
    sp.GetRequiredService<IConfiguration>().GetConnectionString(name)
    ?? throw new InvalidOperationException($"Connection string '{name}' is not configured (ConnectionStrings__{name}).");

public partial class Program;
