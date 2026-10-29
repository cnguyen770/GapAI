using StackExchange.Redis;

namespace Ingest.Api.Postings;

public sealed class RedisPostingPublisher : IPostingPublisher
{
    public const string StreamKey = "postings:ingested";
    public const int MaxLength = 10000;

    private readonly IConnectionMultiplexer _redis;
    private readonly TimeProvider _time;

    public RedisPostingPublisher(IConnectionMultiplexer redis, TimeProvider time)
    {
        _redis = redis;
        _time = time;
    }

    public async Task PublishAsync(Guid postingId, CancellationToken ct)
    {
        var fields = new NameValueEntry[]
        {
            new("posting_id", postingId.ToString()),
            new("enqueued_at", _time.GetUtcNow().ToString("O")),
        };
        await _redis.GetDatabase().StreamAddAsync(
            StreamKey,
            fields,
            maxLength: MaxLength,
            useApproximateMaxLength: true);
    }

    public async Task PingAsync(CancellationToken ct)
    {
        await _redis.GetDatabase().PingAsync();
    }
}
