namespace Ingest.Api.Postings;

public interface IPostingPublisher
{
    Task PublishAsync(Guid postingId, CancellationToken ct);
    Task PingAsync(CancellationToken ct);
}
