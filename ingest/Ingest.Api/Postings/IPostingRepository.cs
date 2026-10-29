namespace Ingest.Api.Postings;

public interface IPostingRepository
{
    Task<Posting?> GetByIdAsync(Guid id, CancellationToken ct);
    Task<Posting?> GetByHashAsync(string contentHash, CancellationToken ct);
    Task<bool> TryInsertAsync(Posting posting, CancellationToken ct);
    Task MarkQueuedAsync(Guid id, CancellationToken ct);
    Task<IReadOnlyList<Guid>> GetPendingOlderThanAsync(DateTime cutoffUtc, int limit, CancellationToken ct);
    Task PingAsync(CancellationToken ct);
}
