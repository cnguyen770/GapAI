namespace Ingest.Api.Postings;

public sealed record CreatePostingRequest(
    string? Url,
    string? Text,
    string? Company = null,
    string? Title = null,
    string? ExternalId = null);

public sealed record PostingAcceptedResponse(Guid Id, string Status, bool Duplicate);

public sealed record PostingStatusResponse(
    Guid Id,
    string Status,
    string? Error,
    string? Company,
    string? Title,
    string? ExternalId,
    DateTime CreatedAt,
    DateTime UpdatedAt);

public sealed record ErrorResponse(string Error);
