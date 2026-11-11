namespace Ingest.Api.Postings;

public interface IPostingRepository
{
    Task<Posting?> GetByIdAsync(Guid id, CancellationToken ct);
    Task<Posting?> GetByHashAsync(string contentHash, CancellationToken ct);
    Task<Posting?> GetByExternalIdAsync(string externalId, CancellationToken ct);
    Task<bool> TryInsertAsync(Posting posting, CancellationToken ct);
    Task FillMissingMetadataAsync(Guid id, string? company, string? title, string? externalId, CancellationToken ct);
    Task MarkQueuedAsync(Guid id, CancellationToken ct);
    Task<IReadOnlyList<Guid>> GetPendingOlderThanAsync(DateTime cutoffUtc, int limit, CancellationToken ct);
    Task PingAsync(CancellationToken ct);
}

public sealed class ExternalIdConflictException : Exception
{
    public ExternalIdConflictException(string externalId)
        : base($"external_id '{externalId}' already belongs to another posting.")
    {
    }
}
