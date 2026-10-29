namespace Ingest.Api.Postings;

public sealed class Posting
{
    public Guid Id { get; init; }
    public string? SourceUrl { get; init; }
    public string? RawHtml { get; init; }
    public string CleanText { get; init; } = "";
    public string ContentHash { get; init; } = "";
    public string Status { get; set; } = PostingStatus.Pending;
    public string? Error { get; set; }
    public DateTime CreatedAt { get; set; }
    public DateTime UpdatedAt { get; set; }
}

public static class PostingStatus
{
    public const string Pending = "pending";
    public const string Queued = "queued";
    public const string Processing = "processing";
    public const string Done = "done";
    public const string Failed = "failed";
}
