using System.Collections.Concurrent;
using System.Net;
using Ingest.Api.Fetching;
using Ingest.Api.Postings;

namespace Ingest.Tests;

public sealed class InMemoryPostingRepository : IPostingRepository
{
    private readonly ConcurrentDictionary<Guid, Posting> _postings = new();

    public bool Healthy { get; set; } = true;

    public IReadOnlyCollection<Posting> All => _postings.Values.ToList();

    public void Seed(Posting posting) => _postings[posting.Id] = posting;

    public Task<Posting?> GetByIdAsync(Guid id, CancellationToken ct) =>
        Task.FromResult(_postings.GetValueOrDefault(id));

    public Task<Posting?> GetByHashAsync(string contentHash, CancellationToken ct) =>
        Task.FromResult(_postings.Values.FirstOrDefault(p => p.ContentHash == contentHash));

    public Task<Posting?> GetByExternalIdAsync(string externalId, CancellationToken ct) =>
        Task.FromResult(_postings.Values.FirstOrDefault(p => p.ExternalId == externalId));

    public Task<bool> TryInsertAsync(Posting posting, CancellationToken ct)
    {
        lock (_postings)
        {
            if (_postings.Values.Any(p => p.ContentHash == posting.ContentHash))
            {
                return Task.FromResult(false);
            }
            if (posting.ExternalId is not null && _postings.Values.Any(p => p.ExternalId == posting.ExternalId))
            {
                throw new ExternalIdConflictException(posting.ExternalId);
            }
            posting.CreatedAt = posting.UpdatedAt = DateTime.UtcNow;
            _postings[posting.Id] = posting;
            return Task.FromResult(true);
        }
    }

    public Task FillMissingMetadataAsync(
        Guid id, string? company, string? title, string? externalId, CancellationToken ct)
    {
        lock (_postings)
        {
            var posting = _postings[id];
            if (posting.ExternalId is null && externalId is not null
                && _postings.Values.Any(p => p.Id != id && p.ExternalId == externalId))
            {
                throw new ExternalIdConflictException(externalId);
            }
            posting.Company ??= company;
            posting.Title ??= title;
            posting.ExternalId ??= externalId;
        }
        return Task.CompletedTask;
    }

    public Task MarkQueuedAsync(Guid id, CancellationToken ct)
    {
        if (_postings.TryGetValue(id, out var posting) && posting.Status == PostingStatus.Pending)
        {
            posting.Status = PostingStatus.Queued;
            posting.UpdatedAt = DateTime.UtcNow;
        }
        return Task.CompletedTask;
    }

    public Task<IReadOnlyList<Guid>> GetPendingOlderThanAsync(DateTime cutoffUtc, int limit, CancellationToken ct)
    {
        IReadOnlyList<Guid> ids = _postings.Values
            .Where(p => p.Status == PostingStatus.Pending && p.UpdatedAt < cutoffUtc)
            .OrderBy(p => p.UpdatedAt)
            .Take(limit)
            .Select(p => p.Id)
            .ToList();
        return Task.FromResult(ids);
    }

    public Task PingAsync(CancellationToken ct) =>
        Healthy ? Task.CompletedTask : throw new InvalidOperationException("postgres is down");
}

public sealed class FakePublisher : IPostingPublisher
{
    public ConcurrentQueue<Guid> Published { get; } = new();
    public bool Throws { get; set; }
    public bool Healthy { get; set; } = true;

    public Task PublishAsync(Guid postingId, CancellationToken ct)
    {
        if (Throws)
        {
            throw new InvalidOperationException("redis is down");
        }
        Published.Enqueue(postingId);
        return Task.CompletedTask;
    }

    public Task PingAsync(CancellationToken ct) =>
        Healthy ? Task.CompletedTask : throw new InvalidOperationException("redis is down");
}

public sealed class FakeUrlFetcher : IUrlFetcher
{
    public Dictionary<string, FetchedPage> Pages { get; } = new();

    public Task<FetchedPage> FetchAsync(Uri uri, CancellationToken ct) =>
        Pages.TryGetValue(uri.ToString(), out var page)
            ? Task.FromResult(page)
            : throw new UrlFetchException($"Upstream returned HTTP 404.");
}

public sealed class FakeHostResolver : IHostResolver
{
    private readonly Dictionary<string, IPAddress[]> _hosts;

    public FakeHostResolver(Dictionary<string, IPAddress[]> hosts)
    {
        _hosts = hosts;
    }

    public Task<IPAddress[]> ResolveAsync(string host, CancellationToken ct) =>
        Task.FromResult(_hosts.TryGetValue(host, out var addresses) ? addresses : []);
}

public sealed class FixedTimeProvider : TimeProvider
{
    private readonly DateTimeOffset _now;

    public FixedTimeProvider(DateTimeOffset now)
    {
        _now = now;
    }

    public override DateTimeOffset GetUtcNow() => _now;
}
