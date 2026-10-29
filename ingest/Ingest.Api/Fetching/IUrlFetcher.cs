namespace Ingest.Api.Fetching;

public sealed record FetchedPage(string Content, string? MediaType);

public interface IUrlFetcher
{
    Task<FetchedPage> FetchAsync(Uri uri, CancellationToken ct);
}
