using Ingest.Api.Postings;
using Microsoft.Extensions.Diagnostics.HealthChecks;

namespace Ingest.Api.Health;

public sealed class PostgresHealthCheck : IHealthCheck
{
    private readonly IPostingRepository _repository;

    public PostgresHealthCheck(IPostingRepository repository)
    {
        _repository = repository;
    }

    public async Task<HealthCheckResult> CheckHealthAsync(HealthCheckContext context, CancellationToken ct = default)
    {
        try
        {
            await _repository.PingAsync(ct);
            return HealthCheckResult.Healthy();
        }
        catch (Exception ex)
        {
            return HealthCheckResult.Unhealthy(ex.Message, ex);
        }
    }
}

public sealed class RedisHealthCheck : IHealthCheck
{
    private readonly IPostingPublisher _publisher;

    public RedisHealthCheck(IPostingPublisher publisher)
    {
        _publisher = publisher;
    }

    public async Task<HealthCheckResult> CheckHealthAsync(HealthCheckContext context, CancellationToken ct = default)
    {
        try
        {
            await _publisher.PingAsync(ct);
            return HealthCheckResult.Healthy();
        }
        catch (Exception ex)
        {
            return HealthCheckResult.Unhealthy(ex.Message, ex);
        }
    }
}

public static class HealthResponseWriter
{
    public static Task WriteAsync(HttpContext context, HealthReport report) =>
        context.Response.WriteAsJsonAsync(new
        {
            status = report.Status.ToString().ToLowerInvariant(),
            checks = report.Entries.ToDictionary(
                entry => entry.Key,
                entry => new
                {
                    status = entry.Value.Status.ToString().ToLowerInvariant(),
                    error = entry.Value.Status == HealthStatus.Healthy ? null : entry.Value.Description,
                }),
        });
}
