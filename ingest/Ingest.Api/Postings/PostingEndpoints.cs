using Ingest.Api.Fetching;
using Ingest.Api.Text;

namespace Ingest.Api.Postings;

public static class PostingEndpoints
{
    public const int MinCleanTextLength = 200;

    public static void MapPostingEndpoints(this IEndpointRouteBuilder app)
    {
        app.MapPost("/postings", CreateAsync);
        app.MapGet("/postings/{id:guid}/status", GetStatusAsync).WithName("GetPostingStatus");
    }

    private static async Task<IResult> CreateAsync(
        CreatePostingRequest request,
        IPostingRepository repository,
        IPostingPublisher publisher,
        IUrlFetcher fetcher,
        ILoggerFactory loggerFactory,
        CancellationToken ct)
    {
        var logger = loggerFactory.CreateLogger("Ingest.Api.Postings");
        var hasUrl = !string.IsNullOrWhiteSpace(request.Url);
        var hasText = !string.IsNullOrWhiteSpace(request.Text);
        if (hasUrl == hasText)
        {
            return Reject(logger, StatusCodes.Status400BadRequest, "Provide exactly one of 'url' or 'text'.");
        }

        string? sourceUrl = null;
        string? rawHtml = null;
        string cleanText;
        if (hasUrl)
        {
            if (!Uri.TryCreate(request.Url!.Trim(), UriKind.Absolute, out var uri))
            {
                return Reject(logger, StatusCodes.Status422UnprocessableEntity, "The url is not a valid absolute URL.");
            }
            FetchedPage page;
            try
            {
                page = await fetcher.FetchAsync(uri, ct);
            }
            catch (UrlFetchException ex)
            {
                return Reject(logger, StatusCodes.Status422UnprocessableEntity, ex.Message);
            }
            sourceUrl = uri.ToString();
            if (page.MediaType is "text/plain")
            {
                cleanText = TextCleaner.Normalize(page.Content);
            }
            else
            {
                rawHtml = page.Content;
                cleanText = TextCleaner.CleanHtml(page.Content);
            }
        }
        else
        {
            cleanText = TextCleaner.Normalize(request.Text!);
        }

        if (cleanText.Length < MinCleanTextLength)
        {
            return Reject(
                logger,
                StatusCodes.Status422UnprocessableEntity,
                $"Posting text is too short ({cleanText.Length} characters, minimum {MinCleanTextLength}).");
        }

        var company = Clean(request.Company);
        var title = Clean(request.Title);
        var externalId = Clean(request.ExternalId);
        var contentHash = ContentHasher.Compute(cleanText);

        if (externalId is not null)
        {
            var owner = await repository.GetByExternalIdAsync(externalId, ct);
            if (owner is not null && owner.ContentHash != contentHash)
            {
                return Reject(
                    logger,
                    StatusCodes.Status409Conflict,
                    $"external_id '{externalId}' already belongs to posting {owner.Id}.");
            }
        }

        try
        {
            return await InsertOrFillAsync(
                repository, publisher, logger, sourceUrl, rawHtml, cleanText, contentHash, company, title, externalId, ct);
        }
        catch (ExternalIdConflictException ex)
        {
            return Reject(logger, StatusCodes.Status409Conflict, ex.Message);
        }
    }

    private static async Task<IResult> InsertOrFillAsync(
        IPostingRepository repository,
        IPostingPublisher publisher,
        ILogger logger,
        string? sourceUrl,
        string? rawHtml,
        string cleanText,
        string contentHash,
        string? company,
        string? title,
        string? externalId,
        CancellationToken ct)
    {
        var existing = await repository.GetByHashAsync(contentHash, ct);
        if (existing is not null)
        {
            return await DuplicateAsync(repository, logger, existing, company, title, externalId, ct);
        }

        var posting = new Posting
        {
            Id = Guid.NewGuid(),
            SourceUrl = sourceUrl,
            RawHtml = rawHtml,
            CleanText = cleanText,
            ContentHash = contentHash,
            Company = company,
            Title = title,
            ExternalId = externalId,
            Status = PostingStatus.Pending,
        };
        if (!await repository.TryInsertAsync(posting, ct))
        {
            existing = await repository.GetByHashAsync(contentHash, ct);
            if (existing is not null)
            {
                return await DuplicateAsync(repository, logger, existing, company, title, externalId, ct);
            }
            throw new InvalidOperationException("Insert conflicted but no posting with the same hash was found.");
        }

        var status = PostingStatus.Pending;
        try
        {
            await publisher.PublishAsync(posting.Id, ct);
            await repository.MarkQueuedAsync(posting.Id, ct);
            status = PostingStatus.Queued;
            logger.LogInformation("Posting {Outcome} {PostingId} {ContentHash}", "created", posting.Id, contentHash);
        }
        catch (Exception ex) when (ex is not OperationCanceledException)
        {
            logger.LogError(ex, "Posting {Outcome} {PostingId} {ContentHash}", "publish_failed", posting.Id, contentHash);
        }

        return Results.Accepted(
            $"/postings/{posting.Id}/status",
            new PostingAcceptedResponse(posting.Id, status, Duplicate: false));
    }

    private static async Task<IResult> GetStatusAsync(Guid id, IPostingRepository repository, CancellationToken ct)
    {
        var posting = await repository.GetByIdAsync(id, ct);
        return posting is null
            ? Results.NotFound(new ErrorResponse("Posting not found."))
            : Results.Ok(new PostingStatusResponse(
                posting.Id,
                posting.Status,
                posting.Error,
                posting.Company,
                posting.Title,
                posting.ExternalId,
                posting.CreatedAt,
                posting.UpdatedAt));
    }

    private static IResult Reject(ILogger logger, int statusCode, string reason)
    {
        logger.LogWarning("Posting {Outcome} {StatusCode} {Reason}", "rejected", statusCode, reason);
        return Results.Json(new ErrorResponse(reason), statusCode: statusCode);
    }

    private static string? Clean(string? value) =>
        string.IsNullOrWhiteSpace(value) ? null : value.Trim();

    private static async Task<IResult> DuplicateAsync(
        IPostingRepository repository,
        ILogger logger,
        Posting existing,
        string? company,
        string? title,
        string? externalId,
        CancellationToken ct)
    {
        if ((existing.Company is null && company is not null)
            || (existing.Title is null && title is not null)
            || (existing.ExternalId is null && externalId is not null))
        {
            await repository.FillMissingMetadataAsync(existing.Id, company, title, externalId, ct);
        }

        logger.LogInformation(
            "Posting {Outcome} {PostingId} {ContentHash}", "duplicate", existing.Id, existing.ContentHash);
        return Results.Ok(new PostingAcceptedResponse(existing.Id, existing.Status, Duplicate: true));
    }
}
