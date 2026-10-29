namespace Ingest.Api.Postings;

public sealed record CreatePostingRequest(string? Url, string? Text);

public sealed record PostingAcceptedResponse(Guid Id, string Status, bool Duplicate);

public sealed record PostingStatusResponse(
    Guid Id,
    string Status,
    string? Error,
    DateTime CreatedAt,
    DateTime UpdatedAt);

public sealed record ErrorResponse(string Error);
